"""Ghost-vehicle policy end to end: a real queue must survive incidents, outages and restarts (ADR-017)."""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from app.accounts.models import User
from app.audit.models import AuditLog
from app.junctions import services as junction_services
from app.junctions.models import JunctionState
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import ack_pending, age, settle_green
from app.shared.exceptions import NotFound
from app.shared.permissions import Principal
from app.telemetry import services
from app.telemetry.models import VehicleTrack

pytestmark = pytest.mark.django_db


def arrive(client, headers, junction, vehicle="TRUCK-1", direction="E"):
    body = {
        "event_id": str(uuid.uuid4()),
        "junction_id": str(junction.pk),
        "direction": direction,
        "vehicle_id": vehicle,
        "vehicle_type": "TRUCK",
        "event_type": "VEHICLE_ARRIVED",
        "sequence_no": 1,
        "timestamp": timezone.now().isoformat(),
    }
    r = client.post("/api/telemetry/events", body, format="json", **headers)
    assert r.status_code == 201, r.content


def present(junction):
    return VehicleTrack.objects.filter(junction=junction, present=True).count()


@pytest.fixture
def junction():
    return make_junction("A", controller_mode="MANUAL")


def test_a_controller_outage_does_not_erase_the_queue(client, bearer, junction):
    """FAIL_SAFE for longer than the limit is exactly when vehicles really do wait."""
    arrive(client, bearer("OPERATOR"), junction)
    age(junction, 60)
    junction_services.tick_due_junctions(now=timezone.now())  # the first GREEN is commanded...
    ack_pending(junction, result="OFFLINE")  # ...and the controller turns out to be unreachable
    assert JunctionState.objects.get(pk=junction.pk).mode == "FAIL_SAFE"
    far = timezone.now() + timedelta(hours=5)
    assert services.telemetry_expire_stale(now=far) == 0
    assert present(junction) == 1
    snapshot = junction_services.junction_snapshot(junction_id=junction.pk, now=far)
    assert snapshot["queues"]["E"]["count"] == 1


def test_the_limit_is_per_junction(client, bearer):
    short = make_junction("S", controller_mode="MANUAL", presence_max_seconds=120)
    long = make_junction("L", controller_mode="MANUAL", presence_max_seconds=7200)
    h = bearer("OPERATOR")
    arrive(client, h, short)
    arrive(client, h, long)
    later = timezone.now() + timedelta(seconds=600)
    assert services.telemetry_expire_stale(now=later) == 1
    assert present(short) == 0 and present(long) == 1


def test_zero_means_never_expire(client, bearer):
    never = make_junction("N", controller_mode="MANUAL", presence_max_seconds=0)
    arrive(client, bearer("OPERATOR"), never)
    assert services.telemetry_expire_stale(now=timezone.now() + timedelta(days=30)) == 0


# ------------------------------------------------------------------------------------------- operator hold
def operator(bearer_headers):  # the service wants a Principal; build one from a real user
    from app.accounts.models import User
    from app.shared.permissions import Principal

    return Principal("user", User.objects.latest("id").pk, role="OPERATOR")


def test_a_hold_pauses_expiry_then_gives_everyone_a_fresh_window(client, bearer, junction):
    h = bearer("OPERATOR")
    arrive(client, h, junction)
    now = timezone.now()
    junction_services.junction_queue_hold_set(
        actor=operator(h), junction_id=junction.pk, ttl_seconds=3600, correlation_id=None, now=now
    )
    during = now + timedelta(seconds=3000)  # well past the 1800 s limit, still inside the hold
    assert services.telemetry_expire_stale(now=during) == 0
    snap = junction_services.junction_snapshot(junction_id=junction.pk, now=during)
    assert snap["state"]["queue_hold_until"] is not None
    assert {"code": "QUEUE_HOLD"}.items() <= snap["state"]["alerts"][0].items()
    just_after = now + timedelta(seconds=3601)
    assert services.telemetry_expire_stale(now=just_after) == 0, (
        "a hold that just ended must not write everyone off at once"
    )
    much_later = now + timedelta(seconds=3600 + 1801)
    assert services.telemetry_expire_stale(now=much_later) == 1


