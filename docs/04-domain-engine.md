# 04. Domain engine: state machine, invariants, scoring, policies

Package: `backend/app/junctions/domain/`. Pure Python (stdlib only). Frozen dataclasses in, `(new_state, effects)` out.
Time is an argument (`now: datetime`). No randomness, no I/O. This file is the policy source of truth. Policies marked
"Decision" are author decisions; do not change them without asking.

## Vocabulary (exact enum values)
- Mode: `AUTOMATIC | MANUAL | EMERGENCY | DEGRADED | FAIL_SAFE`
- Phase: `GREEN | YELLOW | ALL_RED`; Signal per direction: `GREEN | YELLOW | RED`
- ControllerStatus: `ONLINE | OFFLINE | UNKNOWN`
- VehicleType priority: `EMERGENCY > TRUCK > FORKLIFT > EMPLOYEE_VEHICLE`
- CommandType: `MANUAL_GREEN_REQUEST | RETURN_TO_AUTOMATIC`; AckResult: `ACK | NACK | OFFLINE`

## Types
`JunctionConfig` (groups, timings, weights), `JunctionState` (mode, phase, active_group, target_group, desired_signals,
actual_signals, controller_status, phase_started_at, next_wakeup_at, manual_group, manual_expires_at, emergency_group,
emergency_started_at, pending_command, degraded_retries, version), `VehicleTrack` (last_seq, present, direction,
vehicle_type, arrived_at), `QueueView` (per direction: count, weighted, oldest_arrival), `Effect` union:
`SendControllerCommand`, `RecordAudit`, `ScheduleWakeup`. The engine returns data; services perform side effects.

## Signals are derived, so conflicting greens are structurally impossible
`desired_signals = derive(config, phase, active_group)`: in GREEN every direction of `active_group` is GREEN, all others RED;
YELLOW the same with YELLOW; ALL_RED everything RED. Only ONE group can be active, so two conflicting greens cannot be
produced by the engine. `actual_signals` is whatever the controller reports and is checked independently (invariant I1).

## Hard safety invariants (each has tests)
| ID | Invariant | Enforced by |
|---|---|---|
| I1 | No two directions in different groups are GREEN at the same time, desired OR actual | derive() design; `invariants.assert_no_conflicting_greens(signals)` called on every produced state and every reported actual state. An actual violation means immediate FAIL_SAFE |
| I2 | GREEN is entered only from ALL_RED. The sequence is GREEN -> YELLOW(>= yellow_seconds) -> ALL_RED(>= all_red_seconds) -> GREEN. No GREEN -> GREEN | `transition()` is the only function that changes phase and it rejects any other edge; config CHECK constraints (yellow >= 5, all_red >= 2) |
| I3 | Clients never write signal states | there is no API field for it; only engine output reaches the adapter |
| I4 | A command to the controller is not an execution: `desired` != `actual` until ACK | `pending_command`, ack deadline, divergence check |
| I5 | Queue counts never negative | counts derived from `VehicleTrack.present`; the track update rule below |
| I6 | Never skip a clearance step, even after a crash or long downtime | one phase step per tick; durations measured from the confirmed start (ACK), never backdated |
Property test (Hypothesis): random interleavings of telemetry/command/ack/tick never violate I1, I2, I5.

## Phase transitions (the only legal edges)
| From | To | When |
|---|---|---|
| GREEN(c) | YELLOW(c) | scheduler decides to switch, or manual request for another group, or emergency preempt (see below) |
| YELLOW(c) | ALL_RED | `yellow_seconds` elapsed since actual YELLOW confirmed |
| ALL_RED | GREEN(target) | `all_red_seconds` elapsed since actual ALL_RED confirmed; `target` chosen at the moment YELLOW began |
Initial state at junction creation: ALL_RED (assumed actual, controller UNKNOWN), mode AUTOMATIC; first GREEN chosen by the scheduler (empty queues: the first group in config order).
If the requested/emergency group is ALREADY GREEN: no transition, hold (extend) GREEN.

