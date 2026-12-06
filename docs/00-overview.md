# 00. Overview: what Bayline is and how it works

## In one paragraph
A factory has narrow internal corridors where forklifts, AGVs, delivery trucks and emergency vehicles cross paths at
junctions. Bayline is the "brain" behind the traffic signals at those junctions. Sensors report vehicles arriving and
leaving. Bayline keeps a queue per direction, decides who should get GREEN next, makes sure the lights always go
through a safe sequence, lets operators ask for manual overrides, lets emergency vehicles jump the queue, and keeps a
tamper-proof log of everything. A dashboard shows it all live. The system must stay safe when events are duplicated,
late, out of order, simultaneous, or when the signal controller stops answering, or when the server crashes mid-change.

## How it works, step by step
1. **Telemetry in.** A device (or the simulation panel) sends `VEHICLE_ARRIVED` / `VEHICLE_CLEARED` events. Bayline
   rejects malformed ones, ignores duplicates (same `event_id`), and tolerates late/out-of-order ones (per-vehicle
   `sequence_no`). Queue counts can never go below zero.
2. **Queues.** Each direction has a queue of waiting vehicles, tracked per vehicle so wait time and priority are known.
3. **Decision.** The engine scores each *phase group* (e.g. North+South together, East+West together) from queue size,
   vehicle priority, wait time and starvation protection, and decides whether to switch.
4. **Safe switching.** A switch is always GREEN -> YELLOW (5 s) -> ALL_RED (2 s) -> GREEN. Direct GREEN -> GREEN is impossible.
5. **Desired vs actual.** Bayline never assumes a light changed. It records a *desired* state, sends a command to the
   controller, and waits for an ACK. The controller's reported state is the *actual* state. No ACK in time, a NACK,
   OFFLINE, or desired != actual: the junction goes DEGRADED (self-heal attempt) or FAIL_SAFE (all red, human needed).
6. **Operators.** They never set lights. They submit *intents*: `MANUAL_GREEN_REQUEST` or `RETURN_TO_AUTOMATIC`.
   Manual overrides expire automatically.
7. **Emergency.** An EMERGENCY vehicle arriving triggers an immediate safe transition to its direction.
   Emergency beats manual.
8. **Audit.** Every decision, command, ack, mode change and event is written to an immutable log.
9. **Console.** A web dashboard shows the junction live (desired vs actual signals, queues, mode, controller status,
   alerts), a simulation panel (arrivals, emergencies, manual, ACK/NACK/OFFLINE, 1-click concurrent stress test), the
   filterable audit log, and junction management.

Example: a truck arrives from the North while East/West is GREEN. Queue N=1. The scorer finds NS now outweighs EW
after the minimum green time. The engine sets desired = EW YELLOW and emits a "send to controller" effect. The
controller ACKs, so actual = EW YELLOW, and the 5 s timer starts from that ACK. Then ALL_RED, then NS GREEN. Each
step is a row in the audit log and a live update to the console.

## Glossary
| Term | Meaning |
|---|---|
| Junction | One intersection with a configurable set of directions, grouped into phase groups |
| Direction | An approach to the junction (default N, S, E, W; configurable, never hardcoded) |
| Phase group | Directions that may be GREEN together (e.g. NS). Two different groups conflict |
| Mode | AUTOMATIC, MANUAL, EMERGENCY, DEGRADED, FAIL_SAFE |
| Phase | GREEN, YELLOW, ALL_RED (the clearance cycle position) |
| Desired / actual signals | What the engine wants / what the controller confirmed |
| Intent | A client request (command or event). Never a raw signal write |
| Tick | The ticker advancing any junction whose persisted deadline has passed |
| Effect | A side-effect request returned by the pure engine (send command, notify, audit) |

## Scope
In scope (v1): everything in the assessment PDF; auth with roles; WebSocket live updates; multi-junction support
(create junction B at runtime); Postgres persistence; tests; deployment.
Out of scope (v1, YAGNI): MQTT (optional bonus), multi-junction coordination ("green wave"), real PLC drivers,
multi-tenant isolation, caching layer, background workers, field-level encryption (nothing sensitive to encrypt, see ADR).
Planned next (design for it, do not build it): Junctions B-D with different topologies.

## Why this is hard (what the evaluators are really testing)
Race conditions, idempotency, ordering, safety invariants, fault tolerance, crash recovery, and honest documentation of
trade-offs. Partial work is accepted. A solid core and honest README beat feature count.
