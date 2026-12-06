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
| 409 | `JUNCTION_OUT_OF_SERVICE` | `RETURN_TO_AUTOMATIC` while the junction is out of service (put it back in service first) |
| 409 | `JUNCTION_NOT_OUT_OF_SERVICE` | retiring a junction that is still in service |
| 409 | `CANNOT_MODIFY_SELF` | an administrator changing, or signing out, their own account through the admin endpoints |
| 409 | `EVENT_ID_CONFLICT` | `event_id` already used for a different junction |
| 429 | `RATE_LIMITED` | throttled (`Retry-After` header) |
| 503 | `JUNCTION_BUSY` | lock timeout; retry (`Retry-After: 1`) |
| 500 | `INTERNAL_ERROR` | generic message only; details go to logs with the request id |
Every response carries `X-Request-ID`.

## Roles and scopes
VIEWER (read junctions, snapshots, history, the live stream, and manage their own account) < OPERATOR (commands, queue hold, simulation, ack,
telemetry, taking a junction out of service and back) < ADMIN (create, tune and retire junctions, manage users and device keys, read the administrative audit log; an ADMIN can also do everything an OPERATOR can, including controlling the lights). Device keys: `TELEMETRY` (telemetry only), `CONTROLLER` (ack only);
a device is never admitted by role and has no read access. The role is read from the database on every request, so a demotion or deactivation applies at once.
The complete caller x route table is enforced by `app/shared/tests/test_permission_matrix.py`.

## Auth
Access token: 10 minutes, checked against the database on every request (the session exists, the account is active, `token_version` matches). Refresh token: HttpOnly
`SameSite=Strict` cookie on `/api/auth` for browsers, or in the body when `X-Token-Delivery: body` is sent (Postman, scripts). Cookie-based calls need `X-Requested-With`.
| Endpoint | Auth | Throttle | Notes |
|---|---|---|---|
| `POST /api/auth/login` `{email, password}` | none | `login` | `{access, expires_in, user}` (+ `refresh` with `X-Token-Delivery: body`); one generic error for every failure; constant work factor; starts a session (one per device) |
| `POST /api/auth/refresh` | refresh token (cookie or body); the cookie is honoured only with `X-Requested-With` AND an `Origin` on the CORS allow-list (else 401 `SESSION_EXPIRED`) | `refresh` | rotates inside the same session; the old token is blacklisted; presenting an already-used token ends that sign-in (15 s grace for two tabs racing) |
| `POST /api/auth/logout` `{refresh?, everywhere?}` | none (token) | `auth` | quiet for a plain sign-out (when the cookie does the work the `Origin` must be on the allow-list, as for refresh); `everywhere: true` rotates `token_version`, deletes every session, and answers 401 `SESSION_EXPIRED` when there is no usable refresh token |
| `GET /api/auth/me` | any role | `read` | `{id, email, role}` |
| `GET /api/auth/sessions` | any role | `auth` | my signed-in devices, newest activity first, the current one marked |
| `DELETE /api/auth/sessions/{id}` | any role | `auth` | sign one device out; 404 for a session that is not mine |
| `POST /api/auth/password` `{current_password, new_password}` | any role | `login` | needs the current password; ends every session |
| `POST /api/auth/ws-ticket` | any role | `auth` | `{ticket, expires_in: 30}` |

## Junctions
**`GET /api/junctions`** VIEWER, scope `read`. List: `[{id, code, name, status, mode, controller_status, updated_at}]`. Query: `search` (substring of code or name, wildcards are literal),
`mode`, `controller_status`, `status` (`ACTIVE`, `OUT_OF_SERVICE`, `RETIRED`; retired junctions are hidden unless asked for), `sort` (`code` default, `name`, `mode`, `updated_at`; prefix `-` for descending), `limit` (1-100, default 100). Unknown parameters and values -> 400.