## Timer rules (non-blocking, persisted)
`next_wakeup_at` = the earliest of: phase end (after ACK), ack deadline (while a command is PENDING), manual expiry, emergency
timeout. `on_tick(now)` handles only what is due and performs at most ONE phase step. A tick after 1 hour of downtime
therefore moves YELLOW -> ALL_RED (new timer from its ACK), not straight to GREEN (I6).
Phase end timers start when the controller confirms the change (ACK), not when the command was sent.
Durations are minimums; actual hold = duration + up to one ticker interval (~250 ms). Document this in README section 4.

## Controller interaction (desired vs actual)
1. A transition changes `desired_*` and emits `SendControllerCommand(command_id, desired_signals)`. A `ControllerCommand` row
   (PENDING, `ack_deadline = now + ack_timeout_seconds`) is written in the same transaction (outbox, ADR-005).
2. `on_ack(ACK)`: `actual_signals = reported_signals or desired`. Divergence check: if actual != desired -> DEGRADED.
   Else the command is ACKED, `controller_status=ONLINE`, the phase timer starts.
3. `on_ack(NACK)` -> DEGRADED. `on_ack(OFFLINE)` -> `controller_status=OFFLINE` -> FAIL_SAFE.
4. Ack deadline passes with no ACK -> command TIMED_OUT -> DEGRADED.
5. A late ACK for a TIMED_OUT command is recorded (`LATE_ACK`). If it matches the current desired state and no newer
   command exists it counts as confirmation and DEGRADED may self-heal (below); otherwise it is only logged.
6. Duplicate ACK for a resolved command is a no-op (idempotent, 200).

**DEGRADED** (self-heal attempt): automatic progression is suspended. Desired is set to ALL_RED (the safe state) and a new
command is issued; up to `max_degraded_retries` (2) re-issues, each with the ack timeout. When ALL_RED is ACKed and
`actual == desired`, wait `degraded_cooldown_seconds` (10) then resume AUTOMATIC from ALL_RED (normal GREEN entry).
Retries exhausted -> FAIL_SAFE. Emergencies arriving in DEGRADED are queued and apply after recovery.
**FAIL_SAFE** (needs a human): hold ALL_RED (desired), no automatic progression, no emergency preemption (audited as
`EMERGENCY_DURING_FAIL_SAFE`), manual requests rejected (`COMMAND_NOT_ALLOWED`). Exit only via `RETURN_TO_AUTOMATIC` when
`controller_status == ONLINE` and `actual == ALL_RED`; otherwise `409 COMMAND_NOT_ALLOWED`.
Controller `controller_mode`: `AUTO` (simulated controller auto-ACKs after `ack_latency_ms`, default 300) or `MANUAL`
(waits for `POST /api/controller/ack`, used by the simulation panel).

## Scheduling (deterministic scoring)
Per-junction timings (columns on `Junction`, defaults shown): `min_green=5s, max_green=30s, starvation_threshold=30s, max_wait=60s`.
Global constants (in `app_vars.py`, passed into the engine via `JunctionConfig`; not per-junction columns): weights
`EMERGENCY=1000, TRUCK=5, FORKLIFT=3, EMPLOYEE_VEHICLE=1`, `WAIT_COEFF=0.5`, `STARVATION_RATE=5`, `HYSTERESIS=1.25`.
```
Q(g) = sum of weight[type] over vehicles queued in directions of group g        (queue size + priority)
W(g) = now - oldest queued arrival (server received_at) in g, seconds; 0 if empty (wait time)
S(g) = 0                                   if W(g) < starvation_threshold
     = STARVATION_RATE * (W(g) - starvation_threshold)   otherwise              (starvation protection)
score(g) = 0 if queue empty else Q(g) + WAIT_COEFF * W(g) + S(g)
```
Decision, evaluated when mode is AUTOMATIC, phase is GREEN(c) and `green_elapsed >= min_green`:
1. candidates = groups other than c with a non-empty queue. None -> stay GREEN.
2. Any candidate with `W >= max_wait` -> pick the largest W (forced; starvation guarantee).
3. Else if `green_elapsed >= max_green` -> pick argmax score (forced).
4. Else if queue(c) is empty -> pick argmax score.
5. Else pick g* = argmax score; switch only if `score(g*) >= HYSTERESIS * score(c)`.
Tie-break: larger W, then lower config position. Pure function of (state, queues, now): same input, same output.
Starvation bound: ignoring manual/emergency intervals, no queued vehicle waits more than about
`max_wait + min_green + yellow + all_red` once it has waited `max_wait`.
Wait time uses server `received_at`, not the device timestamp (clock skew; KISS).

