import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions import services as junction_services
from app.junctions.models import ControllerCommand, JunctionState
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import settle_green
from app.telemetry import services
from app.telemetry.models import VehicleTrack

pytestmark = pytest.mark.django_db


@pytest.fixture
def junction():
    return make_junction("A", controller_mode="MANUAL")


def event(junction, **over):
    body = {
        "event_id": str(uuid.uuid4()),
        "junction_id": str(junction.pk),
        "direction": "N",
        "vehicle_id": "TRUCK-1",
        "vehicle_type": "TRUCK",
        "event_type": "VEHICLE_ARRIVED",
        "sequence_no": 1,
        "timestamp": timezone.now().isoformat(),
        **over,
    }
    return body


def post(client, body, headers):
    return client.post("/api/telemetry/events", body, format="json", **headers)


def counts(client, junction, headers):
    return {
        d: q["count"]
        for d, q in client.get(f"/api/junctions/{junction.pk}", **headers).json()["data"]["queues"].items()
    }


# ---------------------------------------------------------------- happy path
def test_arrival_is_recorded_and_queues_the_vehicle(client, bearer, junction):
    h = bearer("OPERATOR")
    r = post(client, event(junction), h)
    assert r.status_code == 201, r.content
    data = r.json()["data"]
    assert data["outcome"] == "APPLIED" and data["duplicate"] is False
    assert data["queue_counts"]["N"] == 1
    assert counts(client, junction, h) == {"N": 1, "S": 0, "E": 0, "W": 0}


def test_clearance_removes_the_vehicle(client, bearer, junction):
    h = bearer("OPERATOR")
    post(client, event(junction, sequence_no=1), h)
    r = post(client, event(junction, sequence_no=2, event_type="VEHICLE_CLEARED"), h)
    assert r.json()["data"]["outcome"] == "APPLIED"
    assert counts(client, junction, h)["N"] == 0


# ---------------------------------------------------------------- idempotency
def test_a_retried_event_id_is_applied_once(client, bearer, junction):
    h = bearer("OPERATOR")
    body = event(junction)
    first, again = post(client, body, h), post(client, body, h)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["data"]["duplicate"] is True
    assert again.json()["data"]["outcome"] == first.json()["data"]["outcome"]
    assert counts(client, junction, h)["N"] == 1
    assert AuditLog.objects.filter(dedupe_key=body["event_id"]).count() == 1


def test_a_duplicate_does_not_bump_the_state_version(client, bearer, junction):
    h = bearer("OPERATOR")
    body = event(junction)
    post(client, body, h)
    version = JunctionState.objects.get(pk=junction.pk).version
    post(client, body, h)
    assert JunctionState.objects.get(pk=junction.pk).version == version


def test_a_duplicate_of_an_ignored_event_returns_the_original_outcome(client, bearer, junction):
    h = bearer("OPERATOR")
    post(client, event(junction, sequence_no=5), h)
    stale = event(junction, sequence_no=2, event_type="VEHICLE_CLEARED")
    assert post(client, stale, h).json()["data"]["outcome"] == "IGNORED_STALE"
    again = post(client, stale, h)
    assert again.status_code == 200 and again.json()["data"]["outcome"] == "IGNORED_STALE"