**`POST /api/junctions`** ADMIN, scope `junction_create` 10/min. Body:
```json
{ "code": "B", "name": "Junction B",
  "phase_groups": [{"name":"NS","directions":["N","S"]},{"name":"EW","directions":["E","W"]}],
  "timings": {"yellow_seconds":5,"all_red_seconds":2,"min_green_seconds":5,"max_green_seconds":30,"ack_timeout_seconds":3},
  "controller_mode": "AUTO" }
```
`timings` and `controller_mode` optional (defaults). 201 -> snapshot. Errors: 400 (invalid topology/timings, duplicate `code`).
Validation: 2-8 groups; 1-8 directions per group; directions `[A-Z][A-Z0-9_]{0,7}` unique across groups; yellow >= 5, all_red >= 2.

**`PATCH /api/junctions/{id}`** ADMIN, scope `junction_create`. Body (all optional): `name`, `controller_mode`, `timings` (any subset of the timing keys below plus
`recall_seconds` and `presence_max_seconds`). Same bounds as create (yellow >= 5, all_red >= 2, `max_green > min_green`; `presence_max_seconds` is 0 = never, else 60-86400, default 1800). The topology
(`phase_groups`) cannot be edited. Runs under the junction lock and is audited as `JUNCTION_UPDATED`. 200 -> snapshot; 400, 404, 503 `JUNCTION_BUSY`.

**`PUT /api/junctions/{id}/queue-hold`** OPERATOR+, scope `command`. Body `{ttl_seconds?}` (60-14400, default 1800). Pauses ghost-vehicle expiry while the sensors are right but vehicles are really stuck
(accident, roadworks); never changes a signal. Ends after the TTL or with `DELETE`; afterwards every vehicle gets a fresh expiry window. Audited as `QUEUE_HOLD_SET`. **`DELETE /api/junctions/{id}/queue-hold`** ends it now
(no-op when none is active; `QUEUE_HOLD_RELEASED`).

**`PUT /api/junctions/{id}/status`** OPERATOR+, scope `command`. Body `{status: "OUT_OF_SERVICE"|"ACTIVE", reason?}`; `reason` (<= 200) is required for `OUT_OF_SERVICE`. Takes a junction out of service (accident, roadworks) or puts it back (ADR-020).
Out: the engine drives it to the safe all red and holds it there (mode `FAIL_SAFE`): nothing progresses on its own, manual green and `RETURN_TO_AUTOMATIC` are refused (`409 JUNCTION_OUT_OF_SERVICE`), sensors keep reporting and queues keep counting.
Back: the junction resumes AUTOMATIC if the controller confirms all red, otherwise it stays `FAIL_SAFE` and an operator finishes with `RETURN_TO_AUTOMATIC`. The same status again changes nothing. Audited (`JUNCTION_OUT_OF_SERVICE` / `JUNCTION_IN_SERVICE` in the junction history, `JUNCTION_STATUS_CHANGED` in the admin log) with who and why.
**`DELETE /api/junctions/{id}`** ADMIN, scope `junction_create`. Retires the junction: allowed only when it is `OUT_OF_SERVICE` (`409 JUNCTION_NOT_OUT_OF_SERVICE` otherwise). Its history is immutable (ADR-012) so it is retired, not erased: status `RETIRED`, commands, telemetry, acks and edits answer 404, the ticker and boot recovery skip it, lists hide it, its snapshot and history stay readable, its code stays reserved. No undo through the API.

**`GET /api/junctions/{id}`** VIEWER. Snapshot (also pushed over WS):
```json
{ "id":"…","code":"A","name":"Junction A",
  "config":{"phase_groups":[{"name":"NS","directions":["N","S"]},{"name":"EW","directions":["E","W"]}],
            "timings":{"yellow_seconds":5,"all_red_seconds":2,"min_green_seconds":5,"max_green_seconds":30,"ack_timeout_seconds":3,"recall_seconds":120,"presence_max_seconds":1800},
            "controller_mode":"AUTO"},
  "state":{"version":131,"mode":"AUTOMATIC","phase":"GREEN","active_group":"NS","target_group":null,
           "desired_signals":{"N":"GREEN","S":"GREEN","E":"RED","W":"RED"},
           "actual_signals":{"N":"GREEN","S":"GREEN","E":"RED","W":"RED"},
           "controller_status":"ONLINE","phase_started_at":"…","next_wakeup_at":"…",
           "manual":{"group":null,"expires_at":null},"emergency":{"group":null},"queue_hold_until":null,
           "pending_command":null,
           "alerts":[{"code":"DESIRED_ACTUAL_MISMATCH","since":"…"}]},
  "queues":{"N":{"count":3,"weighted":9,"oldest_wait_seconds":12.4},"S":{"count":0,"weighted":0,"oldest_wait_seconds":0}},
  "server_time":"…" }
```
`alerts` are derived by the selector (mismatch, pending ack overdue, controller offline, degraded, fail-safe, `QUEUE_HOLD`). Budget: <= 3 queries.