## Telemetry track rules (out-of-order safe, I5)
Per `(junction, vehicle_id)` a `VehicleTrack(last_seq, present, direction, vehicle_type, arrived_at)`.
- unseen vehicle, `ARRIVED(seq)`: track present=True, last_seq=seq -> APPLIED
- unseen vehicle, `CLEARED(seq)`: track present=False, last_seq=seq (a later lower-seq ARRIVED is stale; net effect 0) -> APPLIED (no queue change)
- `seq <= last_seq` -> IGNORED_STALE (audited; the response says so)
- `ARRIVED` while present, or `CLEARED` while absent, with `seq > last_seq` -> last_seq updated, IGNORED_REDUNDANT
- `CLEARED` with a direction different from the tracked one -> IGNORED_INCONSISTENT (audited)
Queue per direction = count of tracks with `present` in that direction (no separate counter, so single source of truth).
Assumption (README section 4): `sequence_no` is monotonic per vehicle, not per junction; the PDF's event fields also
need `junction_id` and `direction`, which we add.

## Emergency and manual arbitration policy (Decision)
- **Emergency**: `VEHICLE_ARRIVED` with `EMERGENCY` in direction d (group e). Mode -> EMERGENCY with `emergency_group = e`.
  If e is GREEN: hold. Otherwise immediate safe transition: YELLOW(current) -> ALL_RED -> GREEN(e), ignoring `min_green`
  (the clearance sequence is never skipped). Several emergencies: first arrival wins; the next group is served after the
  first clears. Emergency ends when no EMERGENCY vehicle remains queued, or after `emergency_timeout_seconds` (120,
  protects against a lost CLEARED). Then mode -> AUTOMATIC (manual is not restored; the operator re-issues it).
- **Manual `MANUAL_GREEN_REQUEST(direction, ttl_seconds)`**: operator+ only. Sets `manual_group`, mode MANUAL, expiry
  `now + ttl` (default 60, bounds 10-600). Honors `min_green`, then the clearance sequence.
- **Conflicting operator commands**: serialized by the lock, first writer wins. While a transition is in progress
  (YELLOW/ALL_RED) toward a different group: `409 TRANSITION_IN_PROGRESS`. Same group again: NOOP (refreshes nothing, 200).
  A request for the group already GREEN in MANUAL just extends the expiry.
- **Emergency arrives during MANUAL**: emergency wins, manual is cancelled (`MANUAL_OVERRIDDEN_BY_EMERGENCY` audit).
  **Manual request during EMERGENCY**: `409 COMMAND_NOT_ALLOWED`.
- **Manual expiry**: at `manual_expires_at` mode -> AUTOMATIC via the normal clearance sequence if the scheduler picks
  another group; never an instant jump. `RETURN_TO_AUTOMATIC`: mode -> AUTOMATIC immediately (phase untouched).
- DEGRADED/FAIL_SAFE reject manual requests (`COMMAND_NOT_ALLOWED`).

