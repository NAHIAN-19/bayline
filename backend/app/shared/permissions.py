"""Who is calling, and may they? Roles VIEWER < OPERATOR < ADMIN; device keys carry a scope (docs/07)."""

from __future__ import annotations

from dataclasses import dataclass

from rest_framework.permissions import BasePermission

ROLE_RANK = {"VIEWER": 1, "OPERATOR": 2, "ADMIN": 3}


@dataclass(frozen=True)
class Principal:
    kind: str  # "user" | "device"
    id: int
    role: str | None = None
    scope: str | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"

    @property
    def actor_type(self) -> str:
        return "OPERATOR" if self.kind == "user" else "DEVICE"


def principal_of(request) -> Principal | None:
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    direct = getattr(user, "principal", None)
    if direct is not None:
        return direct
    role = user.token.get("role") if hasattr(user, "token") else None
    return Principal("user", int(user.id), role=role) if role in ROLE_RANK else None


class AccessPermission(BasePermission):
    """Subclassed per endpoint by `access()`. A user needs at least `role`; a device needs exactly `device_scope`."""

    role: str | None = None
    device_scope: str | None = None
    message = "You do not have permission to do this."

    def has_permission(self, request, view):
        principal = principal_of(request)
        if principal is None:
            return False
        if principal.kind == "user":
            return self.role is not None and ROLE_RANK.get(principal.role, 0) >= ROLE_RANK[self.role]
        return self.device_scope is not None and principal.scope == self.device_scope


def access(role: str | None, device_scope: str | None = None) -> type[AccessPermission]:
    return type("Access", (AccessPermission,), {"role": role, "device_scope": device_scope})