def test_an_event_id_cannot_be_reused_on_another_junction(client, bearer, junction):
    other = make_junction("B")
    h = bearer("OPERATOR")
    body = event(junction)
    post(client, body, h)
    r = post(client, {**body, "junction_id": str(other.pk)}, h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "EVENT_ID_CONFLICT"
    assert counts(client, other, h) == {"N": 0, "S": 0, "E": 0, "W": 0}


# ---------------------------------------------------------------- out-of-order
def test_a_clear_that_arrives_before_its_arrival_leaves_the_queue_empty(client, bearer, junction):
    """Network reordering: CLEARED(seq 2) is processed first, then ARRIVED(seq 1) shows up late. The vehicle is gone."""
    h = bearer("OPERATOR")
    post(client, event(junction, sequence_no=2, event_type="VEHICLE_CLEARED"), h)
    late = post(client, event(junction, sequence_no=1), h)
    assert late.json()["data"]["outcome"] == "IGNORED_STALE"
    assert counts(client, junction, h)["N"] == 0


def test_an_older_arrival_cannot_resurrect_a_cleared_vehicle(client, bearer, junction):
    h = bearer("OPERATOR")
    post(client, event(junction, sequence_no=1), h)
    post(client, event(junction, sequence_no=3, event_type="VEHICLE_CLEARED"), h)
    stale = post(client, event(junction, sequence_no=2), h)
    assert stale.json()["data"]["outcome"] == "IGNORED_STALE"
    assert counts(client, junction, h)["N"] == 0


def test_a_repeated_arrival_does_not_double_count(client, bearer, junction):
    h = bearer("OPERATOR")
    post(client, event(junction, sequence_no=1), h)
    r = post(client, event(junction, sequence_no=2), h)  # new event_id, vehicle already present
    assert r.json()["data"]["outcome"] == "IGNORED_REDUNDANT"
    assert counts(client, junction, h)["N"] == 1


def test_queue_counts_never_go_negative(client, bearer, junction):
    h = bearer("OPERATOR")
    for seq in (1, 2, 3):
        post(client, event(junction, sequence_no=seq, event_type="VEHICLE_CLEARED"), h)
    assert counts(client, junction, h)["N"] == 0


def test_a_clear_from_a_different_direction_is_ignored(client, bearer, junction):
    h = bearer("OPERATOR")
    post(client, event(junction, sequence_no=1), h)
    r = post(client, event(junction, sequence_no=2, direction="E", event_type="VEHICLE_CLEARED"), h)
    assert r.json()["data"]["outcome"] == "IGNORED_INCONSISTENT"
    assert counts(client, junction, h)["N"] == 1


def test_sequences_are_tracked_per_vehicle(client, bearer, junction):
    h = bearer("OPERATOR")
    post(client, event(junction, vehicle_id="TRUCK-1", sequence_no=50), h)
    r = post(client, event(junction, vehicle_id="TRUCK-2", sequence_no=1, direction="E"), h)
    assert r.json()["data"]["outcome"] == "APPLIED", "another vehicle's high sequence must not make this one stale"


def test_wait_time_uses_server_receive_time_not_the_device_clock(client, bearer, junction):
    h = bearer("OPERATOR")
    skewed = (timezone.now() - timedelta(hours=3)).isoformat()  # a device whose clock is hours behind
    post(client, event(junction, timestamp=skewed), h)
    waited = client.get(f"/api/junctions/{junction.pk}", **h).json()["data"]["queues"]["N"]["oldest_wait_seconds"]
    assert waited < 5, "a skewed device clock must not inflate the wait and win the scheduler"


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize(
    "mutation",
    [
        {"event_id": ""},
        {"event_id": "x" * 65},
        {"event_id": "has space"},
        {"event_id": "id\n"},
        {"vehicle_id": "truck☃"},
        {"vehicle_id": "١٢"},  # Arabic-Indic digits
        {"vehicle_type": "BICYCLE"},
        {"event_type": "VEHICLE_TELEPORTED"},
        {"sequence_no": -1},
        {"sequence_no": 2**53},
        {"sequence_no": "1"},
        {"sequence_no": True},
        {"timestamp": "2026-12-07T04:15:30"},  # naive
        {"timestamp": "yesterday"},
        {"timestamp": (timezone.now() + timedelta(hours=1)).isoformat()},
        {"timestamp": (timezone.now() - timedelta(days=3)).isoformat()},
        {"direction": "UP"},
        {"direction": "n"},
        {"direction": "N\n"},
        {"junction_id": "not-a-uuid"},
        {"surprise": "field"},
        {"queue_counts": {"N": 99}},
    ],
)
def test_invalid_events_are_rejected_and_change_nothing(client, bearer, junction, mutation):
    r = post(client, event(junction, **mutation), bearer("OPERATOR"))
    assert r.status_code == 400, (mutation, r.content)
    assert VehicleTrack.objects.count() == 0
    assert AuditLog.objects.filter(junction=junction, event_type="VEHICLE_ARRIVED").count() == 0


def test_missing_fields_are_rejected(client, bearer, junction):
    body = event(junction)
    del body["sequence_no"]
    assert post(client, body, bearer("OPERATOR")).status_code == 400


def test_unknown_junction_is_404(client, bearer):
    r = post(client, event(type("J", (), {"pk": uuid.uuid4()})), bearer("OPERATOR"))
    assert r.status_code == 404


def test_non_json_and_oversized_bodies_are_rejected(client, bearer, junction):
    h = bearer("OPERATOR")
    assert client.post("/api/telemetry/events", "not json", content_type="application/json", **h).status_code == 400
    assert client.post("/api/telemetry/events", "x" * 20_000, content_type="application/json", **h).status_code == 413


# ---------------------------------------------------------------- authn / authz
def test_requires_authentication(client, junction):
    assert post(client, event(junction), {}).status_code == 401


def test_a_viewer_cannot_inject_telemetry(client, bearer, junction):
    assert post(client, event(junction), bearer("VIEWER")).status_code == 403


def test_a_telemetry_device_key_is_accepted(client, device_headers, junction):
    assert post(client, event(junction), device_headers("TELEMETRY")).status_code == 201


def test_a_controller_device_key_cannot_send_telemetry(client, device_headers, junction):
    assert post(client, event(junction), device_headers("CONTROLLER")).status_code == 403


def test_a_wrong_device_key_is_401(client, junction):
    r = post(client, event(junction), {"HTTP_AUTHORIZATION": "Device bl_deadbeef_notthesecret"})
    assert r.status_code == 401


def test_the_actor_is_recorded_in_the_audit_log(client, device_headers, junction):
    post(client, event(junction), device_headers("TELEMETRY"))
    row = AuditLog.objects.get(junction=junction, event_type="VEHICLE_ARRIVED")
    assert row.actor_type == "DEVICE" and row.actor_id


# ---------------------------------------------------------------- emergency
def test_an_emergency_arrival_preempts_through_the_full_clearance(client, bearer):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)  # NS is green
    h = bearer("OPERATOR")
    r = post(client, event(junction, direction="E", vehicle_id="AMB-1", vehicle_type="EMERGENCY"), h)
    assert r.status_code == 201 and r.json()["data"]["mode"] == "EMERGENCY"
    state = client.get(f"/api/junctions/{junction.pk}", **h).json()["data"]["state"]
    assert state["emergency"]["group"] == "EW"
    assert state["desired_signals"] == {"N": "YELLOW", "S": "YELLOW", "E": "RED", "W": "RED"}, (
        "NS clears via YELLOW; EW is not green yet"
    )
    assert ControllerCommand.objects.filter(junction=junction, status="PENDING").count() == 1


