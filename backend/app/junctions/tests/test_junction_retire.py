"""DELETE /api/junctions/{id} (ADMIN): retire a junction. Its history is immutable, so it is retired, never erased."""

import uuid

import pytest
from django.utils import timezone

from app.audit.models import AdminAuditEntry, AuditLog
from app.junctions import services
from app.junctions.models import Junction, JunctionState
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import ack_pending, settle_green

pytestmark = pytest.mark.django_db


@pytest.fixture
def junction():
    j = make_junction("A", controller_mode="MANUAL")
    settle_green(j)
    return j


@pytest.fixture
def stopped(client, bearer, junction):
    r = client.put(
        f"/api/junctions/{junction.pk}/status",
        {"status": "OUT_OF_SERVICE", "reason": "closed for good"},
        format="json",
        **bearer("OPERATOR"),
    )
    assert r.status_code == 200
    ack_pending(junction)
    return junction


def delete(client, j, headers):
    return client.delete(f"/api/junctions/{j.pk}", **headers)


def test_an_admin_retires_a_junction_that_is_out_of_service(client, bearer, stopped):
    r = delete(client, stopped, bearer("ADMIN"))
    assert r.status_code == 200, r.content
    assert r.json()["data"]["status"] == "RETIRED"
    assert Junction.objects.get(pk=stopped.pk).status == "RETIRED"


def test_a_working_junction_cannot_be_retired(client, bearer, junction):
    r = delete(client, junction, bearer("ADMIN"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "JUNCTION_NOT_OUT_OF_SERVICE"
    assert Junction.objects.get(pk=junction.pk).status == "ACTIVE"


@pytest.mark.parametrize("role", ["OPERATOR", "VIEWER"])
def test_only_an_admin_may_retire(client, bearer, stopped, role):
    assert delete(client, stopped, bearer(role)).status_code == 403


def test_anonymous_is_refused(client, stopped):
    assert client.delete(f"/api/junctions/{stopped.pk}").status_code == 401


def test_unknown_and_already_retired_junctions_are_404(client, bearer, stopped):
    assert client.delete(f"/api/junctions/{uuid.uuid4()}", **bearer("ADMIN")).status_code == 404
    delete(client, stopped, bearer("ADMIN"))
    assert delete(client, stopped, bearer("ADMIN")).status_code == 404


def test_it_is_audited_in_both_logs(client, bearer, stopped):
    delete(client, stopped, bearer("ADMIN"))
    assert AuditLog.objects.filter(junction=stopped, event_type="JUNCTION_RETIRED").exists()
    e = AdminAuditEntry.objects.get(action="JUNCTION_RETIRED")
    assert e.target_label == "A" and e.actor is not None


def test_the_list_hides_it_unless_asked(client, bearer, stopped):
    make_junction("B")
    delete(client, stopped, bearer("ADMIN"))
    h = bearer("VIEWER")
    assert [r["code"] for r in client.get("/api/junctions", **h).json()["data"]] == ["B"]
    assert [r["code"] for r in client.get("/api/junctions?status=RETIRED", **h).json()["data"]] == ["A"]


def test_its_history_and_snapshot_stay_readable(client, bearer, stopped):
    delete(client, stopped, bearer("ADMIN"))
    h = bearer("VIEWER")
    snap = client.get(f"/api/junctions/{stopped.pk}", **h)
    assert snap.status_code == 200 and snap.json()["data"]["status"] == "RETIRED"
    items = client.get(f"/api/junctions/{stopped.pk}/history", **h).json()["data"]["items"]
    assert any(i["event_type"] == "JUNCTION_RETIRED" for i in items)


def test_nothing_can_operate_a_retired_junction(client, bearer, device_headers, stopped):
    delete(client, stopped, bearer("ADMIN"))
    admin = bearer("ADMIN")
    base = f"/api/junctions/{stopped.pk}"
    assert client.post(f"{base}/commands", {"type": "RETURN_TO_AUTOMATIC"}, format="json", **admin).status_code == 404
    assert client.put(f"{base}/status", {"status": "ACTIVE"}, format="json", **admin).status_code == 404
    assert client.patch(base, {"name": "again"}, format="json", **admin).status_code == 404
    assert client.put(f"{base}/queue-hold", {}, format="json", **admin).status_code == 404
    body = {
        "event_id": str(uuid.uuid4()),
        "junction_id": str(stopped.pk),
        "direction": "E",
        "vehicle_id": "T-1",
        "vehicle_type": "TRUCK",
        "event_type": "VEHICLE_ARRIVED",
        "sequence_no": 1,
        "timestamp": timezone.now().isoformat(),
    }
    assert client.post("/api/telemetry/events", body, format="json", **device_headers("TELEMETRY")).status_code == 404


def test_the_ticker_and_recovery_leave_it_alone(client, bearer, stopped):
    delete(client, stopped, bearer("ADMIN"))
    before = JunctionState.objects.get(pk=stopped.pk).version
    assert services.tick_due_junctions(now=timezone.now() + timezone.timedelta(hours=1)) == 0
    assert services.junction_recover_all(now=timezone.now()) == 0
    assert JunctionState.objects.get(pk=stopped.pk).version == before


def test_its_code_stays_reserved(client, bearer, stopped):
    delete(client, stopped, bearer("ADMIN"))
    r = client.post(
        "/api/junctions",
        {
            "code": "A",
            "name": "New A",
            "phase_groups": [{"name": "NS", "directions": ["N", "S"]}, {"name": "EW", "directions": ["E", "W"]}],
        },
        format="json",
        **bearer("ADMIN"),
    )
    assert r.status_code == 400 and "code" in r.json()["error"]["fields"]


def test_retired_cannot_be_a_requested_status(client, bearer, junction):
    r = client.put(
        f"/api/junctions/{junction.pk}/status", {"status": "RETIRED", "reason": "x"}, format="json", **bearer("ADMIN")
    )
    assert r.status_code == 400
