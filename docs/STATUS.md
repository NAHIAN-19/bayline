# STATUS: live progress tracker (Claude Code updates this at the end of every session)

Feeds README section 5. Mark each item: `[ ]` not started, `[~]` partial, `[x]` done and tested. Add notes only when useful.

## Build order (dependency order, not a schedule)
1. [~] M0 Scaffold: backend done (layout, settings split, requirements pinned, pytest/ruff config, `.env.example`, `manage.py check` clean). NOT done: Postgres connection (waiting for `DATABASE_URL`), `frontend/` (empty, see ADR-016), `api/` collection
2. [x] M1 Domain engine + pure tests (`junctions/domain/`): types, topology, invariants, scoring, telemetry track, state machine, Hypothesis test, purity guard. 118 tests, no DB, ~6 s
3. [ ] M2 Models + migrations + constraints + audit immutability trigger + `seed_demo`
4. [ ] M3 Services + APIs: auth, junctions, telemetry, commands, controller ack, history, health, error codes, throttles
5. [ ] M4 Ticker + lifespan + recovery + controller adapter (AUTO/MANUAL) + WS consumer and broadcast
6. [ ] M5 Concurrency test, recovery test, query-budget tests, security tests
7. [ ] M6 Frontend: login/BFF, console, control panel + stress test, audit, junction management, error states
8. [ ] M7 Compression + orjson + load script; deploy (Render/Vercel/Postgres/cron-job.org); post-deploy checks
9. [ ] M8 README (sections 0-6), API collection, form answers

## Rubric items (see 11-delivery-checklist.md)
- [~] 1 Telemetry idempotency/out-of-order (domain track rules done; API/dedupe by event_id in M3)   - [x] 2 Scheduling/starvation (domain)   - [x] 3 Safety invariants (domain + Hypothesis; DB CHECKs in M2)
- [~] 4 Desired vs actual/degraded (domain done; outbox in M2/M3)   - [~] 5 Emergency/manual arbitration (domain done)   - [ ] 6 Concurrency control
- [~] 7 Crash recovery (domain `on_recover` done; startup wiring in M4)   - [ ] 8 Controller sim + audit API    - [ ] 9 Dashboard
- [ ] 10 Real-time + simulation panel        - [ ] 11 Frontend error handling      - [ ] 12 Automated tests

## Decisions made during implementation (append; if it contradicts an ADR, stop and ask the user)
Engine policy details the specs left open. All are in `state_machine.py` with tests; reverse any you disagree with.
- `RETURN_TO_AUTOMATIC` during EMERGENCY or DEGRADED -> `409 COMMAND_NOT_ALLOWED` (docs/04 only says it works from MANUAL and FAIL_SAFE). Reason: an operator must not cancel an emergency; DEGRADED is mid self-heal.
- An emergency starts only from an APPLIED EMERGENCY arrival event (`on_telemetry(emergency_arrival=...)`) or when DEGRADED recovery finds one still queued. After an `emergency_timeout` a stale queued vehicle does not re-trigger it.
- ACK result `OFFLINE`: the command stays PENDING (it was not executed) and the junction goes FAIL_SAFE with a new safe ALL_RED command that supersedes it.
- FAIL_SAFE always keeps a pending safe ALL_RED command (re-issued after NACK/crash) so an ACK can bring the controller back ONLINE; FAIL_SAFE ack-timeouts do not change mode (a late ACK can still confirm).
- While GREEN with vehicles waiting elsewhere the engine asks for a wakeup every `RECHECK_SECONDS` = 1 s (wait-time scores change with time); with nothing waiting it asks for none, so an idle junction does no work.
- Phase group names use the same `[A-Z][A-Z0-9_]{0,7}` rule as directions (docs/05 only constrains directions).
- The `ScheduleWakeup` effect listed in docs/04 is omitted: `state.next_wakeup_at` is the schedule (YAGNI).
- Python: the dev machine has 3.12.3 only; docs say 3.13. Code and pins work on 3.12. Set `PYTHON_VERSION` on Render deliberately.
- Dependency pins: Django 5.2.20, DRF 3.18.3, SimpleJWT 5.5.1 (versions installed 2026-12-06). Compression middleware package not chosen yet (M7, needs a maintenance check).

## Open questions for the author (do not guess)
1. docs/04 "Crash recovery" step 2 re-dispatches a PENDING command and step 3 then supersedes it with ALL_RED. If the pending command was a GREEN or YELLOW, the controller receives it, then ALL_RED. I implemented the spec literally (`RedispatchCommand` effect) but think re-dispatching a non-safe command after a crash is risky. Proposal: re-dispatch only if the pending command is already ALL_RED; otherwise mark it SUPERSEDED. This also changes ADR-005. One-line change in `_Step.recover`.
2. ADR-016 (Vite + React Router) replaces the Next.js BFF cookie design of ADR-007. How should the refresh token be stored? See ADR-016.

## Known gaps / deviations
(none yet)
