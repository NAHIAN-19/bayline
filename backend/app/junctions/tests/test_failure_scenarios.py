"""Sensor and controller failure stories, end to end through the real services. After EVERY step the same safety property is
checked: no conflicting greens, ever, whatever has failed. Time is advanced by passing `now` (the engine never reads a clock)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions import services
from app.junctions.domain.types import CommandType
from app.junctions.models import ControllerCommand, JunctionState
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import ack_pending, age, pending_command, settle_green
from app.shared.permissions import Principal
from app.telemetry import services as telemetry

pytestmark = pytest.mark.django_db

GROUPS = {"NS": {"N", "S"}, "EW": {"E", "W"}}


def assert_safe(junction):
    state = JunctionState.objects.get(pk=junction.pk)
    greens = {d for d, s in state.desired_signals.items() if s == "GREEN"}
    assert not (greens & GROUPS["NS"] and greens & GROUPS["EW"]), f"conflicting greens {state.desired_signals}"
    if state.mode == "FAIL_SAFE":
        assert set(state.desired_signals.values()) == {"RED"}
    return state


def operator(make_user):
    return Principal("user", make_user("OPERATOR").pk, role="OPERATOR")


def arrive(actor, junction, direction, vehicle, vtype="TRUCK", seq=1, now=None):
    return telemetry.telemetry_event_ingest(
        actor=actor,
        now=now,
        correlation_id=None,
        payload={
            "event_id": f"{vehicle}-{seq}-{direction}",
            "junction_id": junction.pk,
            "direction": direction,
            "vehicle_id": vehicle,
            "vehicle_type": vtype,
            "event_type": "VEHICLE_ARRIVED",
            "sequence_no": seq,
            "timestamp": timezone.now(),
        },
    )


def test_all_sensors_dead_the_junction_still_rotates_on_a_fixed_timer():
    """No telemetry at all (power loss to the loop detectors, a broken gateway): traffic must not be stuck on one group."""
    junction = make_junction("A", controller_mode="MANUAL", recall_seconds=60)
    settle_green(junction, aged=0)
    start = timezone.now()
    seen_groups = set()
    for step in range(1, 60):
        now = start + timedelta(seconds=step * 5)
        services.tick_due_junctions(now=now)
        if pending_command(junction):
            ack_pending(junction, now=now)
        state = assert_safe(junction)
        if state.phase == "GREEN":
            seen_groups.add(state.active_group)
    assert seen_groups == {"NS", "EW"}, "both corridors got a green even though no sensor reported anything"


def test_a_stuck_sensor_cannot_starve_the_other_corridor_forever():
    """One loop detector is stuck 'occupied' on NS. EW has no sensor signal at all. recall + max_green still hand over."""
    junction = make_junction("A", controller_mode="MANUAL", recall_seconds=60, max_green_seconds=30)
    settle_green(junction, aged=0)
    start = timezone.now()
    actor = Principal(
        "user", 0, role="OPERATOR"
    )  # replaced below; telemetry needs a real principal for the audit actor
    from app.accounts.models import User

    actor = Principal(
        "user", User.objects.create_user(email="o@example.com", password="x" * 12, role="OPERATOR").pk, role="OPERATOR"
    )
    arrive(actor, junction, "N", "STUCK-1", now=start)
    groups = set()
    for step in range(1, 80):
        now = start + timedelta(seconds=step * 5)
        services.tick_due_junctions(now=now)
        if pending_command(junction):
            ack_pending(junction, now=now)
        state = assert_safe(junction)
        if state.phase == "GREEN":
            groups.add(state.active_group)
    assert "EW" in groups, "the corridor without a working sensor was never served"


def test_a_controller_that_never_answers_ends_in_fail_safe_all_red(make_user):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    op = operator(make_user)
    services.junction_command_submit(
        actor=op,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )
    assert pending_command(junction).desired_phase == "YELLOW"
    modes = []
    start = timezone.now()
    for step in range(1, 40):  # the controller stays silent the whole time
        services.tick_due_junctions(now=start + timedelta(seconds=step * 15))
        modes.append(assert_safe(junction).mode)
    assert modes[-1] == "FAIL_SAFE", modes
    assert "DEGRADED" in modes and modes.index("DEGRADED") < modes.index("FAIL_SAFE"), (
        "it degrades first, then gives up safely"
    )
    events = set(AuditLog.objects.filter(junction=junction).values_list("event_type", flat=True))
    assert {"CONTROLLER_TIMEOUT", "FAIL_SAFE_ENTERED"} <= events, "every step of the failure is on the audit trail"
    state = JunctionState.objects.get(pk=junction.pk)
    assert state.next_wakeup_at is None, "FAIL_SAFE is quiescent: it does not hammer a dead controller"
    assert state.timed_out_command is not None, (
        "the unanswered safe command is remembered so a late ack can still be matched"
    )
    assert set(state.desired_signals.values()) == {"RED"}
    alerts = services.junction_snapshot(junction_id=junction.pk, now=start + timedelta(seconds=700))["state"]["alerts"]
    assert "FAIL_SAFE" in {a["code"] for a in alerts}


def test_a_controller_that_wakes_up_late_can_be_returned_to_service(make_user):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    op = operator(make_user)
    services.junction_command_submit(
        actor=op,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )
    start = timezone.now()
    for step in range(1, 12):
        services.tick_due_junctions(now=start + timedelta(seconds=step * 15))
    assert assert_safe(junction).mode == "FAIL_SAFE"
    last = ControllerCommand.objects.filter(junction=junction).order_by("-pk").first()
    wake = start + timedelta(seconds=300)
    result = services.controller_ack_apply(
        actor=None, junction_id=junction.pk, command_id=last.pk, result="ACK", reported_signals=None, now=wake
    )
    assert result["late"] is True and assert_safe(junction).mode == "FAIL_SAFE", (
        "a late ack alone does not restart traffic"
    )
    data, status = services.junction_command_submit(
        actor=op,
        junction_id=junction.pk,
        command_type=CommandType.RETURN_TO_AUTOMATIC,
        direction=None,
        ttl_seconds=None,
        idempotency_key=None,
        correlation_id=None,
        now=wake + timedelta(seconds=1),
    )
    assert status == 202 and data["state"]["mode"] == "AUTOMATIC", (
        "a human, seeing the controller report ALL_RED, resumes service"
    )
    assert_safe(junction)


def test_fail_safe_needs_a_human_and_a_controller_that_reports_all_red(make_user):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    op = operator(make_user)
    # The controller says it is offline: straight to FAIL_SAFE.
    services.junction_command_submit(
        actor=op,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )
    ack_pending(junction, result="OFFLINE")
    assert assert_safe(junction).mode == "FAIL_SAFE"

    from app.shared.exceptions import Conflict

    with pytest.raises(
        Conflict
    ) as refused:  # the controller is still offline: a human cannot just wave it back to green
        services.junction_command_submit(
            actor=op,
            junction_id=junction.pk,
            command_type=CommandType.RETURN_TO_AUTOMATIC,
            direction=None,
            ttl_seconds=None,
            idempotency_key=None,
            correlation_id=None,
        )
    assert refused.value.code == "COMMAND_NOT_ALLOWED"
    assert assert_safe(junction).mode == "FAIL_SAFE"

    ack_pending(junction)  # the controller comes back and confirms ALL_RED
    data, status = services.junction_command_submit(
        actor=op,
        junction_id=junction.pk,
        command_type=CommandType.RETURN_TO_AUTOMATIC,
        direction=None,
        ttl_seconds=None,
        idempotency_key=None,
        correlation_id=None,
    )
    assert status == 202 and data["state"]["mode"] == "AUTOMATIC"
    assert_safe(junction)


def test_a_stuck_emergency_sensor_cannot_hold_the_junction_forever(make_user):
    """An ambulance detector that never clears. The emergency has a timeout, after which normal scheduling resumes."""
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    op = operator(make_user)
    start = timezone.now()
    arrive(op, junction, "E", "AMBULANCE-1", vtype="EMERGENCY", now=start)
    assert assert_safe(junction).mode == "EMERGENCY"
    ack_pending(junction, now=start)  # the controller is healthy; only the ambulance sensor is stuck
    modes = []
    for step in range(1, 120):
        now = start + timedelta(seconds=step * 5)
        services.tick_due_junctions(now=now)
        if pending_command(junction):
            ack_pending(junction, now=now)
        modes.append(assert_safe(junction).mode)
    assert modes[0] == "EMERGENCY" and modes[-1] != "EMERGENCY", "the emergency expired on its own"


def test_a_late_ack_after_a_timeout_is_recorded_and_cannot_cause_a_conflict(make_user):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    op = operator(make_user)
    services.junction_command_submit(
        actor=op,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )
    stale = pending_command(junction)
    now = timezone.now() + timedelta(seconds=30)
    services.tick_due_junctions(now=now)  # the controller was too slow: engine falls back to the safe ALL_RED
    result = services.controller_ack_apply(
        actor=None,
        junction_id=junction.pk,
        command_id=stale.pk,
        result="ACK",
        reported_signals=None,
        now=now + timedelta(seconds=1),
    )
    assert result["late"] is True
    assert_safe(junction)
    assert ControllerCommand.objects.get(pk=stale.pk).status in {"TIMED_OUT", "SUPERSEDED"}


def test_a_sensor_in_an_unknown_direction_cannot_poison_the_queue(make_user):
    from app.shared.exceptions import ValidationFailed

    junction = make_junction("A", controller_mode="MANUAL")
    op = operator(make_user)
    with pytest.raises(ValidationFailed):
        arrive(op, junction, "UP", "V1")
    age(junction, 0)
    assert_safe(junction)


def test_an_alert_says_since_when_the_mode_was_entered_not_when_anything_last_changed(make_user):
    """'FAIL_SAFE since 14:02' must not quietly reset every time a sensor event arrives."""
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    op = operator(make_user)
    services.junction_command_submit(
        actor=op,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )
    ack_pending(junction, result="OFFLINE")
    entered = JunctionState.objects.get(pk=junction.pk).mode_since
    first = {a["code"]: a["since"] for a in services.junction_snapshot(junction_id=junction.pk)["state"]["alerts"]}
    assert first["FAIL_SAFE"] == entered

    later = timezone.now() + timedelta(seconds=5)
    arrive(op, junction, "N", "V1", now=later)  # a perfectly normal sensor event bumps updated_at
    assert JunctionState.objects.get(pk=junction.pk).updated_at > entered
    again = {
        a["code"]: a["since"] for a in services.junction_snapshot(junction_id=junction.pk, now=later)["state"]["alerts"]
    }
    assert again["FAIL_SAFE"] == entered and again["CONTROLLER_OFFLINE"] == entered
