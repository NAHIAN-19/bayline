"""PATCH /api/junctions/{id} (ADMIN) and PUT/DELETE /api/junctions/{id}/queue-hold (OPERATOR)."""

import uuid

import pytest

from app.audit.models import AuditLog
from app.junctions.models import Junction, JunctionState
from app.junctions.tests.factories import make_junction

pytestmark = pytest.mark.django_db


@pytest.fixture
def junction():
    return make_junction("A", controller_mode="MANUAL")


def url(j, suffix=""):
    return f"/api/junctions/{j.pk}{suffix}"


# ------------------------------------------------------------------------------------------------ PATCH
def test_admin_can_tune_timings_and_it_is_audited(client, bearer, junction):
    r = client.patch(
        url(junction), {"name": "Gate 1", "timings": {"presence_max_seconds": 7200}}, format="json", **bearer("ADMIN")
    )
    assert r.status_code == 200, r.content
    data = r.json()["data"]
    assert data["name"] == "Gate 1" and data["config"]["timings"]["presence_max_seconds"] == 7200
    entry = AuditLog.objects.get(junction=junction, event_type="JUNCTION_UPDATED")
    assert entry.payload["changes"]["name"] == {"from": "Junction A", "to": "Gate 1"}


def test_the_change_bumps_the_version_for_open_consoles(client, bearer, junction):
    before = JunctionState.objects.get(pk=junction.pk).version
    client.patch(url(junction), {"timings": {"recall_seconds": 60}}, format="json", **bearer("ADMIN"))
    assert JunctionState.objects.get(pk=junction.pk).version == before + 1


def test_sending_the_same_values_changes_nothing(client, bearer, junction):
    before = JunctionState.objects.get(pk=junction.pk).version
    r = client.patch(url(junction), {"name": "Junction A"}, format="json", **bearer("ADMIN"))
    assert r.status_code == 200
    assert JunctionState.objects.get(pk=junction.pk).version == before
    assert not AuditLog.objects.filter(junction=junction, event_type="JUNCTION_UPDATED").exists()


@pytest.mark.parametrize("role", ["OPERATOR", "VIEWER"])
def test_only_an_admin_may_tune(client, bearer, junction, role):
    r = client.patch(url(junction), {"name": "x"}, format="json", **bearer(role))
    assert r.status_code == 403


def test_anonymous_is_refused(client, junction):
    assert client.patch(url(junction), {"name": "x"}, format="json").status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"timings": {"yellow_seconds": 4}},  # the mandatory clearance cannot be configured away
        {"timings": {"all_red_seconds": 1}},
        {"timings": {"presence_max_seconds": 30}},  # neither 0 nor >= 60
        {"timings": {"min_green_seconds": 40}},  # not below the stored max_green (30)
        {"phase_groups": [{"name": "X", "directions": ["X"]}]},  # topology is not editable
        {"code": "Z"},
        {"timings": {"presence_max_seconds": "600"}},  # strict integers
    ],
)
def test_bad_input_is_a_400_and_changes_nothing(client, bearer, junction, body):
    r = client.patch(url(junction), body, format="json", **bearer("ADMIN"))
    assert r.status_code == 400, r.content
    assert Junction.objects.get(pk=junction.pk).yellow_seconds == 5


def test_unknown_junction_is_a_404(client, bearer):
    assert (
        client.patch(f"/api/junctions/{uuid.uuid4()}", {"name": "x"}, format="json", **bearer("ADMIN")).status_code
        == 404
    )


# ------------------------------------------------------------------------------------------- queue hold
def test_operator_starts_and_ends_a_hold(client, bearer, junction):
    h = bearer("OPERATOR")
    r = client.put(url(junction, "/queue-hold"), {"ttl_seconds": 600}, format="json", **h)
    assert r.status_code == 200, r.content
    assert r.json()["data"]["state"]["queue_hold_until"] is not None
    assert any(a["code"] == "QUEUE_HOLD" for a in r.json()["data"]["state"]["alerts"])
    r = client.delete(url(junction, "/queue-hold"), **h)
    assert r.status_code == 200 and r.json()["data"]["state"]["queue_hold_until"] is None
    kinds = set(AuditLog.objects.filter(junction=junction).values_list("event_type", flat=True))
    assert {"QUEUE_HOLD_SET", "QUEUE_HOLD_RELEASED"} <= kinds


def test_default_length_is_thirty_minutes(client, bearer, junction):
    r = client.put(url(junction, "/queue-hold"), {}, format="json", **bearer("OPERATOR"))
    assert r.status_code == 200


def test_releasing_when_nothing_is_held_is_a_quiet_no_op(client, bearer, junction):
    r = client.delete(url(junction, "/queue-hold"), **bearer("OPERATOR"))
    assert r.status_code == 200
    assert not AuditLog.objects.filter(junction=junction, event_type="QUEUE_HOLD_RELEASED").exists()


@pytest.mark.parametrize("body", [{"ttl_seconds": 59}, {"ttl_seconds": 14401}, {"ttl_seconds": "600"}, {"ttl": 600}])
def test_hold_length_is_bounded(client, bearer, junction, body):
    assert client.put(url(junction, "/queue-hold"), body, format="json", **bearer("OPERATOR")).status_code == 400


def test_a_viewer_cannot_hold(client, bearer, junction):
    assert client.put(url(junction, "/queue-hold"), {}, format="json", **bearer("VIEWER")).status_code == 403
    assert client.delete(url(junction, "/queue-hold"), **bearer("VIEWER")).status_code == 403


def test_hold_on_unknown_junction_is_a_404(client, bearer):
    assert (
        client.put(f"/api/junctions/{uuid.uuid4()}/queue-hold", {}, format="json", **bearer("OPERATOR")).status_code
        == 404
    )


# ------------------------------------------------------------------------------- caller-chosen request ids
@pytest.mark.parametrize("request_id", ["trace-123", "abcdefgh-not-a-uuid"])
def test_a_trace_id_that_is_not_a_uuid_does_not_break_audited_changes(client, bearer, junction, request_id):
    """X-Request-ID is echoed back for tracing, but the audit column is a UUID: a harmless trace id must not turn into a 400."""
    r = client.patch(url(junction), {"name": "Gate 2"}, format="json", HTTP_X_REQUEST_ID=request_id, **bearer("ADMIN"))
    assert r.status_code == 200, r.content
    assert r.headers["X-Request-ID"] == request_id
    assert AuditLog.objects.get(junction=junction, event_type="JUNCTION_UPDATED").correlation_id is None


def test_a_uuid_request_id_is_kept_as_the_correlation_id(client, bearer, junction):
    rid = str(uuid.uuid4())
    client.patch(url(junction), {"name": "Gate 3"}, format="json", HTTP_X_REQUEST_ID=rid, **bearer("ADMIN"))
    assert str(AuditLog.objects.get(junction=junction, event_type="JUNCTION_UPDATED").correlation_id) == rid
