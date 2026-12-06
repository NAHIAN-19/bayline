"""Per-scope rate limits keyed by principal (user id / device key id), else client address. Counters are in-process (docs/06)."""

from __future__ import annotations

from django.conf import settings
from rest_framework.throttling import SimpleRateThrottle

from .permissions import principal_of


def client_ip(request) -> str:
    """The address as seen by the outermost TRUSTED proxy. X-Forwarded-For entries to its left can be forged by the client."""
    remote = request.META.get("REMOTE_ADDR", "unknown")
    trusted = settings.TRUSTED_PROXY_COUNT
    if trusted <= 0:
        return remote
    chain = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    return chain[-trusted] if len(chain) >= trusted else remote


class ScopedThrottle(SimpleRateThrottle):
    def __init__(self):  # the rate depends on the view's scope, so it is resolved per request
        pass

    def allow_request(self, request, view):
        self.scope = getattr(view, "throttle_scope", None)
        if not self.scope:
            return True
        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)
        return super().allow_request(request, view)

    def get_cache_key(self, request, view):
        principal = principal_of(request)
        ident = principal.key if principal else f"ip:{client_ip(request)}"
        return self.cache_format % {"scope": self.scope, "ident": ident}


class LoginThrottle(ScopedThrottle):
    """5/min per IP + email: slows guessing against one account and protects the server from hashing DoS."""

    def get_cache_key(self, request, view):
        email = request.data.get("email", "") if hasattr(request.data, "get") else ""
        email = str(email).strip().lower()[:254]
        return self.cache_format % {"scope": self.scope, "ident": f"{client_ip(request)}|{email}"}
