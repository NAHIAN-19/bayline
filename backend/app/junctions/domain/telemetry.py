"""Out-of-order-safe vehicle tracking (docs/04 "Telemetry track rules", ADR-008).

Presence is decided by the highest `sequence_no` seen per (junction, vehicle). Queue counts are derived from
present tracks, so they cannot go negative (I5).
"""

from __future__ import annotations

from datetime import datetime

from .types import EventKind, TelemetryOutcome, VehicleTrack, VehicleType


def apply_vehicle_event(
    track: VehicleTrack | None,
    *,
    kind: EventKind,
    direction: str,
    vehicle_type: VehicleType,
    seq: int,
    now: datetime,
) -> tuple[VehicleTrack, TelemetryOutcome]:
    arriving = kind is EventKind.VEHICLE_ARRIVED
    if track is None:
        return (
            VehicleTrack(
                last_seq=seq,
                present=arriving,
                direction=direction,
                vehicle_type=vehicle_type,
                arrived_at=now if arriving else None,
            ),
            TelemetryOutcome.APPLIED,
        )
    if seq <= track.last_seq:
        return track, TelemetryOutcome.IGNORED_STALE
    if arriving:
        if track.present:
            return _advance(track, seq), TelemetryOutcome.IGNORED_REDUNDANT
        return (
            VehicleTrack(last_seq=seq, present=True, direction=direction, vehicle_type=vehicle_type, arrived_at=now),
            TelemetryOutcome.APPLIED,
        )
    if not track.present:
        return _advance(track, seq), TelemetryOutcome.IGNORED_REDUNDANT
    if direction != track.direction:
        return track, TelemetryOutcome.IGNORED_INCONSISTENT
    return (
        VehicleTrack(
            last_seq=seq, present=False, direction=track.direction, vehicle_type=track.vehicle_type, arrived_at=None
        ),
        TelemetryOutcome.APPLIED,
    )


def _advance(track: VehicleTrack, seq: int) -> VehicleTrack:
    return VehicleTrack(
        last_seq=seq,
        present=track.present,
        direction=track.direction,
        vehicle_type=track.vehicle_type,
        arrived_at=track.arrived_at,
    )
