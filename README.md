# Bayline

Factory Logistics and Bay Interlock System. An event-driven backend plus an operator console that decides which corridor
direction gets a GREEN at a factory junction, never allows conflicting greens, and tracks what the signal controller
actually did (desired state versus actual state). Any junction topology is supported; nothing is hardcoded to four
directions.

Live URLs: not deployed yet. Deployment steps are in `docs/10-deployment.md`.

## Feature checklist

Each item is ticked only if it works in this repository and has automated tests. Proof is the test file or module named.

- [x] 1. Idempotent and out-of-order telemetry ingestion (`POST /api/telemetry/events`): `app/telemetry/services.py`, `app/telemetry/tests/test_telemetry_api.py`
- [x] 2. Deterministic scheduling and starvation prevention: `app/junctions/domain/scoring.py`, `tests/domain/test_scoring.py`
- [x] 3. Hard safety invariants (no conflicting greens, mandatory YELLOW then ALL_RED): `domain/invariants.py`, `tests/domain/test_properties.py` (Hypothesis), database CHECK constraints
- [x] 4. Desired versus actual state tracking and degraded mode: `domain/state_machine.py`, `tests/test_command_and_ack_api.py`, `tests/test_failure_scenarios.py`
- [x] 5. Emergency preemption and manual override arbitration: `domain/state_machine.py`, `tests/test_command_and_ack_api.py`, `tests/domain/test_state_machine.py`
- [x] 6. Concurrency control: per-junction row lock, `tests/test_concurrency.py` (threads on real PostgreSQL; the tests fail if the lock is removed)
- [x] 7. Crash recovery protocol: `junction_recover_all`, `tests/test_recovery.py`, `tests/test_ticker.py`
- [x] 8. Controller simulation (`POST /api/controller/ack`) and audit log (`GET /api/junctions/{id}/history`): `apis/controller_apis.py`, `apis/junction_apis.py`
- [x] 9. Operational dashboard (live junction view, desired versus actual signals, alerts): `frontend/src/features/dashboard/`, `IntersectionView.test.tsx`
- [x] 10. Real-time UI updates (WebSocket with polling fallback) and simulation panel: `frontend/src/realtime/`, `frontend/src/features/simulation/`, `tests/test_websocket.py`
- [x] 11. Frontend error handling (backend offline, invalid commands): `components/ErrorBanner.tsx`, `lib/errors.ts`, `lib/useGuardedMutation.ts`
- [x] 12. Automated unit and integration tests: 1074 backend tests, 243 frontend tests

Stack: Django 6.1, Django REST Framework, Channels (WebSockets), PostgreSQL, Vite, React, React Router, Tailwind, TanStack Query.
Concurrency strategy: database row locking (`SELECT ... FOR UPDATE`). UI update mechanism: WebSockets, with polling fallback.

## Quick start

Requirements: Python 3.12 or newer, PostgreSQL (SQLite is not supported: it ignores row locks), Node 22.22 or newer (or 24) for the console.

Backend:

```
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements/dev.txt
cp ../.env.example .env        # then set DATABASE_URL, DJANGO_SECRET_KEY, JWT_SIGNING_KEY
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo
.venv/bin/uvicorn backend.asgi:application --reload
```

Use uvicorn, not `runserver`: WebSockets and the background ticker need ASGI. API documentation (Swagger UI) is served at
`/api/docs/`, the raw schema at `/api/schema/`, and a copy is committed as `api/openapi.yaml` (import it into Postman or Bruno).

Demo users: `seed_demo` creates one user per role (admin, operator, viewer), Junction A, and two device keys. Passwords come
from `DEMO_ADMIN_PASSWORD`, `DEMO_OPERATOR_PASSWORD`, `DEMO_VIEWER_PASSWORD`; in development a missing one is generated and
printed once. Existing users are never modified. In production it only creates users whose password variable is set and
prints no secrets. Nothing secret is committed; only `.env.example` is.

Tests and checks:

```
cd backend
.venv/bin/pytest                 # whole suite
.venv/bin/pytest -m domain       # pure engine tests, no database
.venv/bin/ruff check app backend
.venv/bin/python scripts/load_telemetry.py --help   # concurrent load plus consistency check
```

Frontend:

```
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api and /ws to localhost:8000
npm run lint && npm run typecheck && npm test && npm run build
```

Start the backend first. Sign in with one of the seeded demo users. In production set `VITE_API_URL` and `VITE_WS_URL` in the Vercel project
(the console at `bayline.norela.dev` calls the API at `bayline-api.norela.dev` directly); see `docs/10-deployment.md`.
To create your own first administrator: `python manage.py createsuperuser` (it makes an ADMIN).

