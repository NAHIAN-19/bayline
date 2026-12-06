# STATUS: live progress tracker (Claude Code updates this at the end of every session)

Feeds README section 5. Mark each item: `[ ]` not started, `[~]` partial, `[x]` done and tested. Add notes only when useful.

## Build order (dependency order, not a schedule)
1. [x] M0 Scaffold: layout, settings split, pinned requirements, pytest/ruff config, `.env.example`, PostgreSQL connection
2. [x] M1 Domain engine + pure tests (`junctions/domain/`): types, topology, invariants, scoring, telemetry track, state machine, Hypothesis test, purity guard (no database needed)
3. [x] M2 Models + migrations + constraints + audit immutability trigger + `seed_demo`
4. [x] M3 Services + APIs: auth, junctions, telemetry, commands, controller ack, history, health, error codes, throttles, Swagger
5. [x] M4 Ticker + lifespan + recovery + controller adapter (AUTO/MANUAL) + WebSocket consumer and broadcast
6. [x] M5 Concurrency, recovery, failure-scenario, query-budget and hardening tests
7. [x] M6 Frontend: Vite + React console, 134 tests (docs/09). Contracts checked against the live backend; not inspected in a browser
8. [~] M7 gzip + orjson + load script done. NOT done: deployment (Render, Vercel, Postgres, cron-job.org) and post-deploy checks
9. [~] M8 API collection (`api/openapi.yaml`) done; README and form answers: see the end of this file

## Rubric items (see 11-delivery-checklist.md)
- [x] 1 Telemetry idempotency / out-of-order   - [x] 2 Scheduling / starvation   - [x] 3 Safety invariants (domain + Hypothesis + DB CHECKs)
- [x] 4 Desired vs actual / degraded mode   - [x] 5 Emergency / manual arbitration   - [x] 6 Concurrency control (row lock; threaded tests fail without it)
- [x] 7 Crash recovery   - [x] 8 Controller simulation + audit API   - [x] 9 Dashboard   - [x] 10 Real-time UI + simulation panel
- [x] 11 Frontend error handling   - [x] 12 Automated tests (417 backend, 134 frontend)

## Decisions made during implementation (append; if it contradicts an ADR, stop and ask the user)
Engine policy details the specs left open. All are in `state_machine.py` with tests; reverse any you disagree with.
- `RETURN_TO_AUTOMATIC` during EMERGENCY or DEGRADED -> `409 COMMAND_NOT_ALLOWED` (docs/04 only says it works from MANUAL and FAIL_SAFE). Reason: an operator must not cancel an emergency; DEGRADED is mid self-heal.
- An emergency starts only from an APPLIED EMERGENCY arrival event (`on_telemetry(emergency_arrival=...)`) or when DEGRADED recovery finds one still queued. After an `emergency_timeout` a stale queued vehicle does not re-trigger it.
- ACK result `OFFLINE`: the command stays PENDING (it was not executed) and the junction goes FAIL_SAFE with a new safe ALL_RED command that supersedes it.
- FAIL_SAFE keeps its safe ALL_RED command pending until the ack deadline, then goes quiescent (no wakeup, no retries against a dead controller). The timed-out command is remembered, so a late ACK can still be matched and a human can then return the junction to service. (The earlier note here said "always keeps a pending command"; the tests showed the engine is quiescent, which matches docs/04.)
- While GREEN with vehicles waiting elsewhere the engine asks for a wakeup every `RECHECK_SECONDS` = 1 s (wait-time scores change with time); with nothing waiting it asks for none, so an idle junction does no work.
- Phase group names use the same `[A-Z][A-Z0-9_]{0,7}` rule as directions (docs/05 only constrains directions).
- The `ScheduleWakeup` effect listed in docs/04 is omitted: `state.next_wakeup_at` is the schedule (YAGNI).
- Sensor-failure fallbacks (recall rotation, ghost-vehicle expiry): ADR-017. Boot recovery re-sends only the safe command: ADR-018.
- A manual request made before `min_green` has elapsed is accepted but deferred (the desired signals stay GREEN until the minimum is met), never cutting a green short.
- `mode_since` (when the current mode was entered) is persisted so alerts say "FAIL_SAFE since 14:02" and never reset when a sensor event arrives.
- JSON body integers are strict (`"1"` is rejected), and identifier strings are not whitespace-trimmed (`"N\n"` is rejected, not silently cleaned).
- Only `OperationalError`/`InterfaceError` map to `503 Retry-After`; an `IntegrityError` or other database bug is a `500`, so a device never retries a doomed request forever.
- The WebSocket ticket is a signed 30 s token, reusable inside that window (earlier docs and the Swagger summary called it "one-time"; corrected).
- Compression: gzip only, via Django's `GZipMiddleware`. The only approved zstd/br package failed the maintenance check (ADR-009 outcome).
- Python: the dev machine has 3.12.3 only; docs said 3.13. Code and pins work on 3.12; docs/10 now says to set `PYTHON_VERSION` to 3.12.x on Render.
- Dependency pins: Django 5.2.20, DRF 3.18.3, SimpleJWT 5.5.1. `django-filter` and `django-ipware` were approved but never needed and are not installed. `pip-audit` on the pins: no known vulnerabilities (2026-12-06).
- Rule 11 (query budgets): measured numbers are in docs/08. Telemetry ingest costs 7 queries, not the 6 first estimated.
- `seed_demo` in production creates only users whose `DEMO_*_PASSWORD` is set and never prints a secret.

## Open questions for the author (do not guess)
1. Hosting: the backend is deployment-ready (docs/10) but nothing is deployed. Do you want me to prepare `render.yaml` / Vercel project settings, or will you create the services?
2. Commit trailer: commits carry a `Co-Authored-By` line for Claude. Say so if you would rather drop it from future commits.

## Known gaps / deviations
- Frontend: never opened in a real browser (the Chrome extension was unavailable). Lint, type check, tests and build pass, and REST plus WebSocket responses parse against the running backend. A visual pass is still worth doing, especially SVG labels at 8 or more arms.
- Frontend: TypeScript is pinned to 6.0.x (typescript-eslint does not support 7). Vitest uses the threads pool because the forks pool crashed intermittently with jsdom on Node 24. Render coalescing per animation frame (docs/09 draft) was not needed.
- Production WebSocket: Vercel does not proxy WebSockets, so `VITE_WS_URL` must point at the Render host.
- Not deployed yet; no live URLs.
- Single uvicorn worker by design (in-memory channel layer, ADR-004). A single junction handles roughly 45 events/s locally (docs/08); junctions do not block each other.
- A vehicle present for more than 30 minutes while AUTOMATIC is treated as a sensor ghost (ADR-017): per-junction `presence_max_seconds`, paused outside AUTOMATIC and by an operator hold.
- Access tokens stay valid for up to 10 minutes after a user is deactivated (stateless verification); refresh re-checks the database.
- Any signed-in user can read any junction (single-tenant internal tool); there is no per-junction ownership.
