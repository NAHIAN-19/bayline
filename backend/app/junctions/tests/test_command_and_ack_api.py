import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions.models import ControllerCommand, JunctionState, OperatorCommand
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import pending_command, settle_green

pytestmark = pytest.mark.django_db


@pytest.fixture
def green_ns():
    """A junction whose NS group is GREEN and confirmed by the controller."""
    junction = make_junction("A", controller_mode="MANUAL")
    state = settle_green(junction)
    assert (state.phase, state.active_group) == ("GREEN", "NS"), "scheduler should open the first group"
    return junction


def cmd(client, junction, body, headers, **extra):
    return client.post(f"/api/junctions/{junction.pk}/commands", body, format="json", **headers, **extra)


def ack(client, junction, command_id, headers, **body):
    payload = {"junction_id": str(junction.pk), "command_id": command_id, "result": "ACK", **body}
    return client.post("/api/controller/ack", payload, format="json", **headers)


# ---------------------------------------------------------------- commands: authn / authz / validation
def test_viewer_cannot_command(client, bearer, green_ns):
    r = cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("VIEWER"))
    assert r.status_code == 403
    assert not ControllerCommand.objects.filter(junction=green_ns, status="PENDING").exists()


def test_command_requires_authentication(client, green_ns):
    assert cmd(client, green_ns, {"type": "RETURN_TO_AUTOMATIC"}, {}).status_code == 401


def test_a_device_key_cannot_submit_operator_commands(client, device_headers, green_ns):
    r = cmd(client, green_ns, {"type": "RETURN_TO_AUTOMATIC"}, device_headers("CONTROLLER"))
    assert r.status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"type": "FORCE_GREEN", "direction": "E"},
        {"type": "MANUAL_GREEN_REQUEST"},  # direction missing
        {"type": "MANUAL_GREEN_REQUEST", "direction": "UP"},  # not in this junction
        {"type": "MANUAL_GREEN_REQUEST", "direction": "E\n"},
        {"type": "MANUAL_GREEN_REQUEST", "direction": "E", "ttl_seconds": 5},
        {"type": "MANUAL_GREEN_REQUEST", "direction": "E", "ttl_seconds": 601},
        {
            "type": "MANUAL_GREEN_REQUEST",
            "direction": "E",
            "signals": {"E": "GREEN"},
        },  # clients never send signal states
        {"type": "RETURN_TO_AUTOMATIC", "direction": "E"},
    ],
)
def test_invalid_commands_change_nothing(client, bearer, green_ns, body):
    before = JunctionState.objects.get(pk=green_ns.pk).version
    r = cmd(client, green_ns, body, bearer("OPERATOR"))
    assert r.status_code == 400, r.content
    assert JunctionState.objects.get(pk=green_ns.pk).version == before


def test_unknown_junction_is_404(client, bearer):
    r = client.post(
        f"/api/junctions/{uuid.uuid4()}/commands", {"type": "RETURN_TO_AUTOMATIC"}, format="json", **bearer("OPERATOR")
    )
    assert r.status_code == 404


# ---------------------------------------------------------------- commands: engine arbitration
def test_manual_request_starts_a_safe_clearance_not_a_jump(client, bearer, green_ns):
    r = cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    assert r.status_code == 202, r.content
    assert r.json()["data"]["state"]["mode"] == "MANUAL"
    snap = client.get(f"/api/junctions/{green_ns.pk}", **bearer("VIEWER")).json()["data"]["state"]
    # NS must go YELLOW first; EW is not green yet, and the controller has not confirmed anything.
    assert snap["desired_signals"] == {"N": "YELLOW", "S": "YELLOW", "E": "RED", "W": "RED"}
    assert snap["actual_signals"] == {"N": "GREEN", "S": "GREEN", "E": "RED", "W": "RED"}
    assert snap["pending_command"] is not None