def test_releasing_a_hold_restarts_the_clock_and_is_audited(client, bearer, junction):
    h = bearer("OPERATOR")
    arrive(client, h, junction)
    now = timezone.now()
    actor = operator(h)
    junction_services.junction_queue_hold_set(
        actor=actor, junction_id=junction.pk, ttl_seconds=3600, correlation_id=None, now=now
    )
    release_at = now + timedelta(seconds=600)
    junction_services.junction_queue_hold_release(
        actor=actor, junction_id=junction.pk, correlation_id=None, now=release_at
    )
    state = JunctionState.objects.get(pk=junction.pk)
    assert state.queue_hold_until == release_at
    assert services.telemetry_expire_stale(now=release_at + timedelta(seconds=60)) == 0
    kinds = list(AuditLog.objects.filter(junction=junction).values_list("event_type", flat=True))
    assert "QUEUE_HOLD_SET" in kinds and "QUEUE_HOLD_RELEASED" in kinds


def test_a_hold_bumps_the_version_so_open_consoles_update(client, bearer, junction):
    before = JunctionState.objects.get(pk=junction.pk).version
    junction_services.junction_queue_hold_set(
        actor=operator(bearer("OPERATOR")), junction_id=junction.pk, ttl_seconds=600, correlation_id=None
    )
    assert JunctionState.objects.get(pk=junction.pk).version == before + 1


def test_holding_an_unknown_junction_is_a_404():
    from app.shared.permissions import Principal

    with pytest.raises(NotFound):
        junction_services.junction_queue_hold_set(
            actor=Principal("user", 1, role="OPERATOR"), junction_id=uuid.uuid4(), ttl_seconds=600, correlation_id=None
        )


def test_settle_green_still_works_with_the_new_columns(junction):
    assert settle_green(junction).mode == "AUTOMATIC"


def _admin():
    user, _ = User.objects.get_or_create(email="tuner@example.com", defaults={"role": "ADMIN", "password": "x"})
    return Principal("user", user.pk, role="ADMIN")


def tighten(junction, seconds, *, now):
    return junction_services.junction_update(
        actor=_admin(),
        junction_id=junction.pk,
        payload={"timings": {"presence_max_seconds": seconds}},
        correlation_id=None,
        now=now,
    )


def test_tightening_the_limit_gives_everyone_a_fresh_window_instead_of_erasing_the_queue(client, bearer):
    """A vehicle has really waited ten minutes under 'never expire'. Changing the number to 120 must not turn it into a ghost."""
    j = make_junction("T", controller_mode="MANUAL", presence_max_seconds=0)
    arrive(client, bearer("OPERATOR"), j)
    changed_at = timezone.now() + timedelta(seconds=600)
    tighten(j, 120, now=changed_at)
    assert services.telemetry_expire_stale(now=changed_at + timedelta(seconds=60)) == 0
    assert present(j) == 1
    assert services.telemetry_expire_stale(now=changed_at + timedelta(seconds=121)) == 1, (
        "the new limit does apply from then on"
    )


def test_changing_the_limit_does_not_cut_an_active_hold_short(client, bearer):
    j = make_junction("H", controller_mode="MANUAL", presence_max_seconds=600)
    arrive(client, bearer("OPERATOR"), j)
    start = timezone.now()
    junction_services.junction_queue_hold_set(
        actor=_admin(), junction_id=j.pk, ttl_seconds=3600, correlation_id=None, now=start
    )
    held_until = JunctionState.objects.get(pk=j.pk).queue_hold_until
    tighten(j, 120, now=start + timedelta(seconds=10))
    assert JunctionState.objects.get(pk=j.pk).queue_hold_until == held_until
    assert services.telemetry_expire_stale(now=start + timedelta(seconds=1800)) == 0
