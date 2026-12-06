"""The database enforces what it can (hard rule 9): every safety constraint is proven here against real Postgres."""

import uuid

import pytest
from django.db import DataError, IntegrityError, connection, transaction
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions.mapping import state_from_model, state_to_fields
from app.junctions.models import ControllerCommand, Junction, JunctionState
from app.junctions.tests.factories import make_junction
from app.shared.models import ImmutableRecordError
from app.telemetry.models import VehicleTrack

pytestmark = pytest.mark.django_db


def audit(junction, **kw):
    return AuditLog.objects.create(
        junction=junction, event_type="VEHICLE_ARRIVED", actor_type="SYSTEM", state_version=1, **kw
    )


def test_state_round_trips_through_the_mapper_unchanged():
    j = make_junction()
    state = state_from_model(JunctionState.objects.get(pk=j.pk))
    assert state_to_fields(state)["desired_signals"] == {"N": "RED", "S": "RED", "E": "RED", "W": "RED"}
    assert state_from_model(JunctionState(junction=j, **state_to_fields(state))) == state


@pytest.mark.parametrize("code", ["a", "TOOLONGCODE", "A-1", "", "A\n"])
def test_junction_code_format_is_enforced_by_the_database(code):
    with pytest.raises((IntegrityError, DataError)), transaction.atomic():  # DataError: wider than the column
        Junction.objects.create(code=code, name="x", phase_groups=[])


def test_junction_code_is_unique():
    make_junction("B")
    with pytest.raises(IntegrityError), transaction.atomic():
        Junction.objects.create(code="B", name="dup", phase_groups=[])


@pytest.mark.parametrize("field,value", [("yellow_seconds", 4), ("all_red_seconds", 1)])
def test_clearance_minimums_are_enforced_by_the_database(field, value):
    """The mandatory 5 s yellow / 2 s all-red cannot be configured away, even by direct SQL."""
    with pytest.raises(IntegrityError), transaction.atomic():
        make_junction("C", **{field: value})


def test_max_green_must_exceed_min_green():
    with pytest.raises(IntegrityError), transaction.atomic():
        make_junction("D", min_green_seconds=10, max_green_seconds=10)


def test_a_green_phase_must_name_its_active_group():
    j = make_junction("E")
    with pytest.raises(IntegrityError), transaction.atomic():
        JunctionState.objects.filter(pk=j.pk).update(phase="GREEN", active_group=None)


def test_manual_and_emergency_modes_must_name_their_group():
    j = make_junction("F")
    for mode in ("MANUAL", "EMERGENCY"):
        with pytest.raises(IntegrityError), transaction.atomic():
            JunctionState.objects.filter(pk=j.pk).update(mode=mode)


def test_unknown_phase_or_mode_is_rejected_by_the_database():
    j = make_junction("G")
    with pytest.raises(IntegrityError), transaction.atomic():
        JunctionState.objects.filter(pk=j.pk).update(phase="PURPLE")
    with pytest.raises(IntegrityError), transaction.atomic():
        JunctionState.objects.filter(pk=j.pk).update(mode="CHAOS")


def _command(j, status="PENDING"):
    now = timezone.now()
    return ControllerCommand.objects.create(
        junction=j,
        desired_signals={},
        desired_phase="ALL_RED",
        status=status,
        issued_at=now,
        ack_deadline=now,
        state_version=1,
    )


def test_only_one_pending_controller_command_per_junction():
    j = make_junction("H")
    _command(j)
    with pytest.raises(IntegrityError), transaction.atomic():
        _command(j)
    _command(j, "ACKED")  # resolved commands are unlimited
    other = make_junction("I")
    _command(other)  # another junction is independent


def test_vehicle_track_is_unique_per_junction_and_vehicle_and_never_negative():
    j = make_junction("J")
    VehicleTrack.objects.create(
        junction=j, vehicle_id="T1", direction="N", vehicle_type="TRUCK", present=False, last_seq=1
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        VehicleTrack.objects.create(
            junction=j, vehicle_id="T1", direction="N", vehicle_type="TRUCK", present=False, last_seq=2
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        VehicleTrack.objects.create(
            junction=j, vehicle_id="T2", direction="N", vehicle_type="TRUCK", present=False, last_seq=-1
        )
    with (
        pytest.raises(IntegrityError),
        transaction.atomic(),
    ):  # present without an arrival time would break wait scoring
        VehicleTrack.objects.create(
            junction=j, vehicle_id="T3", direction="N", vehicle_type="TRUCK", present=True, last_seq=1
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        VehicleTrack.objects.create(
            junction=j, vehicle_id="T4", direction="N", vehicle_type="BICYCLE", present=False, last_seq=1
        )


# ---- audit immutability (ADR-012): three independent layers
def test_audit_row_cannot_be_modified_or_deleted_through_the_model():
    entry = audit(make_junction("K"))
    entry.event_type = "TAMPERED"
    with pytest.raises(ImmutableRecordError):
        entry.save()
    with pytest.raises(ImmutableRecordError):
        entry.delete()
    with pytest.raises(ImmutableRecordError):
        AuditLog.objects.filter(pk=entry.pk).update(event_type="TAMPERED")
    with pytest.raises(ImmutableRecordError):
        AuditLog.objects.all().delete()


def test_audit_row_cannot_be_modified_or_deleted_even_with_raw_sql():
    entry = audit(make_junction("L"))
    for sql in ("UPDATE audit_auditlog SET event_type='X' WHERE id=%s", "DELETE FROM audit_auditlog WHERE id=%s"):
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql, [entry.pk])
    assert AuditLog.objects.get(pk=entry.pk).event_type == "VEHICLE_ARRIVED"


def test_audit_dedupe_key_is_globally_unique():
    j = make_junction("M")
    key = str(uuid.uuid4())
    audit(j, dedupe_key=key)
    with pytest.raises(IntegrityError), transaction.atomic():
        audit(j, dedupe_key=key)
    audit(j)  # NULL keys never collide
    audit(j)


def test_audit_timestamps_default_in_the_database():
    assert audit(make_junction("N")).occurred_at is not None
