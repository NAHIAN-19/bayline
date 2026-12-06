"""Auth business logic: login, refresh rotation, logout, WebSocket tickets, device keys. Services never see `request`."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.hashers import check_password, make_password
from django.core import signing
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from app.shared.exceptions import Unauthenticated
from app.shared.permissions import ROLE_RANK, Principal

from .authentication import new_device_key
from .models import DeviceKey, User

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


def _issue(user: User) -> IssuedTokens:
    refresh = RefreshToken.for_user(user)
    refresh["role"] = user.role  # the only custom claim: no email, no PII in tokens
    access = refresh.access_token
    return IssuedTokens(str(access), str(refresh), int(api_settings.ACCESS_TOKEN_LIFETIME.total_seconds()), user)


def tokens_login(*, email: str, password: str) -> IssuedTokens:
    return _issue(user_authenticate(email=email, password=password))


def tokens_refresh(*, refresh_token: str) -> IssuedTokens:
    """One-time-use rotation: the presented refresh token is blacklisted; reuse is rejected. The user is re-read from the
    database, so a deactivated account or a changed role takes effect here."""
    try:
        old = RefreshToken(refresh_token)  # verifies signature, alg, iss, aud, expiry, blacklist
        user = User.objects.filter(pk=old[api_settings.USER_ID_CLAIM], is_active=True).first()
        if user is None:
            raise TokenError("unknown or inactive user")
        old.blacklist()
    except TokenError:
        raise Unauthenticated("Session expired. Sign in again.", code="SESSION_EXPIRED") from None
    return _issue(user)


def tokens_revoke(*, refresh_token: str | None) -> None:
    if not refresh_token:
        return
    try:
        RefreshToken(refresh_token).blacklist()
    except TokenError:
        pass  # already revoked or expired: the outcome the caller wants


def ws_ticket_issue(principal: Principal) -> str:
    return signing.dumps({"u": principal.id, "r": principal.role}, salt=WS_TICKET_SALT)


def ws_ticket_verify(ticket: str) -> Principal | None:
    try:
        data = signing.loads(ticket, salt=WS_TICKET_SALT, max_age=WS_TICKET_MAX_AGE)
    except signing.BadSignature:
        return None
    if data.get("r") not in ROLE_RANK or not isinstance(data.get("u"), int):
        return None
    return Principal("user", data["u"], role=data["r"])


def device_key_create(*, name: str, scope: str) -> tuple[DeviceKey, str]:
    plaintext, prefix, key_hash = new_device_key()
    device = DeviceKey.objects.create(name=name, scope=scope, key_prefix=prefix, key_hash=key_hash)
    return device, plaintext  # the plaintext is shown once and never stored