def test_manual_request_before_min_green_waits_instead_of_cutting_the_green_short(client, bearer):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction, aged=0)  # GREEN confirmed just now: min_green (5 s) has not elapsed
    r = cmd(client, junction, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    assert r.status_code == 202
    snap = client.get(f"/api/junctions/{junction.pk}", **bearer("VIEWER")).json()["data"]["state"]
    assert snap["mode"] == "MANUAL"
    assert snap["desired_signals"] == {"N": "GREEN", "S": "GREEN", "E": "RED", "W": "RED"}
    assert snap["pending_command"] is None
    assert snap["next_wakeup_at"] is not None, "a deadline is persisted so the switch happens once min_green has passed"


def test_conflicting_request_during_clearance_is_409(client, bearer, green_ns):
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    r = cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "N"}, bearer("OPERATOR"))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "TRANSITION_IN_PROGRESS"
    rejected = AuditLog.objects.filter(junction=green_ns, event_type="COMMAND_REJECTED")
    assert rejected.count() == 1, "a rejection is audited"


def test_repeating_the_same_request_is_a_noop(client, bearer, green_ns):
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    r = cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "W"}, bearer("OPERATOR"))  # same group
    assert r.status_code == 200
    assert r.json()["data"]["outcome"] == "NOOP"


def test_return_to_automatic_hands_control_back(client, bearer, green_ns):
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    r = cmd(client, green_ns, {"type": "RETURN_TO_AUTOMATIC"}, bearer("OPERATOR"))
    assert r.status_code == 202
    assert r.json()["data"]["state"]["mode"] == "AUTOMATIC"


# ---------------------------------------------------------------- idempotency
def test_idempotency_key_replays_without_a_second_effect(client, bearer, green_ns):
    h = bearer("OPERATOR")
    body = {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}
    first = cmd(client, green_ns, body, h, HTTP_IDEMPOTENCY_KEY="abc-123")
    again = cmd(client, green_ns, body, h, HTTP_IDEMPOTENCY_KEY="abc-123")
    assert (first.status_code, again.status_code) == (202, 202)
    assert first.json()["data"]["command_id"] == again.json()["data"]["command_id"]
    assert first.json()["data"]["replayed"] is False and again.json()["data"]["replayed"] is True
    assert AuditLog.objects.filter(junction=green_ns, event_type="COMMAND_ACCEPTED").count() == 1
    assert OperatorCommand.objects.filter(junction=green_ns).count() == 1


def test_same_key_for_a_different_request_is_rejected(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h, HTTP_IDEMPOTENCY_KEY="k1")
    r = cmd(client, green_ns, {"type": "RETURN_TO_AUTOMATIC"}, h, HTTP_IDEMPOTENCY_KEY="k1")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_replayed_rejection_is_still_a_rejection(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    r1 = cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "N"}, h, HTTP_IDEMPOTENCY_KEY="k2")
    r2 = cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "N"}, h, HTTP_IDEMPOTENCY_KEY="k2")
    assert r1.status_code == r2.status_code == 409
    assert r2.json()["error"]["code"] == "TRANSITION_IN_PROGRESS"


def test_keys_are_scoped_per_user(client, bearer, green_ns):
    body = {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}
    a = cmd(client, green_ns, body, bearer("OPERATOR"), HTTP_IDEMPOTENCY_KEY="shared")
    b = cmd(client, green_ns, body, bearer("ADMIN"), HTTP_IDEMPOTENCY_KEY="shared")
    assert a.json()["data"]["replayed"] is False
    assert b.json()["data"]["replayed"] is False, "another user's key must not replay someone else's result"


@pytest.mark.parametrize("key", ["", "has space", "a" * 65, "emoji-☃", "line\nbreak"])
def test_malformed_idempotency_key_is_400(client, bearer, green_ns, key):
    r = cmd(client, green_ns, {"type": "RETURN_TO_AUTOMATIC"}, bearer("OPERATOR"), HTTP_IDEMPOTENCY_KEY=key)
    assert r.status_code == 400