## Crash recovery protocol (Decision: assume nothing about the controller after a restart)
Persisted in Postgres: mode, phase, active/target group, desired/actual signals, `phase_started_at`, `next_wakeup_at`,
pending command with `ack_deadline`, manual/emergency fields, queues (tracks), audit log. A transition is one DB
transaction, so there is no half-applied row.
On startup (ASGI lifespan), `junction_recover_all(now)` for each active junction, under its lock:
1. Set `controller_status=UNKNOWN`. The real controller state is unknown after our crash.
2. Re-dispatch a PENDING command ONLY if it is already the safe ALL_RED (idempotent by `command_id`); a stale GREEN/YELLOW is never
   re-sent, it is superseded by the recovery ALL_RED (ADR-018). Write `RECOVERY_RESUMED` to the audit log.
3. Enter DEGRADED (reason RECOVERY): desired -> ALL_RED, issue the safe command, then follow the normal DEGRADED path
   (ACK -> cooldown -> resume AUTOMATIC). So a crash mid-YELLOW restarts at a safe ALL_RED and never produces a conflicting green.
4. Queues and audit history are already persisted; nothing to rebuild. Idempotent: running recovery twice is harmless.
Note: Render free spin-down/wake triggers this path; that is accepted (and demonstrates recovery).

## Audit event types (stable strings)
`VEHICLE_ARRIVED, VEHICLE_CLEARED, VEHICLE_EVENT_IGNORED, PHASE_CHANGED, MODE_CHANGED, COMMAND_ACCEPTED, COMMAND_REJECTED,
CONTROLLER_COMMAND_SENT, CONTROLLER_ACK, CONTROLLER_NACK, CONTROLLER_OFFLINE, CONTROLLER_TIMEOUT, LATE_ACK,
DESIRED_ACTUAL_DIVERGENCE, EMERGENCY_PREEMPT, EMERGENCY_DURING_FAIL_SAFE, MANUAL_OVERRIDDEN_BY_EMERGENCY, MANUAL_EXPIRED,
FAIL_SAFE_ENTERED, RECOVERY_RESUMED, JUNCTION_CREATED`.

## Sensor and controller failure fallbacks (ADR-017)
What the engine does when the world lies or goes quiet. Each row is covered by an end-to-end test (`test_failure_scenarios.py`).
| Failure | Fallback |
|---|---|
| No sensor reports anything (detectors or gateway dead) | **Recall**: after `recall_seconds` (default 120, 0 = off) of GREEN with nothing waiting elsewhere, rotate to the next group in config order, always through YELLOW and ALL_RED. Fixed-time operation, never a stuck green |
| A sensor is stuck "occupied" (CLEARED never arrives) | A vehicle present longer than the junction's `presence_max_seconds` (default 1800; 0 = never) stops counting immediately while the junction is AUTOMATIC (the scheduler ignores it), and the ticker expires it and audits `VEHICLE_EXPIRED`. The clock is paused outside AUTOMATIC and during an operator queue hold, and restarts afterwards (ADR-017, `domain/presence.py`). Together with `max_green` and `max_wait` it cannot starve another corridor |
| An emergency detector never clears | `emergency_timeout_seconds` (120) ends the emergency; normal scheduling resumes |
| Duplicated, replayed or reordered events | per-vehicle sequence + `event_id` dedupe (see telemetry rules) |
| A device clock is hours off | wait time uses the server receive time; timestamps outside [-24 h, +60 s] are rejected |
| An event names a direction the junction does not have | `400`, nothing recorded |
| Controller never answers | ack timeout -> DEGRADED -> ALL_RED re-sent up to 2 times -> FAIL_SAFE (all red, quiescent, human needed) |
| Controller answers late | recorded as `LATE_ACK`; counts only if it still matches the desired state |
| Controller reports something other than commanded | `DESIRED_ACTUAL_DIVERGENCE` -> DEGRADED; conflicting greens reported -> FAIL_SAFE immediately |
| Controller says it is offline | FAIL_SAFE immediately |
| The process dies at any moment | boot recovery (above) |
| The ticker thread stalls | reading a junction advances an overdue deadline; `/api/health?check=ready` reports `degraded` |

