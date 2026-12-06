# 11. Delivery checklist and README outline

Submission (assessment PDF + Google Form): source code, `README.md`, API collection/docs. Partial work is accepted when documented honestly.
Only tick a form checkbox for something that works in the submitted build.

## Rubric items (the Google Form's "Completion Status") mapped to this design
| # | Item | Where it lives | Proof |
|---|---|---|---|
| 1 | Idempotent and out-of-order telemetry ingestion | `telemetry/services.py`, `domain/telemetry.py` | unit tests + duplicate/stale API tests |
| 2 | Deterministic scheduling and starvation prevention | `domain/scoring.py` | table-driven tests, determinism test |
| 3 | Hard safety invariants | `domain/invariants.py`, `state_machine.py`, DB CHECKs | Hypothesis property test |
| 4 | Desired vs actual tracking and degraded mode | `state_machine.py` ack/timeout paths, `ControllerCommand` | tests for NACK, timeout, divergence, late ACK |
| 5 | Emergency preemption and manual override arbitration | `state_machine.py` policy | tests for each policy line in `04` |
| 6 | Concurrency control | row lock in `junctions/services.py` | threaded `test_concurrency.py`, UI stress test |
| 7 | Crash recovery protocol | `junction_recover_all`, README section 3 | `test_recovery.py` (kill mid-YELLOW simulation) |
| 8 | Controller simulation + audit log API | `controller_apis.py`, history API | API tests |
| 9 | Operational dashboard | `components/console/*` | manual walkthrough + component tests |
| 10 | Real-time UI updates + simulation panel | `lib/stream.ts`, ControlPanel | stream tests |
| 11 | Frontend error handling | ErrorBanner, api.ts | component tests |
| 12 | Automated unit/integration tests | backend `pytest`, frontend `vitest` | CI-style run output in README |
Form text fields: Full-Stack Tech Stack = "Django 5.2 + DRF + Channels (WebSockets), PostgreSQL, Vite + React + React Router + Tailwind + TanStack Query, deployed on Render + Vercel".
Concurrency Strategy Used = "Database row locking (SELECT ... FOR UPDATE)". UI Update Mechanism = "WebSockets" (with polling fallback).

## README.md outline (mandatory sections, in this order, plus the essentials)
0. Project name, what it is (3 lines), live URLs, demo credentials policy, quick start (backend, frontend, tests).
1. **Architecture and concurrency strategy**: layers diagram (from `01`), pure domain core, row-lock strategy, why not actors/optimistic locking, lock scope and timeouts.
2. **Scheduling and state machine**: transition table, invariants, scoring formula with the constants, starvation bound, timer/ACK rules.
3. **Crash recovery protocol**: what is persisted, the startup recovery steps, the "killed mid-transition" walk-through.
4. **Assumptions / questions / requirement issues**: `sequence_no` scope (per vehicle), `junction_id` and `direction` added to the event, timer resolution (~250 ms)
   and ACK-based timers, emergency-during-manual policy, manual expiry, FAIL_SAFE exit, compression/WS decisions, Render cold start, JWT deactivation delay,
   anything ambiguous you decided.
5. **Implementation status and next steps**: from `docs/STATUS.md` (completed / partial / not started) and what you would build next (MQTT, partitioning, shared cache, temporary lockout, green-wave coordination).
6. **AI / tool usage**: Claude Code (implementation, tests, docs), Claude chat (architecture review and planning); say what you reviewed and verified yourself.
Also include: API collection location (`api/`), OpenAPI at `/api/docs/`, load-test results, security notes (from `07`), known limitations.

## Final pass before submitting
All checked items true in the deployed build; backend tests green; frontend lint/typecheck/test green; `pip-audit`/`npm audit` reviewed;
no secrets in git (`git log -p | grep -i secret` style check); `.env.example` present; README sections 1-6 filled; Postman/Bruno collection
imports and runs the happy path; service woken up and demo data seeded; Google Form answers match reality.
