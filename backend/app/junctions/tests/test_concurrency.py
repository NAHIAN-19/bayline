"""Race conditions against REAL committed rows on PostgreSQL (ADR-003). Threads are released together by a barrier so
they genuinely collide on the junction lock. Every test asserts the safety outcome, not just 'no exception'."""

import threading
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import connections
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions import services
from app.junctions.domain.types import CommandType
from app.junctions.models import ControllerCommand, JunctionState
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import pending_command, settle_green
from app.shared.exceptions import Conflict
from app.shared.permissions import Principal
from app.telemetry import services as telemetry
from app.telemetry.models import VehicleTrack

pytestmark = pytest.mark.django_db(transaction=True)

THREADS = 6
THREE_GROUPS = [
    {"name": "A", "directions": ["NORTH"]},
    {"name": "B", "directions": ["EAST", "WEST"]},
    {"name": "C", "directions": ["RAMP"]},
]


def race(jobs):
    """Run callables at the same instant; return their results or the exception they raised (never swallow silently)."""
    barrier = threading.Barrier(len(jobs))

    def run(job):
        try:
            connections["default"].cursor().execute(
                "SELECT 1"
            )  # open the connection BEFORE the barrier, or setup time staggers the threads
            barrier.wait(timeout=10)
            return job()
        except Exception as exc:  # noqa: BLE001 - collected and inspected by the test
            return exc
        finally:
            connections.close_all()

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


@pytest.fixture
def operators(make_user):
    return [
        Principal("user", make_user("OPERATOR", email=f"op{i}@example.com").pk, role="OPERATOR") for i in range(THREADS)
    ]


def submit(actor, junction, direction):
    return lambda: services.junction_command_submit(
        actor=actor,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction=direction,
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )


