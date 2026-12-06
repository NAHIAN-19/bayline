"""Two ways in: a short-lived stateless JWT (humans) or a hashed device API key (machines)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework import authentication, exceptions
from rest_framework_simplejwt.authentication import JWTStatelessUserAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken

from app.shared.permissions import ROLE_RANK, Principal

DEVICE_PREFIX = "bl_"
_PREFIX_LEN = 8


class BaylineJWTAuthentication(JWTStatelessUserAuthentication):
    """Verified statelessly (no DB hit on hot paths). Algorithm, issuer and audience are pinned in SIMPLE_JWT.

    A deactivated user keeps working until the access token expires (<= 10 min); refresh re-checks the database (ADR-007).
    """

    def authenticate(self, request):
        result = super().authenticate(request)  # returns None for any scheme other than Bearer (e.g. Device)
        if result is None:
            return None
        user, token = result
        if token.get("role") not in ROLE_RANK or token.get("token_type") != "access":
            raise InvalidToken("Token has no valid role.")
        return user, token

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
            "description": "Access token (10 min) from `POST /api/auth/login`. Roles: VIEWER < OPERATOR < ADMIN.",
        }


@dataclass(frozen=True)
class DevicePrincipal:
    """What `request.user` is for a machine caller."""

    principal: Principal
    is_authenticated: bool = True
    is_active: bool = True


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
