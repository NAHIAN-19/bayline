"""Two ways in: a short-lived JWT tied to a database session (humans) or a hashed device API key (machines)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework import authentication, exceptions
from rest_framework_simplejwt.authentication import JWTStatelessUserAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken

from app.shared.permissions import ROLE_RANK, Principal

from .models import UserSession

DEVICE_PREFIX = "bl_"
_PREFIX_LEN = 8


class BaylineJWTAuthentication(JWTStatelessUserAuthentication):
    """The signature, algorithm, issuer, audience and expiry are checked by SimpleJWT; then ONE indexed query proves the
    sign-in is still alive: its session exists, the account is active and `token_version` still matches. The role comes from the
    database, never from the token, so a demotion or deactivation applies on the very next request (ADR-007)."""

    def authenticate(self, request):
        result = super().authenticate(request)  # returns None for any scheme other than Bearer (e.g. Device)
        if result is None:
            return None
        _, token = result
        if token.get("token_type") != "access":
            raise InvalidToken("Not an access token.")
        sid, tv, raw_uid = token.get("sid"), token.get("tv"), token.get("user_id")
        role, uid = None, None
        if isinstance(sid, str) and isinstance(tv, str) and str(raw_uid).isdigit():
            uid = int(raw_uid)
            try:
                role = (
                    UserSession.objects.filter(pk=sid, user_id=uid, user__is_active=True, user__token_version=tv)
                    .values_list("user__role", flat=True)
                    .first()
                )
            except (ValueError, ValidationError):  # a malformed uuid in a (validly signed) token
                role = None
        if role not in ROLE_RANK:
            raise exceptions.AuthenticationFailed("Session ended. Sign in again.", code="session_revoked")
        return AuthenticatedUser(Principal("user", uid, role=role, session_id=sid)), token

    def authenticate_header(self, request):
        return 'Bearer realm="bayline"'


class BearerScheme(OpenApiAuthenticationExtension):
    target_class = "app.accounts.authentication.BaylineJWTAuthentication"
    name = "BearerAuth"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "Access token (10 min) from `POST /api/auth/login`. Checked against the database on every request, so signing "
            "out, deactivation or a role change take effect at once. Roles: VIEWER < OPERATOR < ADMIN.",
        }


@dataclass(frozen=True)
class AuthenticatedUser:
    """What `request.user` is for any authenticated caller (a signed-in person or a machine): just the Principal."""

    principal: Principal
    is_authenticated: bool = True
    is_active: bool = True


DevicePrincipal = AuthenticatedUser


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_device_key() -> tuple[str, str, str]:
    """Returns (plaintext, prefix, hash). The secret is high-entropy, so a fast hash is the right tool."""
    prefix = secrets.token_hex(_PREFIX_LEN // 2)
    secret = secrets.token_urlsafe(32)
    return f"{DEVICE_PREFIX}{prefix}_{secret}", prefix, hash_secret(secret)


class DeviceKeyAuthentication(authentication.BaseAuthentication):
    """`Authorization: Device bl_<prefix8>_<secret>`. Lookup by prefix, constant-time compare of the hash."""

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).split(None, 1)
        if len(header) != 2 or header[0] != b"Device":
            return None
        from .models import DeviceKey  # local import: models are not ready when settings load

        try:
            raw = header[1].decode("ascii")
        except UnicodeDecodeError:
            raise exceptions.AuthenticationFailed("Invalid device key.") from None
        if not raw.startswith(DEVICE_PREFIX) or len(raw) < len(DEVICE_PREFIX) + _PREFIX_LEN + 2 or len(raw) > 128:
            raise exceptions.AuthenticationFailed("Invalid device key.")
        prefix = raw[len(DEVICE_PREFIX) : len(DEVICE_PREFIX) + _PREFIX_LEN]
        secret = raw[len(DEVICE_PREFIX) + _PREFIX_LEN + 1 :]
        device = DeviceKey.objects.filter(key_prefix=prefix, is_active=True).only("id", "scope", "key_hash").first()
        expected = device.key_hash if device else "0" * 64  # same work whether or not the prefix exists
        if not hmac.compare_digest(hash_secret(secret), expected) or device is None:
            raise exceptions.AuthenticationFailed("Invalid device key.")
        return DevicePrincipal(Principal("device", device.id, scope=device.scope)), None

    def authenticate_header(self, request):
        return "Device"


class DeviceKeyScheme(OpenApiAuthenticationExtension):
    target_class = "app.accounts.authentication.DeviceKeyAuthentication"
    name = "DeviceKey"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "Machine credential. Send `Authorization: Device bl_<prefix>_<secret>`. Created by an administrator "
            "(the key is shown once). Scopes: TELEMETRY (events only) and CONTROLLER (acks only).",
        }
