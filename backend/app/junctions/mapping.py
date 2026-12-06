"""Model <-> domain dataclass conversion. The only place that knows both shapes (ADR-002)."""

from __future__ import annotations

from datetime import datetime

from django.conf import settings

from .domain.types import (
    ControllerStatus,
    JunctionConfig,
    Mode,
    PendingCommand,
    Phase,
    PhaseGroup,
    Signal,
    VehicleType,
)
from .domain.types import (
    JunctionState as DomainState,
)
from .models import Junction, JunctionState


def config_from_junction(j: Junction) -> JunctionConfig:
    return JunctionConfig(
        groups=tuple(PhaseGroup(g["name"], tuple(g["directions"])) for g in j.phase_groups),
        yellow_seconds=j.yellow_seconds,
        all_red_seconds=j.all_red_seconds,
        min_green_seconds=j.min_green_seconds,
        max_green_seconds=j.max_green_seconds,
        ack_timeout_seconds=j.ack_timeout_seconds,
        starvation_threshold_seconds=j.starvation_threshold_seconds,
        max_wait_seconds=j.max_wait_seconds,
        manual_ttl_default_seconds=j.manual_ttl_default_seconds,
        emergency_timeout_seconds=j.emergency_timeout_seconds,
        max_degraded_retries=j.max_degraded_retries,
        degraded_cooldown_seconds=j.degraded_cooldown_seconds,
        recall_seconds=j.recall_seconds,
        weights={VehicleType(k): v for k, v in settings.SCORING_WEIGHTS.items()},
        wait_coeff=settings.SCORING_WAIT_COEFF,
        starvation_rate=settings.SCORING_STARVATION_RATE,
        hysteresis=settings.SCORING_HYSTERESIS,
    )


def _signals(raw: dict) -> dict[str, Signal]:
    return {d: Signal(v) for d, v in raw.items()}


def _pending_to_json(p: PendingCommand | None) -> dict | None:
    if p is None:
        return None
    return {
        "command_id": p.command_id,
        "desired_phase": str(p.desired_phase),
        "desired_group": p.desired_group,
        "desired_signals": {d: str(v) for d, v in p.desired_signals.items()},
        "issued_at": p.issued_at.isoformat(),
        "ack_deadline": p.ack_deadline.isoformat(),
    }


def _pending_from_json(raw: dict | None) -> PendingCommand | None:
    if not raw:
        return None
    return PendingCommand(
        desired_phase=Phase(raw["desired_phase"]),
        desired_group=raw["desired_group"],
        desired_signals=_signals(raw["desired_signals"]),
        issued_at=datetime.fromisoformat(raw["issued_at"]),
        ack_deadline=datetime.fromisoformat(raw["ack_deadline"]),
        command_id=raw["command_id"],
    )


def state_from_model(m: JunctionState) -> DomainState:
    pending = None
    if m.pending_command_id is not None:
        pending = PendingCommand(
            desired_phase=Phase(m.phase),
            desired_group=m.active_group,
            desired_signals=_signals(m.desired_signals),
            issued_at=m.pending_issued_at,
            ack_deadline=m.pending_ack_deadline,
            command_id=m.pending_command_id,
        )
    return DomainState(
        mode=Mode(m.mode),
        phase=Phase(m.phase),
        active_group=m.active_group,
        target_group=m.target_group,
        desired_signals=_signals(m.desired_signals),
        actual_signals=_signals(m.actual_signals),
        controller_status=ControllerStatus(m.controller_status),
        phase_started_at=m.phase_started_at,
        next_wakeup_at=m.next_wakeup_at,
        manual_group=m.manual_group,
        manual_expires_at=m.manual_expires_at,
        emergency_group=m.emergency_group,
        emergency_started_at=m.emergency_started_at,
        pending_command=pending,
        timed_out_command=_pending_from_json(m.timed_out_command),
        degraded_retries=m.degraded_retries,
        degraded_reason=m.degraded_reason,
        mode_since=m.mode_since or m.updated_at,  # rows from before the column existed fall back to their last change
        version=m.version,
    )


def state_to_fields(s: DomainState) -> dict:
    """Column values for JunctionState (excluding the junction FK)."""
    p = s.pending_command
    return {
        "mode": str(s.mode),
        "phase": str(s.phase),
        "active_group": s.active_group,
        "target_group": s.target_group,
        "desired_signals": {d: str(v) for d, v in s.desired_signals.items()},
        "actual_signals": {d: str(v) for d, v in s.actual_signals.items()},
        "controller_status": str(s.controller_status),
        "phase_started_at": s.phase_started_at,
        "next_wakeup_at": s.next_wakeup_at,
        "manual_group": s.manual_group,
        "manual_expires_at": s.manual_expires_at,
        "emergency_group": s.emergency_group,
        "emergency_started_at": s.emergency_started_at,
        "pending_command_id": p.command_id if p else None,
        "pending_issued_at": p.issued_at if p else None,
        "pending_ack_deadline": p.ack_deadline if p else None,
        "timed_out_command": _pending_to_json(s.timed_out_command),
        "degraded_retries": s.degraded_retries,
        "degraded_reason": s.degraded_reason,
        "mode_since": s.mode_since,
        "version": s.version,
    }