## 1. Architecture and concurrency strategy

```
Browser (Vite SPA)       Devices / simulation panel
  | REST (Bearer JWT)       | REST (device key or operator JWT)
  | WebSocket (ticket)      v
  v                  +-----------------------------------------------+
                     | apis/        thin: auth, role, strict input,   |
                     |              output serializer, throttle scope |
                     | services.py  business logic and ALL writes      |
                     | selectors.py read-only queries                  |
                     | domain/      pure Python engine (no Django, no  |
                     |              clock, no database, no randomness) |
                     +-----------------------+-----------------------+
                                             | PostgreSQL (row locks, constraints, audit trigger)
                                             v
                     ticker thread (in process) + simulated controller (after-commit)
```

- The engine is a pure function: `(state, config, queues, event, now) -> (new_state, effects)`. It never reads the clock (`now` is
  an argument), never touches the database, and returns effects (send a command, record an audit event). Services perform them.
  An import-purity test fails the build if the domain imports Django or reads time.
- Signals are derived (`derive(config, phase, active_group)`), so the engine cannot produce two conflicting greens. Clients send
  intents only; no API field writes a signal.
- Every junction mutation runs in `transaction.atomic()` holding `select_for_update(no_key=True)` on that junction's
  `JunctionState` row. One lock per transaction, so there are no deadlocks. Events for one junction are applied strictly one after
  another; different junctions never block each other. `lock_timeout` is 2 s and `statement_timeout` 5 s; a lock timeout returns
  `503 JUNCTION_BUSY` and changes nothing, so the caller can retry the same request safely. The ticker uses `SKIP LOCKED`: it never
  waits for a junction a request is already serving.
- Why a row lock and not optimistic locking or an actor per junction: the work per request is a few indexed queries, contention
  is per junction and short, and the lock gives correct results across several worker processes without any extra infrastructure.
  Optimistic retries would add failure paths to a safety system; an actor model needs a single process and a queue.
- Transactional outbox: commands to the controller are rows (`ControllerCommand`, at most one PENDING per junction, enforced by a
  partial unique index) written in the same transaction as the state change. They are dispatched only after commit, so a rolled
  back change can never reach the controller.
- Idempotency: telemetry is deduplicated by `event_id` (unique partial index plus an in-lock check); operator commands accept an
  `Idempotency-Key`, scoped per user, that replays the stored result.
- Timers are persisted deadlines (`next_wakeup_at`) advanced by an in-process ticker, not `sleep()`. No Celery, no Redis. If the
  ticker thread stalls, reading a junction advances an overdue deadline anyway, and `/api/health?check=ready` reports `degraded`.
- The audit log is append-only: the model refuses updates and deletes, and a PostgreSQL trigger blocks them in SQL too.
- Measured query counts per endpoint and a load run are in `docs/08-performance.md`. One junction handles roughly 45 events per
  second locally; that serialisation is the designed price of correctness.

## 2. Scheduling and state machine

Phase transitions (the only legal edges):

| From | To | When |
|---|---|---|
| GREEN(c) | YELLOW(c) | scheduler decides to switch, a manual request for another group, or an emergency |
| YELLOW(c) | ALL_RED | `yellow_seconds` (at least 5) elapsed since the controller confirmed YELLOW |
| ALL_RED | GREEN(target) | `all_red_seconds` (at least 2) elapsed since the controller confirmed ALL_RED |

Phase timers start at the controller's ACK, never when the command was sent, and a long pause (for example a one hour outage)
advances one step per tick, so a clearance step can never be skipped.

Invariants, each with tests: I1 no conflicting greens (desired or reported actual; an actual violation means FAIL_SAFE),
I2 GREEN only from ALL_RED and never GREEN to GREEN, I3 clients never write signals, I4 a command is not an execution
(desired differs from actual until ACK), I5 queue counts are never negative, I6 no clearance step is skipped even after a crash.

Modes: AUTOMATIC, MANUAL (operator asked for a group; expires after `ttl_seconds`, default 60, 10 to 600), EMERGENCY, DEGRADED
(controller fault; ALL_RED is re-sent up to 2 times), FAIL_SAFE (all red, needs a human).

Scoring, evaluated while AUTOMATIC and GREEN once `min_green` has passed:

