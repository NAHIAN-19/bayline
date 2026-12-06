"""Telemetry ingestion (idempotent, out-of-order safe) and ghost-vehicle expiry."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.db import IntegrityError, transaction
from django.db.models import Min
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions import selectors
from app.junctions.domain.state_machine import on_telemetry
from app.junctions.domain.telemetry import apply_vehicle_event
from app.junctions.domain.topology import all_directions
from app.junctions.domain.types import AuditEvent, EventKind, TelemetryOutcome, VehicleType
from app.junctions.domain.types import VehicleTrack as DomainTrack
from app.junctions.models import JunctionState
from app.junctions.services import AuditSpec, apply_result, busy_on_lock_timeout, lock_junction, queues_for
from app.shared.exceptions import Conflict, NotFound, ValidationFailed
from app.shared.permissions import Principal

from .models import VehicleTrack


@dataclass(frozen=True)
class IngestResult:
    event_id: str
    outcome: str
    duplicate: bool
    queue_counts: dict
    mode: str
    version: int


def _domain_track(row: VehicleTrack | None) -> DomainTrack | None:
    if row is None:
        return None
    return DomainTrack(row.last_seq, row.present, row.direction, VehicleType(row.vehicle_type), row.arrived_at)


@busy_on_lock_timeout
def telemetry_event_ingest(
    *, actor: Principal, payload: dict, correlation_id: str | None, now: datetime | None = None
) -> IngestResult:
    """One transaction under the junction lock. Duplicates return the stored outcome; late events change nothing."""
    now = now or timezone.now()
    kind, vtype = EventKind(payload["event_type"]), VehicleType(payload["vehicle_type"])
    try:
        with transaction.atomic():
            lk = lock_junction(payload["junction_id"])
            if lk is None:
                raise NotFound("Junction not found.")
            if payload["direction"] not in all_directions(lk.config):
                raise ValidationFailed(
                    fields={
                        "direction": [f"Unknown direction. This junction has: {', '.join(all_directions(lk.config))}."]
                    }
                )
            duplicate = (
                AuditLog.objects.filter(dedupe_key=payload["event_id"])
                .values("junction_id", "payload", "mode", "state_version")
                .first()
            )
            if duplicate is not None:
                if str(duplicate["junction_id"]) != str(lk.junction.pk):
                    raise Conflict("This event_id was already used for a different junction.", code="EVENT_ID_CONFLICT")
                stored = duplicate["payload"]
                return IngestResult(
                    payload["event_id"],
                    stored.get("outcome", "APPLIED"),
                    True,
                    stored.get("queue_counts", {}),
                    duplicate["mode"],
                    duplicate["state_version"],
                )

            row = VehicleTrack.objects.filter(junction_id=lk.junction.pk, vehicle_id=payload["vehicle_id"]).first()
            track, outcome = apply_vehicle_event(
                _domain_track(row),
                kind=kind,
                direction=payload["direction"],
                vehicle_type=vtype,
                seq=payload["sequence_no"],
                now=now,
            )
            if row is None:
                VehicleTrack.objects.create(
                    junction_id=lk.junction.pk,
                    vehicle_id=payload["vehicle_id"],
                    direction=track.direction,
                    vehicle_type=str(track.vehicle_type),
                    present=track.present,
                    last_seq=track.last_seq,
                    arrived_at=track.arrived_at,
                )
            elif _domain_track(row) != track:
                VehicleTrack.objects.filter(pk=row.pk).update(
                    direction=track.direction,
                    vehicle_type=str(track.vehicle_type),
                    present=track.present,
                    last_seq=track.last_seq,
                    arrived_at=track.arrived_at,
                    updated_at=now,
                )

            queues = queues_for(lk, now)
            applied_ok = outcome is TelemetryOutcome.APPLIED
            emergency = (
                payload["direction"]
                if applied_ok and kind is EventKind.VEHICLE_ARRIVED and vtype is VehicleType.EMERGENCY
                else None
            )
            result = on_telemetry(lk.state, lk.config, queues, now, emergency_arrival=emergency)
            counts = {d: q.count for d, q in queues.items()}
            event_type = AuditEvent(kind.value) if applied_ok else AuditEvent.VEHICLE_EVENT_IGNORED
            spec = AuditSpec(
                event_type,
                payload["direction"],
                {
                    "outcome": str(outcome),
                    "vehicle_id": payload["vehicle_id"],
                    "vehicle_type": str(vtype),
                    "kind": str(kind),
                    "sequence_no": payload["sequence_no"],
                    "device_timestamp": payload["timestamp"].isoformat(),
                    "queue_counts": counts,
                },
                dedupe_key=payload["event_id"],
            )
            applied = apply_result(
                lk, result, now=now, actor=actor, correlation_id=correlation_id, audit=[spec], force_bump=applied_ok
            )
            return IngestResult(
                payload["event_id"], str(outcome), False, counts, str(applied.state.mode), applied.state.version
            )
    except IntegrityError as exc:
        if "audit_unique_dedupe_key" in str(exc):  # the same event_id raced in on ANOTHER junction
            raise Conflict(
                "This event_id was already used for a different junction.", code="EVENT_ID_CONFLICT"
            ) from None
        raise


def telemetry_expire_stale(*, now: datetime | None = None, junction_limit: int = 20, vehicle_limit: int = 200) -> int:
    """Ghost vehicles: a CLEARED that never arrived (stuck/occluded sensor) must not hold a queue forever. They are already
    excluded from scheduling by the presence cutoff; this makes the database agree and leaves a visible audit trail.
    The policy (per-junction limit, paused outside AUTOMATIC and during an operator hold) is `domain/presence.py`."""
    now = now or timezone.now()
    oldest = dict(
        VehicleTrack.objects.filter(present=True)
        .order_by()
        .values("junction_id")
        .annotate(oldest=Min("arrived_at"))
        .values_list("junction_id", "oldest")
    )
    # Cheap unlocked pre-check: only junctions that really have something past their own cutoff are locked and touched.
    due = []
    for state in JunctionState.objects.select_related("junction").filter(pk__in=list(oldest)):
        cutoff = selectors.presence_cutoff(state.junction, state, now)
        first = oldest[state.pk]
        if cutoff is not None and first is not None and first < cutoff:
            due.append(state.pk)
    expired = 0
    for jid in due[:junction_limit]:
        with transaction.atomic():
            lk = lock_junction(jid, skip_locked=True)
            if lk is None:
                continue
            cutoff = selectors.presence_cutoff(lk.junction, lk.row, now)  # re-read under the lock
            if cutoff is None:
                continue
            tracks = list(
                VehicleTrack.objects.select_for_update().filter(junction_id=jid, present=True, arrived_at__lt=cutoff)[
                    :vehicle_limit
                ]
            )
            if not tracks:
                continue
            VehicleTrack.objects.filter(pk__in=[t.pk for t in tracks]).update(
                present=False, arrived_at=None, updated_at=now
            )
            specs = [
                AuditSpec(
                    AuditEvent.VEHICLE_EXPIRED,
                    t.direction,
                    {
                        "vehicle_id": t.vehicle_id,
                        "vehicle_type": t.vehicle_type,
                        "present_seconds": int((now - t.arrived_at).total_seconds()),
                        "reason": "no VEHICLE_CLEARED received; treated as a sensor fault",
                    },
                )
                for t in tracks
            ]
            result = on_telemetry(lk.state, lk.config, queues_for(lk, now), now)
            apply_result(lk, result, now=now, actor=None, correlation_id=None, audit=specs, force_bump=True)
            expired += len(tracks)
    return expired
