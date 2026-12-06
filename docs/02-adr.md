# 02. Architecture Decision Records

Format: Context -> Decision -> Consequences. Status of all entries: Accepted (2026-12-06).
Changing a decision means a new ADR entry that supersedes the old one, plus telling the user.

## ADR-001: Django 5.2 LTS + DRF on CPython 3.13 (not Rust)
- Context: workload is tens of events/second per junction, and the hard limit is the per-junction DB lock (safety
  requires serialization), not language speed. Deploy target is a 0.1 CPU / 512 MB free tier. Author knows Django/DRF.
- Decision: Django + DRF, psycopg 3, uvicorn. The domain engine is pure Python so it could be ported later.
- Consequences: GIL is not a bottleneck for I/O-bound work. CPU-heavy spots (JSON, password hashing, compression) are
  C extensions or rare/throttled. Revisit only if profiling shows p95 above target at realistic load. Do not use free-threaded Python.

## ADR-002: Functional core, imperative shell on top of HackSoft's styleguide
- Decision: HackSoft layers (APIs / services / selectors) plus `junctions/domain/`: pure functions over frozen
  dataclasses returning `(new_state, effects)`. Services are the only code that locks, reads, writes and commits.
- Consequences: engine is testable with no DB/HTTP (assessment requirement) and property-testable with Hypothesis.
  Slight extra mapping code (model <-> dataclass) is accepted.

## ADR-003: Concurrency = per-junction row lock + DB constraints
- Decision: every mutation does `transaction.atomic()` then `JunctionState.objects.select_for_update(no_key=True).get(pk=...)`.
  `lock_timeout=2s`; timeout returns 503 `JUNCTION_BUSY` with `Retry-After: 1`. The ticker uses `skip_locked=True`.
  `version` increments on every state change (used by clients to ignore stale snapshots).
- Rejected: in-memory actor/queue (breaks with >1 process and loses state on crash); optimistic locking (retry storms
  under the stress test, more code).
- Consequences: events for one junction serialize (by design: safety); junctions run in parallel. Correct across processes.
  Postgres is required even in dev (SQLite ignores row locks, so the claim would be untestable).

## ADR-004: Timers = persisted deadlines + in-process ticker; no Celery/beat/Redis
- Context: 5 s / 2 s timers; Render free has no background workers; cron-job.org minimum interval is ~1 minute.
- Decision: `JunctionState.next_wakeup_at` (nullable, partial-indexed). A ticker thread, started and stopped by ASGI
  lifespan, runs `tick_due_junctions(now)` about every 250 ms (adaptive sleep) and runs recovery on startup. Lazy tick
  also runs on every snapshot GET so a stalled ticker self-corrects. cron-job.org is only a keep-alive ping (`/api/health`).
- Consequences: deadlines survive crashes (they are rows). Phase durations are minimums with about 250 ms resolution
  (documented). No broker, worker, or beat to operate. `RUN_TICKER=0` disables it (tests call tick functions directly).

## ADR-005: Controller commands via transactional outbox + ack timeout
- Decision: a `ControllerCommand` row (status PENDING, `ack_deadline`) is written in the same transaction as the state
  change; the adapter dispatches after commit; boot recovery re-dispatches PENDING commands (the controller dedupes by
  `command_id`). One PENDING command per junction is enforced by a partial unique index. Phase timers start at the ACK
  (the confirmed actual change), so a clearance interval is real, not assumed.
- Consequences: no lost or phantom commands across crashes; matches "desired != actual" requirement exactly.

## ADR-006: Realtime = WebSockets (Channels, in-memory layer) with ticket auth and polling fallback
- Decision: read-only WS `/ws/junctions/{id}/`. Auth by a signed 30 s ticket from `POST /api/auth/ws-ticket` (browsers
  cannot set headers on WS). Server pushes `snapshot` (full, with `version`) and `audit` messages after commit. Clients
  ignore snapshots with `version <=` the one they have, reconnect with backoff, and poll every 2 s while disconnected.
  All writes stay on REST.
- Consequences: no Redis needed. With more than one worker process the layer stays in memory and the workers tell each other about
  changes through PostgreSQL (ADR-019), so channels-redis is still not needed. Channel capacity is small and slow consumers get dropped messages, then resync via the next snapshot.

