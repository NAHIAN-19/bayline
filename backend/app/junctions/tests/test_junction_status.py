"""PUT /api/junctions/{id}/status: take a junction out of service (accident, roadworks) and bring it back (OPERATOR)."""

import uuid

import pytest
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions import services
from app.junctions.models import ControllerCommand, Junction, JunctionState
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import ack_pending, settle_green

pytestmark = pytest.mark.django_db


@pytest.fixture
def junction():
    j = make_junction("A", controller_mode="MANUAL")
    settle_green(j)
    return j


def url(j):
    return f"/api/junctions/{j.pk}/status"


def put(client, j, headers, status, reason="truck overturned at the north gate"):
    body = {"status": status} if reason is None else {"status": status, "reason": reason}
    return client.put(url(j), body, format="json", **headers)


def out_of_service(client, j, headers):
    r = put(client, j, headers, "OUT_OF_SERVICE")
    assert r.status_code == 200, r.content
    ack_pending(j)  # the controller confirms the all red
    return r


# ------------------------------------------------------------------------------------------- taking it out
def test_an_operator_takes_a_green_junction_out_of_service(client, bearer, junction):
    r = put(client, junction, bearer("OPERATOR"), "OUT_OF_SERVICE")
    assert r.status_code == 200, r.content
    data = r.json()["data"]
    assert data["status"] == "OUT_OF_SERVICE"
    assert data["status_reason"] == "truck overturned at the north gate"
    assert data["status_changed_at"] is not None
    assert data["state"]["mode"] == "FAIL_SAFE"
    assert set(data["state"]["desired_signals"].values()) == {"RED"}
    assert ControllerCommand.objects.filter(junction=junction, status="PENDING", desired_phase="ALL_RED").exists()


def test_it_is_audited_with_who_and_why(client, bearer, junction):
    put(client, junction, bearer("OPERATOR"), "OUT_OF_SERVICE")
    entry = AuditLog.objects.get(junction=junction, event_type="JUNCTION_OUT_OF_SERVICE")
    assert entry.actor_type == "OPERATOR" and entry.actor_id
    assert entry.payload["reason"] == "truck overturned at the north gate"
    assert AuditLog.objects.filter(junction=junction, event_type="FAIL_SAFE_ENTERED").exists()


def test_the_open_consoles_are_told(client, bearer, junction):
    before = JunctionState.objects.get(pk=junction.pk).version
    put(client, junction, bearer("OPERATOR"), "OUT_OF_SERVICE")
    assert JunctionState.objects.get(pk=junction.pk).version > before


def test_a_reason_is_required_to_take_it_out(client, bearer, junction):
    assert put(client, junction, bearer("OPERATOR"), "OUT_OF_SERVICE", reason=None).status_code == 400
    assert put(client, junction, bearer("OPERATOR"), "OUT_OF_SERVICE", reason="   ").status_code == 400
    assert Junction.objects.get(pk=junction.pk).status == "ACTIVE"


@pytest.mark.parametrize("body", [{}, {"status": "BROKEN", "reason": "x"}, {"status": "ACTIVE", "extra": 1}])
def test_bad_bodies_are_refused(client, bearer, junction, body):
    assert client.put(url(junction), body, format="json", **bearer("OPERATOR")).status_code == 400


def test_stopping_twice_changes_nothing_the_second_time(client, bearer, junction):
    h = bearer("OPERATOR")
    put(client, junction, h, "OUT_OF_SERVICE")
    version = JunctionState.objects.get(pk=junction.pk).version
    r = put(client, junction, h, "OUT_OF_SERVICE", reason="a second report")
    assert r.status_code == 200
    assert JunctionState.objects.get(pk=junction.pk).version == version
    assert AuditLog.objects.filter(junction=junction, event_type="JUNCTION_OUT_OF_SERVICE").count() == 1
    assert Junction.objects.get(pk=junction.pk).status_reason == "truck overturned at the north gate"


# ----------------------------------------------------------------------------------------- permissions
def test_a_viewer_cannot_change_the_status(client, bearer, junction):
    assert put(client, junction, bearer("VIEWER"), "OUT_OF_SERVICE").status_code == 403


def test_anonymous_is_refused(client, junction):
    assert client.put(url(junction), {"status": "OUT_OF_SERVICE", "reason": "x"}, format="json").status_code == 401


def test_an_unknown_junction_is_404(client, bearer):
    r = client.put(
        f"/api/junctions/{uuid.uuid4()}/status",
        {"status": "OUT_OF_SERVICE", "reason": "x"},
        format="json",
        **bearer("OPERATOR"),
    )
    assert r.status_code == 404


