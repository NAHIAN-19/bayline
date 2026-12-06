# 06. API specification

Base path `/api`. JSON only (`Content-Type: application/json`, UTF-8). Max request body 16 KB. Auth header
`Authorization: Bearer <access>` (humans) or `Authorization: Device <key>` (machines). Response envelope = clubverse's
`APIResponse` shape (read it; do not invent a new one). Schema + Swagger UI via drf-spectacular at `/api/schema/` and `/api/docs/`.
URLs are flat, id-based, at most two levels. Paths below are fixed by the assessment or by `docs/rules`.

## Status codes and error codes
| HTTP | `code` | Meaning |
|---|---|---|
| 400 | `VALIDATION_ERROR` | malformed/unknown/out-of-range input (field errors in `errors`), also unparsable JSON |
| 401 | `UNAUTHENTICATED` | missing/invalid/expired credentials |
| 403 | `FORBIDDEN` | role/scope too low |
| 404 | `NOT_FOUND` | junction/command not found (same response for "exists but not allowed" where relevant) |
| 409 | `TRANSITION_IN_PROGRESS` | conflicting manual request mid-transition |
| 409 | `COMMAND_NOT_ALLOWED` | command invalid in the current mode (EMERGENCY, DEGRADED, FAIL_SAFE) |
| 409 | `EVENT_ID_CONFLICT` | `event_id` already used for a different junction |
| 429 | `RATE_LIMITED` | throttled (`Retry-After` header) |
| 503 | `JUNCTION_BUSY` | lock timeout; retry (`Retry-After: 1`) |
| 500 | `INTERNAL_ERROR` | generic message only; details go to logs with the request id |
Every response carries `X-Request-ID`.

## Roles and scopes
VIEWER (reads) < OPERATOR (commands, simulation, ack, telemetry) < ADMIN (create junction). Device keys: `TELEMETRY`
(telemetry only), `CONTROLLER` (ack only).

## Auth
| Endpoint | Auth | Throttle | Notes |
|---|---|---|---|
| `POST /api/auth/login` `{email, password}` | none | `login` 5/min per IP+email | returns `{access, refresh}`; generic error on failure; constant work factor |
| `POST /api/auth/refresh` `{refresh}` | none (token) | `refresh` 30/min per IP | rotates; old refresh blacklisted |
| `POST /api/auth/logout` `{refresh}` | Bearer | `auth` | blacklists refresh |
| `POST /api/auth/ws-ticket` | Bearer | `auth` | returns `{ticket, expires_in: 30}` |
| `GET /api/auth/me` | Bearer | `read` | `{id, email, role}` |

## Junctions
**`GET /api/junctions`** VIEWER, scope `read`. List: `[{id, code, name, mode, controller_status, updated_at}]`. 2 queries max. No pagination needed (small), but cap 100.

**`POST /api/junctions`** ADMIN, scope `junction_create` 10/min. Body:
```json
{ "code": "B", "name": "Junction B",
  "phase_groups": [{"name":"NS","directions":["N","S"]},{"name":"EW","directions":["E","W"]}],
  "timings": {"yellow_seconds":5,"all_red_seconds":2,"min_green_seconds":5,"max_green_seconds":30,"ack_timeout_seconds":3},
  "controller_mode": "AUTO" }
```
`timings` and `controller_mode` optional (defaults). 201 -> snapshot. Errors: 400 (invalid topology/timings, duplicate `code`).
Validation: 2-8 groups; 1-8 directions per group; directions `[A-Z][A-Z0-9_]{0,7}` unique across groups; yellow >= 5, all_red >= 2.

**`GET /api/junctions/{id}`** VIEWER. Snapshot (also pushed over WS):
```json
{ "id":"…","code":"A","name":"Junction A",
  "config":{"phase_groups":[{"name":"NS","directions":["N","S"]},{"name":"EW","directions":["E","W"]}],
            "timings":{"yellow_seconds":5,"all_red_seconds":2,"min_green_seconds":5,"max_green_seconds":30,"ack_timeout_seconds":3},
            "controller_mode":"AUTO"},
  "state":{"version":131,"mode":"AUTOMATIC","phase":"GREEN","active_group":"NS","target_group":null,
           "desired_signals":{"N":"GREEN","S":"GREEN","E":"RED","W":"RED"},
           "actual_signals":{"N":"GREEN","S":"GREEN","E":"RED","W":"RED"},
           "controller_status":"ONLINE","phase_started_at":"…","next_wakeup_at":"…",
           "manual":{"group":null,"expires_at":null},"emergency":{"group":null},
           "pending_command":null,
           "alerts":[{"code":"DESIRED_ACTUAL_MISMATCH","since":"…"}]},
  "queues":{"N":{"count":3,"weighted":9,"oldest_wait_seconds":12.4},"S":{"count":0,"weighted":0,"oldest_wait_seconds":0}},
  "server_time":"…" }
```
`alerts` are derived by the selector (mismatch, pending ack overdue, controller offline, degraded, fail-safe). Budget: <= 3 queries.

**`POST /api/junctions/{id}/commands`** OPERATOR+, scope `command` 30/min per user. Optional header `Idempotency-Key` (<= 64, `[A-Za-z0-9_-]`).
```json
{ "type": "MANUAL_GREEN_REQUEST", "direction": "E", "ttl_seconds": 60 }
{ "type": "RETURN_TO_AUTOMATIC" }
```
Responses: `202` `{command_id, outcome:"ACCEPTED", state:{version, mode, phase}}`; `200` `outcome:"NOOP"`; replay with the
same key returns the stored result with `replayed:true`; `409` with `TRANSITION_IN_PROGRESS` or `COMMAND_NOT_ALLOWED`
(+ current `mode/phase/version` in `extra`); `404`; `400`; `503 JUNCTION_BUSY`. Clients NEVER send signal states.

