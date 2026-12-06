"""Crash recovery (docs/04, README section 3). A "crash" is simulated by calling boot recovery on whatever the database holds:
everything the engine needs is persisted, so a killed process and a fresh one are indistinguishable from the rows' point of view."""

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

pytestmark = pytest.mark.django_db

GROUPS = {"NS": {"N", "S"}, "EW": {"E", "W"}}


def safe(junction):
    state = JunctionState.objects.get(pk=junction.pk)
    greens = {d for d, s in state.desired_signals.items() if s == "GREEN"}
    assert not (greens & GROUPS["NS"] and greens & GROUPS["EW"])
    return state


@pytest.fixture
def operator(make_user):
    return Principal("user", make_user("OPERATOR").pk, role="OPERATOR")


def request_east(operator, junction):
    return services.junction_command_submit(
        actor=operator,
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )


def sent_phases(controller):
    return [c.desired_phase for c in controller.sent]


def test_killed_mid_yellow_restarts_at_a_safe_all_red_and_resumes_service(
    controller, operator, django_capture_on_commit_callbacks
):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    request_east(operator, junction)
    ack_pending(junction)  # the controller confirmed YELLOW ... and then the process is killed
    assert safe(junction).phase == "YELLOW"
    controller.sent.clear()

    with django_capture_on_commit_callbacks(execute=True):
        assert services.junction_recover_all() == 1
    state = safe(junction)
    assert state.mode == "DEGRADED" and state.degraded_reason == "RECOVERY"
    assert state.phase == "ALL_RED" and set(state.desired_signals.values()) == {"RED"}
    assert state.controller_status == "UNKNOWN", "after our crash we do not know what the real controller shows"
    assert sent_phases(controller) == ["ALL_RED"], "the first thing a restarted engine says is: everyone stop"
    assert AuditLog.objects.filter(junction=junction, event_type="RECOVERY_RESUMED").count() == 1

    ack_pending(junction)  # the controller confirms the all-red; recovery completes and normal scheduling resumes
    groups_served, now = set(), timezone.now()
    for step in range(1, 80):
        now = timezone.now() + timedelta(seconds=step * 5)
        services.tick_due_junctions(now=now)
        if pending_command(junction):
            ack_pending(junction, now=now)
        state = safe(junction)
        if state.phase == "GREEN":
            groups_served.add(state.active_group)
    assert state.mode != "DEGRADED", "the junction healed itself"
    assert groups_served, "traffic flows again after recovery"


def test_killed_after_commit_but_before_the_controller_heard_about_it(
    controller, operator, django_capture_on_commit_callbacks
):
    """The outbox row is committed, but the process died before dispatch: the controller never received the YELLOW command."""
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    dispatched_before = len(controller.sent)
    with django_capture_on_commit_callbacks(execute=False):  # the after-commit dispatch never runs: that is the crash
        request_east(operator, junction)
    assert len(controller.sent) == dispatched_before, "the controller really never heard about the YELLOW"
    stale = pending_command(junction)
    assert stale.desired_phase == "YELLOW"
    controller.sent.clear()

    with django_capture_on_commit_callbacks(execute=True):
        services.junction_recover_all()
    assert sent_phases(controller) == ["ALL_RED"], "the stale YELLOW is never sent after a restart"
    stale.refresh_from_db()
    assert stale.status == "SUPERSEDED"


def test_killed_while_green_with_nothing_in_flight(controller, django_capture_on_commit_callbacks):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    controller.sent.clear()
    with django_capture_on_commit_callbacks(execute=True):
        services.junction_recover_all()
    state = safe(junction)
    assert state.mode == "DEGRADED" and state.phase == "ALL_RED", "a GREEN whose real state is unknown is not trusted"
    assert sent_phases(controller) == ["ALL_RED"]


def test_killed_in_fail_safe_stays_in_fail_safe(controller, operator, django_capture_on_commit_callbacks):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    request_east(operator, junction)
    ack_pending(junction, result="OFFLINE")
    assert safe(junction).mode == "FAIL_SAFE"
    controller.sent.clear()
    with django_capture_on_commit_callbacks(execute=True):
        services.junction_recover_all()
    state = safe(junction)
    assert state.mode == "FAIL_SAFE", "a restart must never launder a fail-safe into automatic operation"
    assert set(state.desired_signals.values()) == {"RED"}
    assert set(sent_phases(controller)) <= {"ALL_RED"}


def test_recovery_covers_every_junction_independently(controller, django_capture_on_commit_callbacks):
    a, b = make_junction("A", controller_mode="MANUAL"), make_junction("B", controller_mode="MANUAL")
    settle_green(a)
    age(b, 0)
    with django_capture_on_commit_callbacks(execute=True):
        assert services.junction_recover_all() == 2
    assert safe(a).mode == "DEGRADED" and safe(b).mode == "DEGRADED"


def test_a_late_ack_from_before_the_crash_cannot_turn_anything_green(
    controller, operator, django_capture_on_commit_callbacks
):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    request_east(operator, junction)
    old = pending_command(junction)  # a YELLOW command from before the crash; its ack is still in flight
    with django_capture_on_commit_callbacks(execute=True):
        services.junction_recover_all()
    result = services.controller_ack_apply(
        actor=None, junction_id=junction.pk, command_id=old.pk, result="ACK", reported_signals=None
    )
    state = safe(junction)
    assert result["outcome"] in {"NOOP", "LATE_IGNORED", "LATE_CONFIRMED"}
    assert set(state.desired_signals.values()) == {"RED"}, "an ack for a superseded command cannot change what we want"
    assert ControllerCommand.objects.get(pk=old.pk).status == "SUPERSEDED"
