"""OpenAPI overview text shown at the top of /api/docs/. Written for someone who has never seen the project."""

DESCRIPTION = """
# Bayline: factory junction interlock API

Bayline decides which corridor direction gets a GREEN at a factory junction, without ever allowing conflicting greens,
and tracks what the (simulated) signal controller **actually** did. Clients send *intents* (telemetry events and operator
commands). Only the engine produces signal states. Nothing in this API writes a raw signal.

## How a junction works
* A junction has **phase groups** (e.g. `NS` = N+S, `EW` = E+W). Directions in one group may be green together; two
  different groups conflict. Topology is data: any number of groups and directions, nothing is hardcoded.
* A switch is always `GREEN -> YELLOW (>= 5 s) -> ALL_RED (>= 2 s) -> GREEN`. Direct GREEN -> GREEN is impossible.
* The engine records **desired** signals, sends a command to the controller, and only treats the change as real when the
  controller **ACKs**. Phase timers start at the ACK. `desired_signals` and `actual_signals` are separate fields.
* **Modes**: `AUTOMATIC` (scheduler decides), `MANUAL` (operator asked for a group, expires), `EMERGENCY` (an emergency
  vehicle is being served), `DEGRADED` (controller fault, self-healing toward ALL_RED), `FAIL_SAFE` (all red, a human must
  return it to automatic).

## Authentication
| Caller | How | Used for |
|---|---|---|
| Person | `Authorization: Bearer <access>` from `POST /api/auth/login` (10 min). Roles: `VIEWER` < `OPERATOR` < `ADMIN` | everything |
| Machine | `Authorization: Device bl_<prefix>_<secret>`. Scopes: `TELEMETRY`, `CONTROLLER` | telemetry events / controller acks |

Browsers get the refresh token as an HttpOnly cookie. Scripts (Postman) send `X-Token-Delivery: body` to receive it in the body.

## Response envelope
Success: `{"success": true, "message": "...", "data": {...}}`.
Error: `{"success": false, "message": "...", "error": {"code": "...", "fields": {...}, "extra": {...}}}`.
Switch on `error.code`, never on `message`. Every response carries `X-Request-ID`; quote it when reporting a problem.

## Error codes
| HTTP | `code` | Meaning |
|---|---|---|
| 400 | `VALIDATION_ERROR` | malformed, unknown field, out of range, unparsable JSON. See `error.fields` |
| 401 | `UNAUTHENTICATED`, `INVALID_CREDENTIALS`, `SESSION_EXPIRED` | missing/expired credentials |
| 403 | `FORBIDDEN` | role or device scope too low |
| 404 | `NOT_FOUND` | junction or command not found |
| 409 | `TRANSITION_IN_PROGRESS` | a manual request conflicts with a clearance already under way |
| 409 | `COMMAND_NOT_ALLOWED` | the current mode does not allow this (EMERGENCY, DEGRADED, FAIL_SAFE) |
| 409 | `EVENT_ID_CONFLICT` | `event_id` was already used for a different junction |
| 429 | `RATE_LIMITED` | throttled; wait `Retry-After` seconds |
| 503 | `JUNCTION_BUSY` | the junction lock timed out; nothing changed; retry after `Retry-After` |
| 503 | `SERVICE_UNAVAILABLE` | the database is unreachable; nothing changed; retry |
| 500 | `INTERNAL_ERROR` | generic; details are in server logs under the request id |

## Idempotency and ordering
* Telemetry is deduplicated by `event_id` (globally unique). A repeat returns `200` with `duplicate: true`.
* `sequence_no` is monotonic **per vehicle**. An event applies only if it is newer than the last one seen for that vehicle;
  late events are recorded as `IGNORED_STALE`. Queue counts are derived from vehicle presence, so they never go negative.
* `POST .../commands` accepts an optional `Idempotency-Key` header. Replaying it returns the stored result.
* Controller acks are idempotent per `command_id`.

## When sensors or the controller fail
| Failure | What the system does |
|---|---|
| Duplicate / replayed event | ignored (`duplicate: true`), nothing applied twice |
| Late / out-of-order event | ignored if older than the vehicle's last sequence; never corrupts queues |
| Bad or skewed timestamp | rejected if outside [-24 h, +60 s]; wait time uses server receive time, never the device clock |
| `VEHICLE_CLEARED` never arrives (ghost vehicle) | the presence expires after a timeout and is audited; the queue self-corrects |
| Detector dead, vehicles never reported | fixed-time fallback: a GREEN with nothing waiting elsewhere rotates to the next group after `recall_seconds`, always through the full clearance |
| Emergency sensor stuck on | the emergency ends after `emergency_timeout_seconds`; a stale vehicle does not restart it |
| Controller NACK, no ACK in time, or ACK that disagrees with the command | DEGRADED: desired goes to ALL_RED and is re-sent up to twice, then FAIL_SAFE |
| Controller reports two conflicting greens | immediate FAIL_SAFE |
| Controller offline | FAIL_SAFE (all red) until a human returns it to automatic after an ACK confirms ALL_RED |
| Server crash mid-transition | on restart the junction goes DEGRADED(RECOVERY) and re-asserts ALL_RED before resuming; no conflicting green is ever sent |
| Database unreachable | `503`, state unchanged; commands leave only after the database commit (outbox) |
"""