**`GET /api/junctions/{id}/history`** VIEWER, scope `read`. Query: `event_type` (repeatable), `direction`, `mode`, `from`, `to`
(ISO-8601), `cursor` (last id), `limit` (1-200, default 50). Response:
`{items:[{id, occurred_at, event_type, direction, mode, actor_type, actor_id, correlation_id, state_version, payload}], next_cursor}`.
2 queries max (junction existence + page). Unknown filter values -> 400. Entries are immutable.

## Telemetry
**`POST /api/telemetry/events`** OPERATOR+ or Device(`TELEMETRY`), scope `telemetry` 600/min per principal.
```json
{ "event_id":"7f1c9a52-3b0e-4c1d-9a55-0f2d6a1e8b11", "junction_id":"…uuid…", "direction":"N",
  "vehicle_id":"TRUCK-17", "vehicle_type":"TRUCK",
  "event_type":"VEHICLE_ARRIVED", "sequence_no":42, "timestamp":"2026-12-07T04:15:30Z" }
```
Validation: `event_id`/`vehicle_id` `[A-Za-z0-9_-]{1,64}` (`fullmatch`, ASCII only); `vehicle_type` in the 4 values; `event_type` in
`VEHICLE_ARRIVED|VEHICLE_CLEARED`; `direction` must exist in that junction's config; `sequence_no` integer 0..2^53-1;
`timestamp` timezone-aware, within [now-24h, now+60s]; no unknown keys.
Response: `201` first time (even when ignored) / `200` duplicate:
`{event_id, outcome:"APPLIED|IGNORED_STALE|IGNORED_REDUNDANT|IGNORED_INCONSISTENT", duplicate:false, queue_counts:{"N":3,...}, mode, version}`.
Errors: 400, 404 (junction), 409 `EVENT_ID_CONFLICT`, 503. Query budget <= 6.

## Controller simulation
**`POST /api/controller/ack`** OPERATOR+ or Device(`CONTROLLER`), scope `ack` 120/min.
```json
{ "junction_id":"…", "command_id":12, "result":"ACK", "reported_signals":{"N":"RED","S":"RED","E":"GREEN","W":"GREEN"} }
```
`result` in `ACK|NACK|OFFLINE`; `reported_signals` optional (defaults to desired; supplying a different value simulates divergence).
"Delayed ACK" = the client sends it later than `ack_timeout_seconds` (the simulation panel waits client-side). 200 with
`{command_id, status, mode, version, late:bool}`. Unknown/foreign `command_id` -> 404. Already-resolved -> 200 no-op.

## Health
One endpoint, two depths (no auth, throttled, unknown query parameters ignored so a cache-busting pinger keeps working):
`GET /api/health` is liveness (no DB, trivially cheap; for the keep-alive and Render's health check) -> `{"status":"ok"}`. Liveness is exempt from rate limits (a platform probe must not be starved by strangers sharing its address).
`GET /api/health?check=ready` is readiness (one `SELECT 1`, 503 if the database is down, plus the ticker) -> `{"status":"ok"|"degraded","db":"ok","ticker":{...}}`.
`/api/health/ready` no longer exists (merged into the above).

## WebSocket
`GET /ws/junctions/{id}/?ticket=<ticket>` (read-only). Validated: signed ticket (<= 30 s old), role >= VIEWER, `Origin` in
allow-list, junction exists. Max 5 connections per user. Close codes: 4401 unauthenticated, 4403 forbidden, 4404 not found.
Server -> client messages: `{"type":"snapshot","version":n,"data":<snapshot>}` on connect and after every commit;
`{"type":"audit","data":<history item>}` per new audit entry. Messages <= 16 KB. Clients send nothing (ignored/closed if they do).

## Rate limits: token buckets (`THROTTLE_BUCKETS` in `app_vars.py`)
Each scope is a bucket: it holds `burst` tokens and refills at the sustained rate; every request spends one. A client can burst, then is held
to the steady rate; when the bucket is empty the answer is `429 RATE_LIMITED` with `Retry-After` = seconds until one token exists. No window
edge, so there is no moment when twice the limit gets through.

| Scope | Sustained | Burst | Used by |
|---|---|---|---|
| `login` | 5/min | 5 | login (per IP + email), password change |
| `refresh` | 30/min | 10 | token refresh |
| `auth` | 60/min | 20 | logout, ws-ticket, sessions |
| `read` | 300/min | 60 | all GETs for signed-in users |
| `command` | 30/min | 10 | commands, queue hold |
| `telemetry` | 600/min | 100 | telemetry events |
| `ack` | 120/min | 30 | controller acks |
| `junction_create` | 10/min | 5 | junction create and tune |
| `admin_read` / `admin_write` | 120 / 30 per min | 30 / 10 | users and devices |
| `anon` | 30/min | 10 | health (`check=ready` only) |

Keyed by principal (user id or device key id), else client IP (trusted-proxy aware, `TRUSTED_PROXY_COUNT`). Buckets live in process memory;
with `WEB_CONCURRENCY` workers each worker keeps its own and enforces 1/N of the numbers (capacity rounds up), so the total stays about the same.