## ADR-007: Auth = short-lived JWT access tied to a database session + rotating refresh + device API keys (amended 2026-12-06)
- Why auth at all: command and telemetry endpoints are safety-relevant; the backend rules demand authN/authZ on every endpoint.
- Decision: SimpleJWT. Access 10 min, `role` claim, verified statelessly (no DB hit on hot paths). Refresh 24 h,
  rotating with blacklist, passed in the request body (Postman-friendly). The Next.js app stores refresh in an
  HttpOnly first-party cookie via its own `/session/*` route handlers (no third-party cookie problems on
  Safari/Firefox), and keeps the access token in memory. Machines use hashed API keys with scopes `TELEMETRY` or `CONTROLLER`.
  Roles: VIEWER < OPERATOR < ADMIN. Passwords: Argon2id, tuned for the free tier.
- Rejected: opaque tokens (a DB hit per request for no benefit; only one backend); localStorage refresh token (XSS-exposed).
- Consequences (original): a deactivated user keeps working until the access token expires (10 min). Accepted and documented.
- Amendment (author's challenge: "don't tokens get checked each request? if we rotate the token version won't this solve it?"): the
  original trade-off bought nothing here (one backend, one database, an indexed primary-key lookup). Now every access token carries a
  session id (`sid`) and the account's `token_version` (`tv`), and each request runs ONE query: the `UserSession` row must exist, the user must be
  active, and `token_version` must match. The role comes from that same row, not from the token. So sign-out, a deactivation, a role
  change, a password change and "sign out everywhere" all take effect on the very next request. Sessions are per device and listable/revocable
  (`/api/auth/sessions`). Refresh rotation stays one-time-use inside the same session, and presenting an already-used refresh token (after a
  15 s grace for two tabs racing) signs that whole session out, since someone copied it. Cost: +1 query on every person-authenticated
  request (device keys already did a lookup); the budgets in docs/08 include it. Mirrors the pattern in the author's clubverse project.

## ADR-008: Idempotency and ordering
- Decision: telemetry `event_id` is globally unique (unique partial index on `audit.dedupe_key`); a duplicate returns
  `200` with the original outcome. `sequence_no` is per `(junction, vehicle_id)`; an event applies only if `sequence_no >
  last_seq`; otherwise it is recorded as ignored (stale/redundant). Queue counts are derived from tracked vehicle
  presence, so they can never be negative. Commands accept an optional `Idempotency-Key` (unique per user).
  Acks are idempotent per `command_id`.
- Consequences: assumptions about `sequence_no` scope and missing `junction_id`/`direction` fields in the PDF's event
  list go into README section 4.

## ADR-009: Serialization and compression
- Decision: orjson renderer. Response compression negotiated PER REQUEST via `Accept-Encoding` (HTTP has no
  "handshake" negotiation; each request is negotiated): preference zstd > br > gzip using a maintained middleware
  library, low levels (br quality 4, zstd 3, gzip 5), minimum body 512 B, JSON types only. Skip if `Content-Encoding`
  is already set (a proxy may already compress). WebSocket per-message deflate OFF (tiny messages; it costs memory per connection).
- Verify after deploy with `curl -H "Accept-Encoding: br" -I`. If the platform proxy already compresses, disable the middleware.
- **Outcome (2026-12-06, amended with user delegation):** gzip only, via Django's built-in `GZipMiddleware`. The maintenance check required
  above failed for the only approved zstd/br package (`django-compression-middleware`: last release 2023-03, supports Django <= 3.2), so no
  third-party dependency was added. See `08-performance.md`.

## ADR-010: IDs, pagination, URLs
- Junction id = UUID (non-guessable in URLs). Audit and command ids = bigint (ordering/keyset). Keyset pagination
  (`cursor` = last id) for history; never `OFFSET`, never `COUNT(*)` of the log. URLs are flat, id-based, at most two
  levels, filters in the query string. Paths mandated by the PDF are used exactly.

## ADR-011: Topology is data
- Decision: `Junction.phase_groups` = ordered list of `{name, directions[]}`; any two different groups conflict; validated
  at creation (>= 2 groups, unique directions, caps). Engine, API, and UI iterate config; nothing assumes four directions.

## ADR-012: Audit log immutability
- Decision: the app never updates or deletes audit rows (model blocks it), and a Postgres trigger rejects UPDATE/DELETE.
  Retention/partitioning is documented as a next step, not built.

## ADR-013: Deployment topology
- Decision: Vercel (frontend) + Render free web service (backend) + Postgres (Render free, or Neon/Supabase if reviewers may
  look after 30 days). cron-job.org pings `/api/health` every ~10 min. See `10-deployment.md`.
- Amended by ADR-022 (2026-12-07): the database is Supabase and the console calls the API directly on its own subdomain (no Vercel rewrite).

## ADR-014: Testing strategy
- Decision: pytest + pytest-django on real Postgres. Domain tests are pure (no DB marker). Hypothesis state-machine
  test asserts "no conflicting greens; GREEN is only entered from ALL_RED". A threaded concurrency test (`TransactionTestCase`)
  fires mixed events at one junction and asserts invariants. `assertNumQueries` on hot endpoints. Frontend: vitest +
  Testing Library for the stream hook and the version guard.

## ADR-015: No Django admin, no sessions, no CSRF surface
- Decision: token auth only; admin app not installed (smaller attack surface). Seeding via management command `seed_demo`.

## ADR-016: Frontend = Vite + React + React Router (supersedes the Next.js parts of ADR-007, ADR-013, docs/09, docs/10)
- Status: ACCEPTED. Stack change by the author (2026-12-06: "use vite, react router"). Refresh-token storage decided under the author's
  delegation ("choose the best course of action in a real-life scenario"): option (a) below.
- Context: the console is a client-rendered app behind login; SSR adds nothing (docs/09 already says so). Vite gives fast dev/HMR and a
  small static build. The Next.js route handlers (`/session/*`) were what set the HttpOnly first-party refresh cookie (ADR-007), so that
  piece needed a new home.
- Decision (stack): Vite + React + TypeScript (strict) + React Router + Tailwind + `@tanstack/react-query` + `zod` + `react-hook-form`
  + `sonner` + Radix primitives; tests with `vitest` + Testing Library. Env names `VITE_API_URL`, `VITE_WS_URL`. Hosting stays Vercel (static).
- Decision (refresh token): **Django sets the cookie itself** (`bayline_refresh`: HttpOnly, Secure in prod, `SameSite=Strict`, `Path=/api/auth`) and
  the Vercel deployment rewrites `/api/*` to Render so the browser sees one origin (**superseded by ADR-022**: the console now calls the API directly, same-site, with an Origin check). Refresh requires an `X-Requested-With` header.
  Scripts and Postman opt in to the refresh token in the response body with `X-Token-Delivery: body`. The access token is memory-only.
  The WebSocket does not use the cookie: it takes a 30 s signed ticket from `POST /api/auth/ws-ticket` and connects straight to Render (a
  rewrite cannot carry WebSockets), guarded by an Origin allow-list.
- Rejected: (b) a Vercel serverless BFF that holds the cookie and calls Django server-side: a second deployable that handles every token, for no gain
  once same-origin rewrites exist. (c) refresh token in memory only: every page reload would log an operator out of a control room screen.
- Consequences: the web client is all static. The cookie is only usable same-origin, so local development goes through the Vite proxy and
  production through the Vercel rewrite (edit the host in `frontend/vercel.json`). If the SPA and API ever sit on different sites, the cookie
  design must be revisited.

## ADR-017: Sensor-failure fallbacks (recall rotation, ghost-vehicle expiry)
- Status: ACCEPTED (2026-12-06, author delegated "choose the best course of action in a real-life scenario"). Amended 2026-12-06 (see below).
- Context: a safety system must stay safe and useful when its inputs are wrong, not only when its inputs are good. The assessment asks
  for degraded modes for the controller; nothing covered sensors. Two realistic faults: all detectors silent, and one detector stuck
  "occupied".
- Decision: (1) `Junction.recall_seconds` (default 120, 0 disables): a GREEN with nothing waiting elsewhere for that long rotates to
  the next group in config order through the normal clearance. (2) A vehicle present longer than `Junction.presence_max_seconds`
  (default 1800, 0 = never, otherwise 60-86400, set per junction by an ADMIN) is a ghost: the scheduler ignores it at once (selector
  cutoff) and the ticker expires and audits it (`VEHICLE_EXPIRED`). (3) Existing guards stay: `max_green`, `max_wait`, emergency timeout,
  server-time waits.
- Amendment (the first version wrote off real queues): a real incident (accident, roadworks, a controller outage) also keeps vehicles
  "present" for a long time, and a flat 15-minute rule would silently erase a genuine queue. The pure rule in `domain/presence.py` now
  says: expiry runs only while the junction is AUTOMATIC (nobody is being served in MANUAL, EMERGENCY, DEGRADED or FAIL_SAFE, so the clock
  does not run); returning to AUTOMATIC, an operator hold ending, or an admin changing `presence_max_seconds` gives every vehicle a fresh window; an OPERATOR can pause the sweep
  with `PUT /api/junctions/{id}/queue-hold` (60-14400 s, ends by itself, `DELETE` ends it sooner, audited, bumps the version).
- Consequences: a dead sensor degrades the junction to fixed-time operation instead of freezing it, and an incident or outage does not
  erase the queue. A stuck sensor in AUTOMATIC still clears after the limit unless an operator holds. An ADMIN can raise the limit or turn it off per junction.
  New audit event types `VEHICLE_EXPIRED`, `QUEUE_HOLD_SET`, `QUEUE_HOLD_RELEASED`, `JUNCTION_UPDATED`.

## ADR-018: Boot recovery re-sends only the safe command
- Status: ACCEPTED (2026-12-06). Amends the recovery steps in docs/04 and ADR-005.
- Context: the first recovery design re-dispatched every PENDING command. A pending YELLOW or GREEN from before the crash is a statement
  about a world that no longer exists; sending it after a restart could move a controller we know nothing about.
- Decision: recovery re-dispatches a pending command only if it is already ALL_RED. Anything else is superseded by the recovery ALL_RED
  command. The rule lives in the pure domain (`_Step.recover`), where it is unit-tested; the services simply perform the effects they are given.
- Consequences: the first words a restarted engine says to the controller are always "all red". Tested for a crash mid-YELLOW, after
  commit but before dispatch, while GREEN, and in FAIL_SAFE (`test_recovery.py`).


## ADR-019: Several workers without Redis (PostgreSQL NOTIFY fan-out, advisory-lock ticker leader)
- Status: ACCEPTED (2026-12-06). Amends ADR-004 and ADR-006 (which assumed one process) and the "`--workers 1` is required" rule in docs/10.
- Context: one worker means one crash or one slow request stalls the whole service. Redis and Celery are out of scope (ADR-004), but
  PostgreSQL is already the only shared state and can carry both jobs.
- Decision:
  1. Realtime: every worker keeps its in-memory channel layer for its own sockets. After a commit the worker also sends
     `pg_notify('bayline_junction', {junction_id, version, audit_ids, origin})`. Each worker listens on one dedicated connection,
     skips messages it sent itself, and for a watched junction loads the current snapshot (and any new audit rows) from the database and
     pushes to its local sockets. The payload carries ids and a version only (8000 byte NOTIFY limit, no data leaks through the channel),
     and a worker that has already pushed that version ignores the notification (coalescing). After the listener reconnects every watched
     junction is resent once, because NOTIFY is not queued for a disconnected listener.
  2. Ticker: exactly one worker runs it. Leadership is a session-level `pg_try_advisory_lock` on a dedicated, non-pooled connection.
     The lock disappears when that connection dies (crash, SIGKILL, network loss), so a standby takes over within its poll interval and
     re-runs boot recovery (ADR-018) before ticking. The leader re-checks that it still holds the lock every few seconds and steps down if not.
  3. Everything else was already multi-process safe: per-junction row locks (ADR-003), `SKIP LOCKED` in the ticker, the outbox.
- Verified on a real stack: two uvicorn supervisors with two workers each; a WebSocket on one process receives snapshot and audit frames
  for a write made through another in 25 to 65 ms; killing the leader with SIGKILL moved leadership and re-ran recovery in about 1 s;
  exactly one advisory lock is ever held.
- Consequences: per-worker memory is about 75 to 100 MB (leader highest), so two workers fit in 512 MB. Token buckets, WebSocket
  connection counts and the per-user cap are per worker (limits are divided by `WEB_CONCURRENCY`, so totals stay close). A long
  PostgreSQL outage pauses fan-out until the listener reconnects; clients already poll every 2 s while disconnected, so the console
  recovers on its own. `/api/health?check=ready` reports `role` and `leader_present`; a standby reports `degraded` while no process holds the lock (a standby polls every 2 s, so the gap after a crash is short).

## ADR-020: Junction lifecycle: out of service, retired
- Status: ACCEPTED (2026-12-07), under the author's request ("incase of accident or such that side can be deactivated and manually handled", "admin should be able to crud junction") and delegation of the details.
- Context: a junction could be created and tuned but never taken out of use. An accident or roadworks needs the lights held safe while people direct traffic by hand, and a junction created by mistake needs removing without breaking the immutable history (ADR-012).
- Decision: `Junction.status` is `ACTIVE`, `OUT_OF_SERVICE` or `RETIRED` (the unused `is_active` flag is removed).
  1. `OUT_OF_SERVICE` is a status, not a new engine mode: the engine is told to enter FAIL_SAFE (all red, no progression, a human decides: `on_out_of_service`, pure and tested without a database). Reusing FAIL_SAFE means no new mode for the console, the history filters or the recovery code, and the engine keeps its one safe-state implementation. A flag on the junction additionally refuses `RETURN_TO_AUTOMATIC` (`409 JUNCTION_OUT_OF_SERVICE`), so the safe state cannot be cancelled by accident. Sensors keep reporting and queues keep counting, so the queue is right when it returns.
  2. Taking a junction out and putting it back is an OPERATOR action (`PUT /api/junctions/{id}/status`), not ADMIN: the person on shift is who sees the accident and must act first, and the move is towards the safe state. Putting it back resumes AUTOMATIC only if the controller confirms all red; otherwise it stays FAIL_SAFE and an operator finishes with `RETURN_TO_AUTOMATIC`. Both directions are audited with who and why.
  3. "Delete" is retirement (`DELETE /api/junctions/{id}`, ADMIN): allowed only from `OUT_OF_SERVICE`, so a running junction cannot vanish. The audit rows have a PROTECT foreign key and a trigger that refuses deletes (ADR-012), so a real delete is impossible by design. `RETIRED` junctions are hidden from lists, refuse commands, telemetry and edits (404), are skipped by the ticker and boot recovery, keep a readable snapshot and history, and keep their code reserved. There is no undo through the API.
- Rejected: a new engine `Mode` (touches every consumer of the mode enum and the PDF's listed modes for little gain); ADMIN-only status changes (the wrong person is on shift when it matters); deleting rows (breaks ADR-012).
- Consequences: the junction list and snapshot gain `status`, `status_reason`, `status_changed_at` (additive: the console ignores unknown fields). The frontend needs a control for it (held for the frontend pass).

## ADR-021: Administrative audit log
- Status: ACCEPTED (2026-12-07), under the author's request ("admin actions should be properly audited and shown to admins").
- Decision: a second append-only table, `AdminAuditEntry` (same `ImmutableModel` plus trigger as ADR-012), records who changed accounts, device keys and junctions: user created, updated (with old and new role or status; a password reset as the word `reset`), signed out; device created, updated, key rotated (never the key); junction created, updated, status changed, retired. Each entry is written in the same transaction as the change, so an unrecorded admin action cannot happen (a test breaks the writer and asserts the change rolls back). `GET /api/audit-log` (ADMIN) lists it with search, filters, sort and offset paging.
  Operator status changes are included: they are the most consequential change an OPERATOR can make. The first administrator (`createsuperuser`) is recorded as a system action (actor null).
- Why a second table: `AuditLog` is per junction and keyset-paged by junction; accounts and devices belong to no junction, and the readers differ (operators read history; only admins read this).
- Not recorded: sign-ins, password changes by the user themselves, failed attempts (they go to the security log). A log of those is a separate decision.

## ADR-022: Deployment: direct API on its own subdomain, Supabase session pooler, TLS everywhere
- Status: ACCEPTED (2026-12-07). Supersedes the Vercel-rewrite part of ADR-016 and the database choice in ADR-013. Under the author's statement: the console will live at `bayline.norela.dev`, the API at `bayline-api.norela.dev`, the database on Supabase.
- Decision:
  1. The browser calls the API directly (CORS, exact origin, credentials). Both names share a registrable domain, so they are same-site and the `SameSite=Strict` refresh cookie still works. Cookie use is additionally restricted to our console: the refresh/logout calls need `X-Requested-With` and an `Origin` on the allow-list (siblings under the same registrable domain are same-site, so `SameSite` alone would not stop a compromised sibling).
  2. Database: Supabase **session pooler** (port 5432), because the listener (`LISTEN/NOTIFY`, ADR-019) and the leader lock (session advisory lock, ADR-019) need session state that a transaction-mode pooler drops. Timeouts are sent as SQL after connecting, not as startup options, which poolers refuse. TLS is on by default for a remote database in production. Supabase's public REST "Data API" is shut out of our tables after every migrate (row level security on, `anon` and `authenticated` revoked), because it exposes `public` tables to the public key by default.
  3. Production admits only TLS: HTTPS redirect (not for the liveness probe) and HSTS; WebSocket handshakes must arrive over TLS (via `X-Forwarded-Proto`) from an allowed origin; `ALLOWED_HOSTS` is the API name plus Render's own hostname.
  4. `TRUSTED_PROXY_COUNT=1` (Render only). The per-account login bucket (`login_account`) is removed at the author's request ("per account login limit might not be needed right now"): the forged-address caveat in docs/07 stays, and the answer is the same as before (use the platform's address, verify after deploying).
- Rejected: keeping the Vercel rewrite (an extra hop, a longer address chain, one more place to misconfigure; WebSockets could not use it anyway); the direct Supabase host (IPv6-only without a paid add-on); the transaction pooler (breaks ADR-019); a shared-secret header from a gateway (cannot be added by static hosting; see docs/10).
- Consequences: nothing here was verified on the real platforms; docs/10 lists the post-deploy checks.
