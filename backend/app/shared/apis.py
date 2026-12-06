"""BaseApi: every endpoint declares authentication, role/scope, throttle scope and renderers in ONE place (hard rule 8)."""

from __future__ import annotations

from rest_framework.parsers import JSONParser
from rest_framework.views import APIView

from app.accounts.authentication import BaylineJWTAuthentication, DeviceKeyAuthentication

from .permissions import access
from .renderers import ORJSONRenderer
from .responses import APIResponse
from .throttles import ScopedThrottle


class BaseApi(APIView):
    authentication_classes = [BaylineJWTAuthentication, DeviceKeyAuthentication]
    renderer_classes = [ORJSONRenderer]
    parser_classes = [JSONParser]
    throttle_classes = [ScopedThrottle]

    required_role: str | None = "VIEWER"  # None = public endpoint
    device_scope: str | None = None  # a device key with this scope is also accepted
    throttle_scope: str = "read"

    def get_permissions(self):
        if self.required_role is None and self.device_scope is None:
            return []
        return [access(self.required_role, self.device_scope)()]

    @staticmethod
    def respond(data=None, *, message: str = "OK", status_code: int = 200, headers: dict | None = None) -> APIResponse:
        return APIResponse(data=data, message=message, status_code=status_code, headers=headers)


class PublicApi(BaseApi):
    """No credentials needed (login, refresh, health). Still throttled and still strict about input."""

    authentication_classes: list = []
    required_role = None