```
Q(g) = sum of vehicle weights queued in group g      EMERGENCY 1000, TRUCK 5, FORKLIFT 3, EMPLOYEE_VEHICLE 1
W(g) = seconds since the oldest queued arrival (server receive time, not the device clock)
S(g) = 0 if W < starvation_threshold (30 s), else 5 * (W - 30)
score(g) = 0 if the queue is empty, else Q + 0.5 * W + S
```

Decision: forced switch to the longest-waiting group once any wait reaches `max_wait` (60 s); forced switch to the best score
after `max_green` (30 s); switch when the current queue is empty; otherwise switch only if the best score is at least 1.25 times
the current one (hysteresis). Ties go to the longer wait, then the lower configuration order, so the same input always gives the
same output. Starvation bound: once a vehicle has waited `max_wait` it is served within about `min_green + yellow + all_red`.

Emergency: an EMERGENCY arrival switches to its direction through the full clearance, ignoring `min_green`. Emergency beats a
manual hold (audited); a manual request during an emergency, DEGRADED or FAIL_SAFE is `409 COMMAND_NOT_ALLOWED`. Conflicting operator
requests are serialised by the lock: the first wins, a conflicting one during a clearance is `409 TRANSITION_IN_PROGRESS`, the same
group again is a no-op. Full policy: `docs/04-domain-engine.md`.

Sensor and controller failure fallbacks (all tested end to end in `tests/test_failure_scenarios.py`):

| Failure | What the system does |
|---|---|
| All sensors silent | after `recall_seconds` (120) it rotates groups on a fixed timer, always through the clearance |
| A sensor stuck "occupied" | a vehicle present over 15 minutes stops counting at once and is expired and audited; `max_green` and `max_wait` still apply |
| An emergency detector never clears | the emergency times out after 120 s |
| Duplicate, replayed or reordered events | `event_id` dedupe plus a per-vehicle sequence; stale events change nothing |
| A device clock is wrong | waits use server time; timestamps outside 24 h past to 60 s future are rejected |
| Controller never answers | timeout, DEGRADED, ALL_RED re-sent twice, then FAIL_SAFE (all red, no retries against a dead controller) |
| Controller answers late | recorded as a late ACK; counts only if it still matches the desired state |
| Controller reports something else | DEGRADED; conflicting greens reported means FAIL_SAFE immediately |
| Controller says it is offline | FAIL_SAFE immediately |

## 3. Crash recovery protocol

Everything the engine needs is persisted in PostgreSQL: mode, phase, groups, desired and actual signals, `phase_started_at`,
`next_wakeup_at`, the pending command and its deadline, manual and emergency fields, vehicle tracks, and the audit log. A
transition is one database transaction, so there is never a half-applied row. On startup the ticker thread runs recovery before
its first tick, one junction per transaction, under that junction's lock:

1. Assume nothing about the controller: `controller_status` becomes UNKNOWN.
2. Write `RECOVERY_RESUMED` to the audit log.
3. Re-send a pending command only if it is already the safe ALL_RED; a stale YELLOW or GREEN is superseded, never re-sent (ADR-018).
4. Enter DEGRADED (reason RECOVERY): desired becomes ALL_RED, the safe command is sent, and the normal path applies (ACK, a 10 s
   cooldown, resume AUTOMATIC from ALL_RED through the normal GREEN entry).
5. A FAIL_SAFE junction stays FAIL_SAFE: a restart never turns a fail-safe into automatic operation.

Walk-through, killed in the middle of YELLOW: the controller had confirmed YELLOW for the old group. After the restart the engine
sets everything red, tells the controller ALL_RED, waits for the confirmation, and only then resumes scheduling, so a conflicting
green is never produced. If the process died after the commit but before the command was dispatched, the stale YELLOW is never
sent. A failed recovery is retried on the next ticker iteration, never skipped. Recovery is idempotent. Tests: `tests/test_recovery.py`.

A cold start on a free hosting tier triggers this path; the demo junction then briefly shows DEGRADED and heals itself in about
15 seconds.

## 4. Assumptions, questions and requirement issues

- `sequence_no` is monotonic per vehicle, not per junction. The event also carries `junction_id` and `direction`, which the
  requirements do not list but any multi-junction system needs.
- Timer resolution is the ticker interval (about 250 ms): durations are minimums, the real hold is the duration plus up to one tick.
  Timers start at the controller ACK.
- Emergency during a manual hold: emergency wins and the override is audited. Manual during an emergency: rejected.
  A manual hold expires after its TTL and returns control through the normal clearance, never an instant jump.