# ------------------------------------------------------------------------------------- while it is out
def test_signals_stay_all_red_whatever_happens(client, bearer, device_headers, junction):
    out_of_service(client, junction, bearer("OPERATOR"))
    body = {
        "event_id": str(uuid.uuid4()),
        "junction_id": str(junction.pk),
        "direction": "E",
        "vehicle_id": "AMB-1",
        "vehicle_type": "EMERGENCY",
        "event_type": "VEHICLE_ARRIVED",
        "sequence_no": 1,
        "timestamp": timezone.now().isoformat(),
    }
    r = client.post("/api/telemetry/events", body, format="json", **device_headers("TELEMETRY"))
    assert r.status_code == 201  # sensors keep reporting; the queue is still counted
    services.tick_due_junctions(now=timezone.now())
    state = JunctionState.objects.get(pk=junction.pk)
    assert state.mode == "FAIL_SAFE" and state.phase == "ALL_RED"


def test_nobody_can_send_it_back_to_automatic_while_out(client, bearer, junction):
    h = bearer("OPERATOR")
    out_of_service(client, junction, h)
    r = client.post(
        f"/api/junctions/{junction.pk}/commands", {"type": "RETURN_TO_AUTOMATIC"}, format="json", **bearer("ADMIN")
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "JUNCTION_OUT_OF_SERVICE"
    assert JunctionState.objects.get(pk=junction.pk).mode == "FAIL_SAFE"


def test_manual_green_is_refused_too(client, bearer, junction):
    out_of_service(client, junction, bearer("OPERATOR"))
    r = client.post(
        f"/api/junctions/{junction.pk}/commands",
        {"type": "MANUAL_GREEN_REQUEST", "direction": "E"},
        format="json",
        **bearer("OPERATOR"),
    )
    assert r.status_code == 409


def test_it_stays_out_of_service_across_a_restart(client, bearer, junction):
    out_of_service(client, junction, bearer("OPERATOR"))
    services.junction_recover_all(now=timezone.now())
    state = JunctionState.objects.get(pk=junction.pk)
    assert state.mode == "FAIL_SAFE"
    assert Junction.objects.get(pk=junction.pk).status == "OUT_OF_SERVICE"


# ----------------------------------------------------------------------------------------- coming back
def test_returning_to_service_resumes_automatic_when_the_controller_confirms_all_red(client, bearer, junction):
    h = bearer("OPERATOR")
    out_of_service(client, junction, h)
    r = put(client, junction, h, "ACTIVE", reason=None)
    assert r.status_code == 200, r.content
    data = r.json()["data"]
    assert data["status"] == "ACTIVE" and data["status_reason"] is None
    assert data["state"]["mode"] == "AUTOMATIC"
    assert AuditLog.objects.filter(junction=junction, event_type="JUNCTION_IN_SERVICE").exists()


def test_returning_while_the_controller_has_not_confirmed_leaves_it_in_fail_safe(client, bearer, junction):
    h = bearer("OPERATOR")
    put(client, junction, h, "OUT_OF_SERVICE")  # the all red is not confirmed yet
    r = put(client, junction, h, "ACTIVE", reason=None)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["status"] == "ACTIVE"
    assert data["state"]["mode"] == "FAIL_SAFE"  # an operator finishes the job with RETURN_TO_AUTOMATIC once it is safe
    ack_pending(junction)
    r = client.post(f"/api/junctions/{junction.pk}/commands", {"type": "RETURN_TO_AUTOMATIC"}, format="json", **h)
    assert r.status_code in (200, 202), r.content
    assert JunctionState.objects.get(pk=junction.pk).mode == "AUTOMATIC"


def test_activating_an_active_junction_is_a_noop(client, bearer, junction):
    version = JunctionState.objects.get(pk=junction.pk).version
    assert put(client, junction, bearer("OPERATOR"), "ACTIVE", reason=None).status_code == 200
    assert JunctionState.objects.get(pk=junction.pk).version == version


# ------------------------------------------------------------------------------------------- reading it
def test_the_list_shows_and_filters_by_status(client, bearer, junction):
    other = make_junction("B")
    out_of_service(client, junction, bearer("OPERATOR"))
    rows = client.get("/api/junctions", **bearer("VIEWER")).json()["data"]
    by_code = {r["code"]: r for r in rows}
    assert by_code["A"]["status"] == "OUT_OF_SERVICE" and by_code["B"]["status"] == "ACTIVE"
    only = client.get("/api/junctions?status=OUT_OF_SERVICE", **bearer("VIEWER")).json()["data"]
    assert [r["code"] for r in only] == ["A"]
    assert client.get("/api/junctions?status=NOPE", **bearer("VIEWER")).status_code == 400
    assert other.pk


def test_the_snapshot_of_an_active_junction_says_active(client, bearer, junction):
    data = client.get(f"/api/junctions/{junction.pk}", **bearer("VIEWER")).json()["data"]
    assert data["status"] == "ACTIVE" and data["status_reason"] is None
