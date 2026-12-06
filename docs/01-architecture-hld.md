# 01. High-level architecture

## Components
```
 Browser (Vite SPA on Vercel)                         Devices / simulation panel
   |  REST (Bearer JWT)    |  WS (30 s signed ticket)         |  REST (device key or operator JWT)
   v                       v                               v
+---------------------------------------------------------------------------------+
| ASGI workers on Render (uvicorn, WEB_CONCURRENCY, default 2; one is ticker leader)|
|                                                                                 |
|  Transport layer      DRF APIs (thin)  |  Channels WS consumers (read-only)     |
|        |                                        ^                               |
|  Service layer        services.py (transactions, locks, orchestration)          |
|        |        \                                |                              |
|        |         `--> Selectors (read-only)      | after-commit broadcast        |
|        v                                         |                               |
|  Domain engine (pure Python)   state machine / invariants / scoring / track     |
|        |  returns (new_state, effects)                                          |
|        v                                                                        |
|  Controller adapter (port)  SimulatedController: outbox command + ack           |
|                                                                                 |
|  Ticker thread (started by ASGI lifespan): advances due junctions, ack timeouts,|
|  manual expiry; runs crash recovery on startup                                  |
+------------------------------------------|--------------------------------------+
                                           v
                          PostgreSQL: junction state, queues, commands, audit log
```

## Layers (strict, one-way dependencies: API -> service -> {selector, domain, adapter} -> models)
| Layer | Lives in | May | May NOT |
|---|---|---|---|
| Transport | `apis/`, `consumers.py` | parse, validate (input serializer), call ONE service/selector, respond | business logic, queries, writes |
| Service | `services.py` | orchestrate, lock, transact, call domain + adapter, persist, audit | import `request`, build HTTP responses |
| Selector | `selectors.py` | read-only optimized queries | write |
| Domain | `junctions/domain/` | decide (pure functions on dataclasses) | import Django/DRF/Channels, touch DB/clock/random/network |
| Adapter | `junctions/controller/` | talk to a controller through the `ControllerPort` protocol | decide anything |
| Middleware | `shared/middleware.py` | request id, timing, headers | business logic, DB writes |

## Key flows
**Telemetry** `POST /api/telemetry/events`: authenticate -> strict validate -> fast duplicate check (read) ->
`transaction.atomic` + lock `JunctionState` -> domain `apply_vehicle_event` (track/out-of-order) -> domain
`on_telemetry` (maybe emergency preempt) -> persist track + state + audit -> commit -> broadcast snapshot.

**Command** `POST /api/junctions/{id}/commands`: authenticate (OPERATOR+) -> validate -> lock -> domain `on_command`
(accept / no-op / reject with a code) -> persist (command row, state, controller outbox) -> commit -> dispatch to
controller adapter -> broadcast. Returns `202` (accepted) or a `409` with a stable error code.

**Ack** `POST /api/controller/ack`: authenticate (controller key or OPERATOR+) -> lock -> domain `on_ack` (confirms
actual state, resumes timers, or degrades) -> persist -> commit -> broadcast.

**Tick** (ticker thread): find junctions with `next_wakeup_at <= now` using `FOR UPDATE SKIP LOCKED` -> domain
`on_tick` -> persist -> commit -> dispatch/broadcast. Same code path as an API mutation, so there is only one set of rules.

## Process model
- One or more ASGI workers, each serving HTTP and WebSockets. Exactly one of them also runs the ticker thread: it is elected by a
  PostgreSQL advisory lock and replaced within about a second if it dies (ADR-019). Sync views run in Django's bounded thread pool.
- The database is the only shared state. Workers tell each other about committed changes with `pg_notify` (ADR-019), so a socket held
  by one worker sees writes made through another. Token buckets and WebSocket caps are per worker (see `08-performance.md`).

## Extension points (SOLID: open for extension, closed for modification)
- `ControllerPort` (Protocol): `SimulatedController` now; MQTT / real PLC adapter later, no engine change.
- `SchedulingStrategy` (Protocol): `WeightedScoreStrategy` now; alternative scoring later.
- Junction topology is data (`phase_groups`), so Junctions B-D need configuration, not code changes.
- Transport is separate from the domain: MQTT ingestion can call the same `telemetry_event_ingest` service.

## Non-functional targets
Correctness first. Targets (server-side, warm, free tier): telemetry ingest p95 < 60 ms; snapshot GET p95 < 40 ms;
WS fan-out < 150 ms after commit; zero invariant violations under the concurrency test.
