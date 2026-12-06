from django.db.models import Count, Q

from app.shared.exceptions import NotFound, Unauthenticated
from app.shared.listing import offset_page, order_by

from .models import DeviceKey, User


def user_get(user_id: int) -> User:
    user = User.objects.filter(pk=user_id, is_active=True).only("id", "email", "role").first()
    if user is None:
        raise Unauthenticated("Account not found or disabled.")
    return user


USER_SORTS = {"email": "email", "created_at": "created_at", "role": "role"}
DEVICE_SORTS = {"name": "name", "created_at": "created_at", "scope": "scope"}


def user_list(*, search=None, role=None, is_active=None, sort=None, limit: int, offset: int) -> dict:
    """2 queries: the count and one page (with each user's live sessions counted in the same statement)."""
    qs = User.objects.annotate(active_sessions=Count("sessions"))
    if search:
        qs = qs.filter(email__icontains=search)
    if role:
        qs = qs.filter(role=role)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    qs = qs.order_by(*order_by(sort, USER_SORTS, "email")).values(
        "id", "email", "role", "is_active", "created_at", "active_sessions"
    )
    return offset_page(qs, limit=limit, offset=offset)


def device_list(*, search=None, scope=None, is_active=None, sort=None, limit: int, offset: int) -> dict:
    qs = DeviceKey.objects.all()
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(key_prefix__icontains=search))
    if scope:
        qs = qs.filter(scope=scope)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    qs = qs.order_by(*order_by(sort, DEVICE_SORTS, "name")).values(
        "id", "name", "scope", "key_prefix", "is_active", "created_at"
    )
    return offset_page(qs, limit=limit, offset=offset)


def user_get_any(user_id: int) -> User:
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        raise NotFound("User not found.")
    return user