def test_conflicting_manual_requests_have_exactly_one_winner(operators):
    junction = make_junction("A", groups=THREE_GROUPS, controller_mode="MANUAL")
    settle_green(junction)  # group A is green
    targets = ["EAST", "RAMP"] * (THREADS // 2)  # B and C fight for the same junction
    results = race([submit(op, junction, d) for op, d in zip(operators, targets)])

    accepted = [r for r in results if isinstance(r, tuple) and r[1] == 202]
    noops = [r for r in results if isinstance(r, tuple) and r[1] == 200]
    refused = [r for r in results if isinstance(r, Conflict)]
    assert len(accepted) == 1, results
    assert len(accepted) + len(noops) + len(refused) == THREADS, f"an unexpected error escaped: {results}"
    assert all(r.code == "TRANSITION_IN_PROGRESS" for r in refused)

    state = JunctionState.objects.get(pk=junction.pk)
    assert state.manual_group in {"B", "C"}
    assert ControllerCommand.objects.filter(junction=junction, status="PENDING").count() == 1, (
        "one pending command, always"
    )
    assert AuditLog.objects.filter(junction=junction, event_type="COMMAND_ACCEPTED").count() == 1
    assert set(state.desired_signals.values()) <= {"RED", "YELLOW"}, "nobody got a green while the clearance runs"


def test_one_operator_key_replayed_concurrently_executes_once(operators):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    actor = operators[0]
    job = lambda: services.junction_command_submit(  # noqa: E731
        actor=actor,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key="same-key",
        correlation_id=None,
    )
    results = race([job] * THREADS)
    assert all(isinstance(r, tuple) for r in results), results
    assert Counter(r[0]["replayed"] for r in results) == {False: 1, True: THREADS - 1}
    assert len({r[0]["command_id"] for r in results}) == 1
    assert AuditLog.objects.filter(junction=junction, event_type="COMMAND_ACCEPTED").count() == 1


def event(junction, vehicle, seq=1, kind="VEHICLE_ARRIVED", event_id=None):
    return {
        "event_id": event_id or str(uuid.uuid4()),
        "junction_id": junction.pk,
        "direction": "N",
        "vehicle_id": vehicle,
        "vehicle_type": "TRUCK",
        "event_type": kind,
        "sequence_no": seq,
        "timestamp": timezone.now(),
    }


def ingest(actor, payload):
    return lambda: telemetry.telemetry_event_ingest(actor=actor, payload=payload, correlation_id=None)


def test_the_same_event_id_sent_by_many_threads_is_applied_once(operators):
    junction = make_junction("A", controller_mode="MANUAL")
    payload = event(junction, "TRUCK-1")
    results = race([ingest(op, payload) for op in operators])
    assert all(not isinstance(r, Exception) for r in results), results
    assert Counter(r.duplicate for r in results) == {False: 1, True: THREADS - 1}
    assert {r.outcome for r in results} == {"APPLIED"}
    assert VehicleTrack.objects.filter(junction=junction, present=True).count() == 1
    assert AuditLog.objects.filter(dedupe_key=payload["event_id"]).count() == 1


def test_a_flood_of_distinct_vehicles_loses_no_update(operators):
    junction = make_junction("A", controller_mode="MANUAL")
    per_thread = 5
    jobs = []
    for t, op in enumerate(operators):

        def work(op=op, t=t):
            return [
                telemetry.telemetry_event_ingest(actor=op, payload=event(junction, f"V-{t}-{i}"), correlation_id=None)
                for i in range(per_thread)
            ]

        jobs.append(work)
    results = race(jobs)
    assert all(isinstance(r, list) for r in results), results
    assert VehicleTrack.objects.filter(junction=junction, present=True).count() == THREADS * per_thread
    versions = sorted(r.version for batch in results for r in batch)
    assert versions == sorted(set(versions)), "every applied event produced its own state version (no lost update)"
    assert services.junction_snapshot(junction_id=junction.pk)["queues"]["N"]["count"] == THREADS * per_thread


def test_arrival_and_clearance_racing_never_leave_a_negative_or_phantom_queue(operators):
    junction = make_junction("A", controller_mode="MANUAL")
    jobs = []
    for i, op in enumerate(operators):
        # Same vehicle, sequences 1..6 delivered by different threads in arbitrary order.
        kind = "VEHICLE_ARRIVED" if i % 2 == 0 else "VEHICLE_CLEARED"
        jobs.append(ingest(op, event(junction, "TRUCK-X", seq=i + 1, kind=kind)))
    results = race(jobs)
    assert all(not isinstance(r, Exception) for r in results), results
    track = VehicleTrack.objects.get(junction=junction, vehicle_id="TRUCK-X")
    assert track.last_seq == THREADS, "the highest sequence always wins, whatever order the threads ran in"
    assert track.present is False, "the final event (seq 6) was a clearance"
    assert services.junction_snapshot(junction_id=junction.pk)["queues"]["N"]["count"] == 0


def test_concurrent_acks_for_one_command_confirm_it_once():
    junction = make_junction("A", controller_mode="MANUAL")
    from app.junctions.tests.helpers import age

    age(junction, 60)
    services.tick_due_junctions(now=timezone.now())
    command = pending_command(junction)
    ack = lambda: services.controller_ack_apply(  # noqa: E731
        actor=None, junction_id=junction.pk, command_id=command.pk, result="ACK", reported_signals=None
    )
    results = race([ack] * THREADS)
    assert all(isinstance(r, dict) for r in results), results
    assert Counter(r["outcome"] for r in results) == {"CONFIRMED": 1, "NOOP": THREADS - 1}
    assert ControllerCommand.objects.get(pk=command.pk).status == "ACKED"
    state = JunctionState.objects.get(pk=junction.pk)
    assert state.phase == "GREEN" and state.pending_command_id is None


def test_the_ticker_racing_an_operator_never_double_issues(operators):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    from app.junctions.tests.helpers import age

    age(junction, 600)  # the green is overdue: the ticker wants to rotate while an operator asks for something else
    jobs = [lambda: services.tick_due_junctions(now=timezone.now() + timedelta(seconds=1)) for _ in range(3)]
    jobs += [submit(operators[0], junction, "E"), submit(operators[1], junction, "N")]
    results = race(jobs)
    unexpected = [r for r in results if isinstance(r, Exception) and not isinstance(r, Conflict)]
    assert not unexpected, unexpected
    assert ControllerCommand.objects.filter(junction=junction, status="PENDING").count() <= 1
    state = JunctionState.objects.get(pk=junction.pk)
    assert set(state.desired_signals.values()) <= {"RED", "YELLOW", "GREEN"}
    greens = {d for d, s in state.desired_signals.items() if s == "GREEN"}
    assert not ({"N", "S"} & greens and {"E", "W"} & greens), "conflicting greens"