# ---------------------------------------------------------------- controller ack: the actual state
def test_ack_confirms_and_starts_the_timers(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    pending = pending_command(green_ns)
    r = ack(client, green_ns, pending.pk, h)
    assert r.status_code == 200, r.content
    assert r.json()["data"]["outcome"] == "CONFIRMED"
    snap = client.get(f"/api/junctions/{green_ns.pk}", **h).json()["data"]["state"]
    assert snap["actual_signals"] == snap["desired_signals"] == {"N": "YELLOW", "S": "YELLOW", "E": "RED", "W": "RED"}
    assert snap["pending_command"] is None


def test_duplicate_ack_is_a_harmless_noop(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    pending = pending_command(green_ns)
    ack(client, green_ns, pending.pk, h)
    version = JunctionState.objects.get(pk=green_ns.pk).version
    r = ack(client, green_ns, pending.pk, h)
    assert r.status_code == 200 and r.json()["data"]["outcome"] == "NOOP"
    assert JunctionState.objects.get(pk=green_ns.pk).version == version


def test_ack_for_another_junctions_command_is_404(client, bearer, green_ns):
    other = make_junction("B", controller_mode="MANUAL")
    settle_green(other)
    foreign = ControllerCommand.objects.filter(junction=other).order_by("-pk").first()
    r = ack(client, green_ns, foreign.pk, bearer("OPERATOR"))
    assert r.status_code == 404, "IDOR: a command id must belong to the junction in the same request"


def test_ack_for_a_nonexistent_command_is_404(client, bearer, green_ns):
    assert ack(client, green_ns, 10**9, bearer("OPERATOR")).status_code == 404


def test_nack_degrades_and_forces_all_red(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    r = ack(client, green_ns, pending_command(green_ns).pk, h, result="NACK")
    assert r.json()["data"]["mode"] == "DEGRADED"
    state = client.get(f"/api/junctions/{green_ns.pk}", **h).json()["data"]["state"]
    assert set(state["desired_signals"].values()) == {"RED"}
    assert "DEGRADED" in [a["code"] for a in state["alerts"]]


def test_offline_goes_fail_safe_all_red(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    r = ack(client, green_ns, pending_command(green_ns).pk, h, result="OFFLINE")
    assert r.json()["data"]["mode"] == "FAIL_SAFE"
    state = client.get(f"/api/junctions/{green_ns.pk}", **h).json()["data"]["state"]
    assert set(state["desired_signals"].values()) == {"RED"}
    assert state["controller_status"] == "OFFLINE"
    assert "FAIL_SAFE" in [a["code"] for a in state["alerts"]]


def test_divergent_report_is_flagged_not_trusted(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    stuck = {"N": "GREEN", "S": "GREEN", "E": "RED", "W": "RED"}  # still showing the old green
    r = ack(client, green_ns, pending_command(green_ns).pk, h, reported_signals=stuck)
    assert r.json()["data"]["outcome"] == "DIVERGED"
    state = client.get(f"/api/junctions/{green_ns.pk}", **h).json()["data"]["state"]
    assert state["actual_signals"] == stuck and state["desired_signals"] != stuck
    assert state["mode"] == "DEGRADED"


def test_a_report_of_conflicting_greens_trips_fail_safe(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    both = {"N": "GREEN", "S": "GREEN", "E": "GREEN", "W": "GREEN"}
    r = ack(client, green_ns, pending_command(green_ns).pk, h, reported_signals=both)
    assert r.json()["data"]["mode"] == "FAIL_SAFE"


@pytest.mark.parametrize(
    "reported",
    [
        {"N": "GREEN"},
        {"N": "RED", "S": "RED", "E": "RED", "W": "RED", "X": "RED"},
        {"N": "PURPLE", "S": "RED", "E": "RED", "W": "RED"},
    ],
)
def test_reported_signals_must_match_the_topology(client, bearer, green_ns, reported):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    r = ack(client, green_ns, pending_command(green_ns).pk, h, reported_signals=reported)
    assert r.status_code == 400
    assert pending_command(green_ns) is not None, "a malformed ack must not resolve the command"


def test_late_ack_is_recorded_as_late(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    pending = pending_command(green_ns)
    from app.junctions import services

    services.tick_due_junctions(now=timezone.now() + timedelta(seconds=30))  # the deadline passes with no ack
    r = ack(client, green_ns, pending.pk, h)
    assert r.status_code == 200
    assert r.json()["data"]["late"] is True
    assert AuditLog.objects.filter(junction=green_ns, event_type="LATE_ACK").exists()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"junction_id": "x", "command_id": 1, "result": "ACK"},
        {"command_id": 0, "result": "ACK"},
        {"command_id": 1, "result": "MAYBE"},
    ],
)
def test_ack_input_is_strict(client, bearer, green_ns, body):
    assert client.post("/api/controller/ack", body, format="json", **bearer("OPERATOR")).status_code == 400


def test_ack_rejects_unknown_fields(client, bearer, green_ns):
    h = bearer("OPERATOR")
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, h)
    r = ack(client, green_ns, pending_command(green_ns).pk, h, desired_signals={"E": "GREEN"})
    assert r.status_code == 400


def test_a_controller_device_key_can_ack_but_a_telemetry_key_cannot(client, bearer, device_headers, green_ns):
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    pid = pending_command(green_ns).pk
    assert ack(client, green_ns, pid, device_headers("TELEMETRY")).status_code == 403
    assert ack(client, green_ns, pid, device_headers("CONTROLLER")).status_code == 200


def test_viewer_cannot_ack(client, bearer, green_ns):
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    assert ack(client, green_ns, pending_command(green_ns).pk, bearer("VIEWER")).status_code == 403


# ---------------------------------------------------------------- outbox
def test_commands_are_dispatched_only_after_commit(
    controller, django_capture_on_commit_callbacks, client, bearer, green_ns
):
    controller.sent.clear()
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    assert controller.sent == [], "nothing may reach the controller before the transaction commits"
    for cb in callbacks:
        cb()
    assert [c.desired_phase for c in controller.sent] == ["YELLOW"]
    assert controller.sent[0].command_id == pending_command(green_ns).pk


def test_a_rejected_command_never_reaches_the_controller(
    controller, client, bearer, green_ns, django_capture_on_commit_callbacks
):
    cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"))
    controller.sent.clear()
    with django_capture_on_commit_callbacks(execute=True):
        cmd(client, green_ns, {"type": "MANUAL_GREEN_REQUEST", "direction": "N"}, bearer("OPERATOR"))
    assert controller.sent == []


# ---------------------------------------------------------------- error mapping honesty
def _failing_apply(error):
    def boom(*args, **kwargs):
        raise error

    return boom


def _submit_with_failing_apply(client, bearer, junction, monkeypatch, error, **extra):
    from app.junctions import services

    monkeypatch.setattr(services, "apply_result", _failing_apply(error))
    return cmd(client, junction, {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, bearer("OPERATOR"), **extra)


def test_an_unrelated_integrity_error_is_a_500_not_a_client_error_and_not_a_retry_hint(
    client, bearer, green_ns, monkeypatch
):
    from django.db import IntegrityError

    error = IntegrityError('duplicate key value violates unique constraint "ccmd_one_pending_per_junction"')
    r = _submit_with_failing_apply(client, bearer, green_ns, monkeypatch, error)
    assert r.status_code == 500 and r.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "Retry-After" not in r.headers, "a deterministic bug must not tell the device to keep retrying"
    assert "ccmd_one_pending" not in r.content.decode(), "internals are never leaked"


def test_the_idempotency_constraint_still_maps_to_a_409(client, bearer, green_ns, monkeypatch):
    from django.db import IntegrityError

    error = IntegrityError('duplicate key value violates unique constraint "opcmd_unique_idempotency_key"')
    r = _submit_with_failing_apply(client, bearer, green_ns, monkeypatch, error, HTTP_IDEMPOTENCY_KEY="k9")
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_a_lost_database_connection_is_a_retryable_503(client, bearer, green_ns, monkeypatch):
    from django.db import OperationalError

    r = _submit_with_failing_apply(client, bearer, green_ns, monkeypatch, OperationalError("connection refused"))
    assert r.status_code == 503 and r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert r.headers["Retry-After"] == "2"
