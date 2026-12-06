"""Writing the administrative log. Call it inside the transaction of the change it records, so the two stand or fall together."""

from __future__ import annotations

from app.shared.permissions import Principal

from .models import AdminAuditEntry


def admin_action_record(
    *,
    actor: Principal | None,
    action: str,
    target_type: str,
    target_id,
    target_label: str,
    detail: dict | None = None,
    correlation_id: str | None = None,
) -> AdminAuditEntry:
    return AdminAuditEntry.objects.create(
        actor_id=actor.id if actor is not None and actor.kind == "user" else None,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        target_label=target_label[:120],
        detail=detail or {},
        correlation_id=correlation_id,
    )
