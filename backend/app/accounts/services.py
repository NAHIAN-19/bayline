"""Auth business logic: login, refresh rotation, logout, WebSocket tickets, device keys. Services never see `request`."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

import jwt
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken

from app.audit.models import AdminAction, AdminTarget
from app.audit.services import admin_action_record
from app.shared.exceptions import Conflict, NotFound, Unauthenticated, ValidationFailed
from app.shared.permissions import ROLE_RANK, Principal

from .authentication import new_device_key
from .models import DeviceKey, User, UserSession

logger = logging.getLogger("bayline.security")

REUSE_GRACE = timedelta(seconds=15)
WS_TICKET_SALT = "ws-ticket"
WS_TICKET_MAX_AGE = 30
_dummy_hash: str | None = None


@dataclass(frozen=True)
class IssuedTokens:
    access: str
    refresh: str
    expires_in: int
    user: User


def _dummy() -> str:
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = make_password("not-a-real-password")
    return _dummy_hash


def user_authenticate(*, email: str, password: str) -> User:
    """Same work whether or not the email exists (timing), and one generic error for every failure."""
    user = User.objects.filter(email__iexact=email.strip()).first() if email else None
    candidate = user.password if user is not None else _dummy()
    password_ok = check_password(password, candidate)
    if user is None or not user.is_active or not password_ok:
        raise Unauthenticated("Invalid credentials.", code="INVALID_CREDENTIALS")
    return user


def _build(user: User, session: UserSession) -> IssuedTokens:
    refresh = RefreshToken.for_user(user)
    refresh["sid"] = str(session.pk)  # which sign-in this is
    refresh["tv"] = str(user.token_version)  # the kill switch value at issue time
    # No role, no email in the token: the role is read from the database on every request (authentication.py).
    access = refresh.access_token
    return IssuedTokens(str(access), str(refresh), int(api_settings.ACCESS_TOKEN_LIFETIME.total_seconds()), user)


def _issue(user: User, user_agent: str = "") -> IssuedTokens:
    """Start a new session for `user` and return its first token pair."""
    session = UserSession.objects.create(user=user, user_agent=user_agent[:200])
    return _build(user, session)


def tokens_login(*, email: str, password: str, user_agent: str = "") -> IssuedTokens:
    return _issue(user_authenticate(email=email, password=password), user_agent)


def _refresh_claims(refresh_token: str) -> tuple[RefreshToken, str, str]:
    """A verified refresh token plus its session id and token_version, or TokenError."""
    token = RefreshToken(refresh_token)  # signature, alg, iss, aud, expiry and the blacklist
    sid, tv = token.get("sid"), token.get("tv")
    if not isinstance(sid, str) or not isinstance(tv, str):
        raise TokenError("token predates sessions")
    return token, sid, tv


def _revoke_if_reused(refresh_token: str) -> None:
    """A correctly signed refresh token that is already blacklisted was used twice: someone copied it. Sign that whole
    sign-in out, so whoever holds the other copy loses access too (the real user simply signs in again)."""
    try:
        payload = jwt.decode(
            refresh_token,
            api_settings.SIGNING_KEY,
            algorithms=[api_settings.ALGORITHM],
            audience=api_settings.AUDIENCE,
            issuer=api_settings.ISSUER,
            options={"verify_exp": False},
        )
    except jwt.PyJWTError:
        return
    if payload.get("token_type") != "refresh" or not isinstance(payload.get("sid"), str):
        return
    # Two tabs refreshing with the same cookie at the same moment is normal, not theft: a short grace window.
    cutoff = timezone.now() - REUSE_GRACE
    if BlacklistedToken.objects.filter(token__jti=payload.get("jti"), blacklisted_at__lt=cutoff).exists():
        UserSession.objects.filter(pk=payload["sid"]).delete()
        logger.warning("refresh_token_reuse", extra={"session": payload["sid"]})


def tokens_refresh(*, refresh_token: str) -> IssuedTokens:
    """One-time-use rotation inside the same session: the presented token is blacklisted and a new one issued. The account,
    the session and `token_version` are re-read from the database, so a deactivated account, a revoked device or a changed
    version ends here. Presenting an already-used token signs that sign-in out entirely."""
    try:
        old, sid, tv = _refresh_claims(refresh_token)
        session = (
            UserSession.objects.select_related("user")
            .filter(pk=sid, user_id=old[api_settings.USER_ID_CLAIM], user__is_active=True, user__token_version=tv)
            .first()
        )
        if session is None:
            raise TokenError("session ended")
        _, spent_by_us = old.blacklist()  # get_or_create on a UNIQUE row: exactly one of two racing callers creates it
        if not spent_by_us:
            raise TokenError("already used")
    except (TokenError, ValueError, DjangoValidationError):
        _revoke_if_reused(refresh_token)
        raise Unauthenticated("Session expired. Sign in again.", code="SESSION_EXPIRED") from None
    UserSession.objects.filter(pk=session.pk).update(last_seen_at=timezone.now())
    return _build(session.user, session)


def tokens_revoke(*, refresh_token: str | None, everywhere: bool = False) -> None:
    """Sign out this device. Quiet: an expired or already-revoked token is the outcome the caller wanted. Signing out EVERYWHERE is
    a security action, so it refuses (rather than reporting success) when there is no usable token to say whose account it is."""

    def nothing_to_do() -> None:
        if everywhere:
            raise Unauthenticated("Session expired. Sign in again, then sign out everywhere.", code="SESSION_EXPIRED")

    if not refresh_token:
        return nothing_to_do()
    try:
        token, sid, _tv = _refresh_claims(refresh_token)
    except (TokenError, ValueError):
        return nothing_to_do()
    user_id = token.get(api_settings.USER_ID_CLAIM)
    token.blacklist()
    if everywhere:
        user_sign_out_everywhere(user_id=user_id)
    else:
        UserSession.objects.filter(pk=sid, user_id=user_id).delete()


def user_sign_out_everywhere(*, user_id: int) -> None:
    """Rotate the kill switch and delete every session: all tokens of this user die on their next use."""
    with transaction.atomic():
        User.objects.filter(pk=user_id).update(token_version=uuid.uuid4())
        UserSession.objects.filter(user_id=user_id).delete()


def sessions_list(*, user_id: int, current_session_id: str | None) -> list[dict]:
    rows = UserSession.objects.filter(user_id=user_id).order_by("-last_seen_at").values()
    return [
        {
            "id": r["id"],
            "user_agent": r["user_agent"],
            "created_at": r["created_at"],
            "last_seen_at": r["last_seen_at"],
            "current": str(r["id"]) == current_session_id,
        }
        for r in rows[:50]
    ]


def session_revoke(*, user_id: int, session_id) -> None:
    deleted, _ = UserSession.objects.filter(pk=session_id, user_id=user_id).delete()
    if not deleted:
        raise NotFound("Session not found.")


def password_change(*, user_id: int, current_password: str, new_password: str) -> None:
    """Needs the current password (a stolen access token alone cannot take the account). Ends every session."""
    user = User.objects.get(pk=user_id)
    if not check_password(current_password, user.password):
        raise Unauthenticated("Current password is wrong.", code="INVALID_CREDENTIALS")
    _validate_new_password(new_password, user)
    user.set_password(new_password)
    user.save(update_fields=["password", "updated_at"])
    user_sign_out_everywhere(user_id=user.pk)


def _validate_new_password(password: str, user: User | None = None) -> None:
    try:
        validate_password(password, user)
    except DjangoValidationError as exc:
        raise ValidationFailed(fields={"new_password": list(exc.messages)}) from None


def ws_ticket_issue(principal: Principal) -> str:
    """A 30 s ticket for ONE sign-in: it names the session (`s`) so the stream can be closed when that session ends."""
    return signing.dumps({"u": principal.id, "r": principal.role, "s": principal.session_id}, salt=WS_TICKET_SALT)


def ws_ticket_verify(ticket: str) -> Principal | None:
    """Signature and age only. Whether the sign-in is still alive is a database question: see `session_alive`."""
    try:
        data = signing.loads(ticket, salt=WS_TICKET_SALT, max_age=WS_TICKET_MAX_AGE)
    except signing.BadSignature:
        return None
    if data.get("r") not in ROLE_RANK or not isinstance(data.get("u"), int) or not isinstance(data.get("s"), str):
        return None
    return Principal("user", data["u"], role=data["r"], session_id=data["s"])


def session_alive(principal: Principal) -> bool:
    """One indexed query: the session still exists and its account is active (every revocation path deletes the session)."""
    try:
        return UserSession.objects.filter(pk=principal.session_id, user_id=principal.id, user__is_active=True).exists()
    except (ValueError, DjangoValidationError):  # a malformed id inside a validly signed ticket
        return False


def device_key_create(*, name: str, scope: str) -> tuple[DeviceKey, str]:
    plaintext, prefix, key_hash = new_device_key()
    device = DeviceKey.objects.create(name=name, scope=scope, key_prefix=prefix, key_hash=key_hash)
    return device, plaintext  # the plaintext is shown once and never stored


# ------------------------------------------------------------------------------------------- administration
def _must_not_be_self(actor: Principal, user_id: int) -> None:
    if user_id == actor.id:
        raise Conflict(
            "You cannot do this to your own account here. Ask another administrator (own password: /api/auth/password, "
            "own sign-out: /api/auth/logout).",
            code="CANNOT_MODIFY_SELF",
        )


def user_create(*, actor: Principal, email: str, password: str, role: str, correlation_id: str | None = None) -> User:
    _validate_new_password(password)
    try:
        with transaction.atomic():
            user = User.objects.create_user(email=email, password=password, role=role)
            admin_action_record(
                actor=actor,
                action=AdminAction.USER_CREATED,
                target_type=AdminTarget.USER,
                target_id=user.pk,
                target_label=user.email,
                detail={"role": role},
                correlation_id=correlation_id,
            )
    except IntegrityError:
        raise ValidationFailed(fields={"email": ["An account with this email already exists."]}) from None
    except DjangoValidationError as exc:  # model validation runs the unique constraint first
        if "uniq_user_email_lower" in str(exc):
            raise ValidationFailed(fields={"email": ["An account with this email already exists."]}) from None
        raise ValidationFailed(fields=exc.message_dict) from None
    logger.info("user_created", extra={"user": user.pk, "role": role, "by": actor.id})
    return user


def user_update(
    *,
    actor: Principal,
    user_id: int,
    role: str | None,
    is_active: bool | None,
    password: str | None,
    correlation_id: str | None = None,
) -> User:
    """ADMIN edit. Anything that changes what a person may do ends their sessions at once (token_version rotates).
    An administrator cannot lock themselves out: their own role and status are not editable here."""
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        raise NotFound("User not found.")
    if role is not None or is_active is not None or password is not None:
        _must_not_be_self(actor, user.pk)
    changes: dict = {}
    if role is not None and role != user.role:
        changes["role"] = {"from": user.role, "to": role}
        user.role = role
    if is_active is not None and is_active != user.is_active:
        changes["is_active"] = {"from": user.is_active, "to": is_active}
        user.is_active = is_active
    if password is not None:
        _validate_new_password(password, user)
        user.set_password(password)
        changes["password"] = "reset"  # the fact, never the value
    if changes:
        with transaction.atomic():
            user.save(update_fields=[*changes, "updated_at"])
            user_sign_out_everywhere(user_id=user.pk)
            admin_action_record(
                actor=actor,
                action=AdminAction.USER_UPDATED,
                target_type=AdminTarget.USER,
                target_id=user.pk,
                target_label=user.email,
                detail={"changes": changes},
                correlation_id=correlation_id,
            )
        logger.info("user_updated", extra={"user": user.pk, "by": actor.id, "changed": sorted(changes)})
        user.refresh_from_db()
    return user


def user_sign_out(*, actor: Principal, user_id: int, correlation_id: str | None = None) -> int:
    """ADMIN ends every sign-in of one person (a lost laptop, a shared password, a suspicion). The account stays usable.
    Returns how many devices were signed out."""
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        raise NotFound("User not found.")
    _must_not_be_self(actor, user.pk)
    with transaction.atomic():
        ended = UserSession.objects.filter(user_id=user.pk).count()
        user_sign_out_everywhere(user_id=user.pk)
        admin_action_record(
            actor=actor,
            action=AdminAction.USER_SIGNED_OUT,
            target_type=AdminTarget.USER,
            target_id=user.pk,
            target_label=user.email,
            detail={"sessions_ended": ended},
            correlation_id=correlation_id,
        )
    logger.info("user_signed_out", extra={"user": user.pk, "by": actor.id, "sessions": ended})
    return ended


def device_create(
    *, actor: Principal, name: str, scope: str, correlation_id: str | None = None
) -> tuple[DeviceKey, str]:
    with transaction.atomic():
        device, plaintext = device_key_create(name=name, scope=scope)
        admin_action_record(
            actor=actor,
            action=AdminAction.DEVICE_CREATED,
            target_type=AdminTarget.DEVICE,
            target_id=device.pk,
            target_label=device.name,
            detail={"scope": scope},
            correlation_id=correlation_id,
        )
    logger.info("device_created", extra={"device": device.pk, "scope": scope, "by": actor.id})
    return device, plaintext


def device_update(
    *, actor: Principal, device_id: int, name: str | None, is_active: bool | None, correlation_id: str | None = None
) -> DeviceKey:
    device = DeviceKey.objects.filter(pk=device_id).first()
    if device is None:
        raise NotFound("Device not found.")
    changes: dict = {}
    if name is not None and name != device.name:
        changes["name"] = {"from": device.name, "to": name}
        device.name = name
    if is_active is not None and is_active != device.is_active:
        changes["is_active"] = {"from": device.is_active, "to": is_active}
        device.is_active = is_active
    if changes:
        with transaction.atomic():
            device.save(update_fields=[*changes, "updated_at"])
            admin_action_record(
                actor=actor,
                action=AdminAction.DEVICE_UPDATED,
                target_type=AdminTarget.DEVICE,
                target_id=device.pk,
                target_label=device.name,
                detail={"changes": changes},
                correlation_id=correlation_id,
            )
        logger.info("device_updated", extra={"device": device.pk, "by": actor.id, "changed": sorted(changes)})
    return device


def device_key_rotate(*, actor: Principal, device_id: int, correlation_id: str | None = None) -> tuple[DeviceKey, str]:
    """Replace a device's key in place (it leaked, or a person who knew it left). The old key stops working at once; the
    device keeps its name, scope and history. The new key is returned once and only its hash is stored."""
    plaintext, prefix, key_hash = new_device_key()
    with transaction.atomic():
        device = DeviceKey.objects.select_for_update().filter(pk=device_id).first()
        if device is None:
            raise NotFound("Device not found.")
        device.key_prefix, device.key_hash = prefix, key_hash
        device.save(update_fields=["key_prefix", "key_hash", "updated_at"])
        admin_action_record(
            actor=actor,
            action=AdminAction.DEVICE_KEY_ROTATED,
            target_type=AdminTarget.DEVICE,
            target_id=device.pk,
            target_label=device.name,
            correlation_id=correlation_id,
        )
    logger.info("device_key_rotated", extra={"device": device.pk, "by": actor.id})
    return device, plaintext
