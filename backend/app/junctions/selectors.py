"""Read-only queries. Return plain dicts (no model instances) on hot paths. No writes, ever."""

from __future__ import annotations

from datetime import datetime

from django.db.models import Count, Min

from app.audit.models import AuditLog
from app.shared.exceptions import NotFound
from app.shared.pagination import keyset_page
from app.telemetry.models import VehicleTrack

from .domain.presence import expiry_cutoff
from .domain.scoring import build_queues
from .domain.types import Mode, QueueRow, VehicleType
from .mapping import config_from_junction
from .models import Junction, JunctionState


def presence_cutoff(junction: Junction, s: JunctionState, now: datetime) -> datetime | None:
    """Vehicles that arrived before this are sensor ghosts; None means nobody is (domain/presence.py has the policy)."""
    return expiry_cutoff(
        now,
        mode=Mode(s.mode),
        mode_since=s.mode_since or s.updated_at,
        max_seconds=junction.presence_max_seconds,
        hold_until=s.queue_hold_until,
    )


def queue_rows(junction_id, cutoff: datetime | None) -> list[QueueRow]:
    qs = VehicleTrack.objects.filter(junction_id=junction_id, present=True)
    if cutoff is not None:
        qs = qs.filter(arrived_at__gte=cutoff)
    rows = qs.order_by().values("direction", "vehicle_type").annotate(n=Count("id"), oldest=Min("arrived_at"))
    return [QueueRow(r["direction"], VehicleType(r["vehicle_type"]), r["n"], r["oldest"]) for r in rows]


def derive_alerts(s: JunctionState, now: datetime) -> list[dict]:
    alerts = []
    # "since" is when the mode was ENTERED. updated_at moves on every sensor event and would make a long fail-safe look brand new.
    entered = s.mode_since or s.updated_at
    if s.mode == "FAIL_SAFE":
        alerts.append({"code": "FAIL_SAFE", "since": entered})
    elif s.mode == "DEGRADED":
        alerts.append({"code": "DEGRADED", "since": entered})
    if s.controller_status == "OFFLINE":
        alerts.append(
            {"code": "CONTROLLER_OFFLINE", "since": entered if s.mode in ("FAIL_SAFE", "DEGRADED") else s.updated_at}
        )
    if s.queue_hold_until is not None and s.queue_hold_until > now:
        alerts.append({"code": "QUEUE_HOLD", "since": s.queue_hold_until})
    if s.pending_command_id is not None and s.pending_ack_deadline and now > s.pending_ack_deadline:
        alerts.append({"code": "ACK_OVERDUE", "since": s.pending_ack_deadline})
    if s.pending_command_id is None and s.desired_signals != s.actual_signals:
        alerts.append(
            {
                "code": "DESIRED_ACTUAL_MISMATCH",
                "since": entered if s.mode in ("FAIL_SAFE", "DEGRADED") else s.updated_at,
            }
        )
    return alerts


def snapshot_build(junction: Junction, s: JunctionState, rows: list[QueueRow], now: datetime) -> dict:
    cfg = config_from_junction(junction)
    queues = build_queues(cfg, rows)
    pending = None
    if s.pending_command_id is not None:
        pending = {
            "command_id": s.pending_command_id,
            "issued_at": s.pending_issued_at,
            "ack_deadline": s.pending_ack_deadline,
        }
    return {
        "id": junction.id,
        "code": junction.code,
        "name": junction.name,
        "config": {
            "phase_groups": junction.phase_groups,
            "timings": {
                "yellow_seconds": junction.yellow_seconds,
                "all_red_seconds": junction.all_red_seconds,
                "min_green_seconds": junction.min_green_seconds,
                "max_green_seconds": junction.max_green_seconds,
                "ack_timeout_seconds": junction.ack_timeout_seconds,
                "recall_seconds": junction.recall_seconds,
                "presence_max_seconds": junction.presence_max_seconds,
            },
            "controller_mode": junction.controller_mode,
        },
        "state": {
            "version": s.version,
            "mode": s.mode,
            "phase": s.phase,
            "active_group": s.active_group,
            "target_group": s.target_group,
            "desired_signals": s.desired_signals,
            "actual_signals": s.actual_signals,
            "controller_status": s.controller_status,
            "phase_started_at": s.phase_started_at,
            "next_wakeup_at": s.next_wakeup_at,
            "manual": {"group": s.manual_group, "expires_at": s.manual_expires_at},
            "emergency": {"group": s.emergency_group},
            "pending_command": pending,
            "degraded_reason": s.degraded_reason,
            "queue_hold_until": s.queue_hold_until if s.queue_hold_until and s.queue_hold_until > now else None,
            "alerts": derive_alerts(s, now),
        },
        "queues": {
            d: {
                "count": q.count,
                "weighted": q.weighted,
                "oldest_wait_seconds": round((now - q.oldest_arrival).total_seconds(), 1) if q.oldest_arrival else 0,
            }
            for d, q in queues.items()
        },
        "server_time": now,
    }


def junction_snapshot_get(junction_id, now: datetime) -> dict:
    """<= 2 queries: junction+state in one join, then the queue summary."""
    try:
        s = JunctionState.objects.select_related("junction").get(pk=junction_id, junction__is_active=True)
    except (JunctionState.DoesNotExist, ValueError):
        raise NotFound("Junction not found.") from None
    return snapshot_build(s.junction, s, queue_rows(junction_id, presence_cutoff(s.junction, s, now)), now)


def junction_list() -> list[dict]:
    """2 queries max, capped at 100."""
    rows = (
        JunctionState.objects.filter(junction__is_active=True)
        .select_related("junction")
        .order_by("junction__code")[:100]
    )
    return [
        {
            "id": s.junction_id,
            "code": s.junction.code,
            "name": s.junction.name,
            "mode": s.mode,
            "controller_status": s.controller_status,
            "updated_at": s.updated_at,
        }
        for s in rows
    ]


def junction_exists(junction_id) -> bool:
    try:
        return Junction.objects.filter(pk=junction_id, is_active=True).exists()
    except ValueError:
        return False


AUDIT_FIELDS = (
    "id",
    "occurred_at",
    "event_type",
    "direction",
    "mode",
    "actor_type",
    "actor_id",
    "correlation_id",
    "state_version",
    "payload",
)


def audit_log_list(
    junction_id, *, event_types=None, direction=None, mode=None, since=None, until=None, cursor=None, limit=50
) -> dict:
    """2 queries: junction existence (404) + one keyset page. Filters map to the documented audit indexes."""
    if not junction_exists(junction_id):
        raise NotFound("Junction not found.")
    qs = AuditLog.objects.filter(junction_id=junction_id).order_by("-id")
    if event_types:
        qs = qs.filter(event_type__in=event_types)
    if direction:
        qs = qs.filter(direction=direction)
    if mode:
        qs = qs.filter(mode=mode)
    if since:
        qs = qs.filter(occurred_at__gte=since)
    if until:
        qs = qs.filter(occurred_at__lte=until)
    rows, next_cursor = keyset_page(qs.values(*AUDIT_FIELDS), cursor=cursor, limit=limit)
    return {"items": rows, "next_cursor": next_cursor}
