from django.db.models import Q

from app.shared.listing import offset_page

from .models import AdminAuditEntry


def admin_audit_list(
    *,
    search=None,
    action=None,
    target_type=None,
    actor_id=None,
    since=None,
    until=None,
    oldest_first=False,
    limit: int,
    offset: int,
) -> dict:
    """2 queries: the count and one page (the actor's email comes in the same statement)."""
    qs = AdminAuditEntry.objects.select_related("actor")
    if search:
        qs = qs.filter(
            Q(target_label__icontains=search) | Q(actor__email__icontains=search) | Q(action__icontains=search)
        )
    if action:
        qs = qs.filter(action=action)
    if target_type:
        qs = qs.filter(target_type=target_type)
    if actor_id is not None:
        qs = qs.filter(actor_id=actor_id)
    if since:
        qs = qs.filter(occurred_at__gte=since)
    if until:
        qs = qs.filter(occurred_at__lte=until)
    qs = qs.order_by("id" if oldest_first else "-id")
    page = offset_page(qs, limit=limit, offset=offset)
    page["items"] = [
        {
            "id": e.pk,
            "occurred_at": e.occurred_at,
            "action": e.action,
            "target_type": e.target_type,
            "target_id": e.target_id,
            "target_label": e.target_label,
            "detail": e.detail,
            "correlation_id": e.correlation_id,
            "actor": {"id": e.actor_id, "email": e.actor.email} if e.actor_id else None,
        }
        for e in page["items"]
    ]
    return page