**`POST /api/junctions/{id}/commands`** OPERATOR+, scope `command` 30/min per user. Optional header `Idempotency-Key` (<= 64, `[A-Za-z0-9_-]`).
```json
{ "type": "MANUAL_GREEN_REQUEST", "direction": "E", "ttl_seconds": 60 }
{ "type": "RETURN_TO_AUTOMATIC" }
```
Responses: `202` `{command_id, outcome:"ACCEPTED", state:{version, mode, phase}}`; `200` `outcome:"NOOP"`; replay with the
same key returns the stored result with `replayed:true`; `409` with `TRANSITION_IN_PROGRESS` or `COMMAND_NOT_ALLOWED`
(+ current `mode/phase/version` in `extra`); `404`; `400`; `503 JUNCTION_BUSY`. Clients NEVER send signal states.

**`GET /api/junctions/{id}/history`** VIEWER, scope `read`. Query: `event_type` (repeatable), `direction`, `mode`, `actor_type` (`SYSTEM`, `OPERATOR`, `DEVICE`), `search` (substring of the event type, direction, actor id or payload text, e.g. a vehicle id; wildcards are literal), `since`, `until`
(ISO-8601 with offset), `sort` (`newest` default, `oldest`), `cursor` (keyset: pass `next_cursor` back, same `sort`), `limit` (1-200, default 50). Response:
`{items:[{id, occurred_at, event_type, direction, mode, actor_type, actor_id, correlation_id, state_version, payload}], next_cursor}`.
2 queries max (junction existence + page). Unknown filter values -> 400. Entries are immutable.

## Administration (ADMIN only)
Small tables, so lists use `limit` (1-100) and `offset` pages: `{items, total, limit, offset}`. Writes use scope `admin_write`, reads `admin_read`.
| Endpoint | Notes |
|---|---|
| `GET /api/users` | query: `search` (email), `role`, `is_active`, `sort` (`email`, `created_at`, `role`; `-` prefix descends), `limit`, `offset` |
| `POST /api/users` `{email, password, role?}` | 201; password must pass the validators (min 12, not common); duplicate email (case-insensitive) -> 400 |
| `PATCH /api/users/{id}` `{role?, is_active?, password?}` | any real change rotates `token_version` and deletes the user's sessions, so it applies at once. An administrator cannot change their own role, status or password here (409 `CANNOT_MODIFY_SELF`; own password: `/api/auth/password`) |
| `GET /api/devices` | query: `search` (name), `scope`, `is_active`, `sort`, `limit`, `offset` |
| `POST /api/devices` `{name, scope}` | 201; the plaintext key `bl_<prefix>_<secret>` is in this response ONLY and is stored hashed |
| `PATCH /api/devices/{id}` `{name?, is_active?}` | deactivating revokes the key immediately |
| `POST /api/devices/{id}/rotate-key` | replaces the key in place (it leaked, or someone who knew it left): the old one stops working at once, the new plaintext is in this response ONLY, the device keeps its name, scope and history, a revoked device stays revoked |
| `POST /api/users/{id}/sign-out` | signs that person out of every device at once (their access tokens fail on the next request and their live streams close); the account stays usable. Not for yourself (409 `CANNOT_MODIFY_SELF`). `{sessions_ended}` |
| `GET /api/audit-log` | the administrative audit log (ADR-021), newest first: `{items: [{id, occurred_at, action, target_type, target_id, target_label, detail, correlation_id, actor: {id, email}\|null}], total, limit, offset}`. Query: `search` (target, actor email or action), `action`, `target_type` (`USER`, `DEVICE`, `JUNCTION`), `actor_id`, `from`, `to`, `sort` (`newest` default, `oldest`), `limit`, `offset`. Scope `admin_read` |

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