def test_a_redundant_emergency_event_does_not_preempt(client, bearer):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    h = bearer("OPERATOR")
    post(client, event(junction, direction="N", vehicle_id="AMB-1", vehicle_type="EMERGENCY", sequence_no=5), h)
    version = JunctionState.objects.get(pk=junction.pk).version
    r = post(
        client, event(junction, direction="E", vehicle_id="AMB-1", vehicle_type="EMERGENCY", sequence_no=3), h
    )  # stale
    assert r.json()["data"]["outcome"] == "IGNORED_STALE"
    assert JunctionState.objects.get(pk=junction.pk).version == version
    assert JunctionState.objects.get(pk=junction.pk).emergency_group == "NS", (
        "a stale event must not redirect the emergency"
    )


# ---------------------------------------------------------------- sensor failure: stuck sensor / ghost vehicle
def test_a_ghost_vehicle_is_expired_and_audited(client, bearer, junction):
    h = bearer("OPERATOR")
    post(client, event(junction), h)
    later = timezone.now() + timedelta(seconds=10_000)
    assert services.telemetry_expire_stale(now=later) == 1
    assert counts(client, junction, h)["N"] == 0
    assert AuditLog.objects.filter(junction=junction, event_type="VEHICLE_EXPIRED").count() == 1
    assert services.telemetry_expire_stale(now=later) == 0, "expiry is idempotent"


def test_a_fresh_vehicle_is_not_expired(client, bearer, junction):
    post(client, event(junction), bearer("OPERATOR"))
    assert services.telemetry_expire_stale(now=timezone.now() + timedelta(seconds=60)) == 0


def test_a_ghost_never_wins_the_scheduler_even_before_expiry_runs(client, bearer):
    """The stuck sensor says 3 trucks are waiting east forever. Past the presence cutoff they stop counting immediately."""
    junction = make_junction("A", controller_mode="MANUAL")
    h = bearer("OPERATOR")
    for i in range(3):
        post(client, event(junction, direction="E", vehicle_id=f"GHOST-{i}", sequence_no=1), h)
    far = timezone.now() + timedelta(seconds=10_000)
    snapshot = junction_services.junction_snapshot(junction_id=junction.pk, now=far)
    assert snapshot["queues"]["E"]["count"] == 0