- A manual request made before `min_green` is accepted but deferred so a green is never cut short.
- FAIL_SAFE exit: only `RETURN_TO_AUTOMATIC`, and only once the controller is ONLINE and reports ALL_RED.
  `RETURN_TO_AUTOMATIC` during an emergency or DEGRADED is rejected.
- A vehicle present for over 30 minutes while the junction runs AUTOMATIC is treated as a sensor ghost and dropped. The limit is per junction (`presence_max_seconds`, 0 = never), it does not run during outages or incidents, and an operator can pause it (`PUT /api/junctions/{id}/queue-hold`).
- The WebSocket ticket is a signed 30 second token (reusable inside that window), connection to the stream is read-only, and
  the origin must be in `CORS_ALLOWED_ORIGINS`.
- Compression is gzip only (Django's built-in middleware). The only zstd/brotli package for Django is unmaintained (last release
  2023), so none was added. See ADR-009 outcome.
- Access tokens are checked against the database on every request (one query), so sign-out, deactivation and role changes apply at once.
- Any signed-in user can read any junction (single-tenant internal tool). Roles are VIEWER, OPERATOR, ADMIN.
- Several workers are supported without Redis: PostgreSQL NOTIFY carries realtime pushes between workers and an advisory lock elects the one ticker (ADR-019). Rate-limit buckets and WebSocket caps stay per worker.
- Free-tier hosting spins down after inactivity and wakes in about a minute; a keep-alive ping is documented.
- Python 3.12 is what the suite runs on (the design docs said 3.13).

## 5. Implementation status and next steps

Done and tested: the domain engine, the data model and constraints, authentication, every endpoint, the ticker, crash recovery,
the controller simulation, the WebSocket stream, concurrency, failure-scenario, query-budget and hardening tests, gzip and a load
script. Details and decisions: `docs/STATUS.md`.

The operator console is done and tested: lint, type check, 243 tests and a production build pass, and its REST and WebSocket
contracts were checked against the running backend. It has not been inspected visually in a browser, and the layout of very wide
junctions (8 or more arms) is checked for geometry only.

Not done: the actual deployment and post-deploy verification. The Render Blueprint (`render.yaml`, database on Supabase) and Vercel config (`frontend/vercel.json`) are written but have never been run (see `docs/10-deployment.md`). The console has not yet been updated for the newest backend features (junction out-of-service and retire, sign-out of a user, device key rotation, the administrative audit log, and making the console call the backend less often): the backend and API are done and tested, the screens are the next pass.

Next steps if this were extended: MQTT or another real device bridge instead of HTTP telemetry; partitioning the audit log by
month; shared rate-limit state across workers (today each worker keeps its own buckets); green-wave coordination between
neighbouring junctions; per-junction access control for multi-site use.

## 6. AI and tool usage

Claude Code (Claude Sonnet 5.5) wrote the implementation, tests and documentation under the specifications in `docs/`, working
test-first where practical and committing feature by feature. Claude chat was used for architecture review and planning. What was
checked by hand or by tooling rather than taken on trust: the full test suite and lint on every change; mutation checks (deliberately
breaking the lock, the origin check, the recovery rule, the throttles and others to confirm the tests fail); a live end-to-end run
against PostgreSQL and uvicorn (login, ticket, WebSocket push, device-key telemetry); `pip-audit` on the pinned dependencies; a
secret scan before every commit; the OpenAPI schema validated with no warnings.

## Security notes

Access JWT 10 minutes (HS256 pinned, issuer and audience checked, no role or email in it, a signing key separate from Django's secret), tied to
a per-device database session and the account's `token_version`: every request verifies both, so revocation is immediate. Sessions are
listable and revocable, and a reused refresh token signs its session out.
Refresh token is an HttpOnly, `SameSite=Strict` cookie scoped to `/api/auth`, rotated on use with a blacklist, and refresh/logout
require an `X-Requested-With` header. Passwords use Argon2id. Device keys are stored as a SHA-256 of a high-entropy secret and shown
once. Every endpoint declares authentication, a role, a strict input serializer (unknown fields, wrong types and untrimmed
identifiers are rejected), an output serializer and a throttle scope. Bodies are capped at 16 KB. Error responses never leak internals
and carry an `X-Request-ID`. Rate limits are token buckets (a burst, then a steady rate, with an honest `Retry-After`); login allows 5 attempts per minute per address and email. Security headers are set on every response.
Details: `docs/07-security.md`.

## Repository layout

```
backend/    Django project (apps: shared, accounts, junctions, telemetry, audit), settings split by environment
frontend/   operator console
api/        openapi.yaml
docs/       specifications, decisions (ADRs), status
```
