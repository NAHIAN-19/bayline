"""Per-scope token-bucket rate limits keyed by principal (user id / device key id), else client address. In process (docs/06)."""

from __future__ import annotations

import hashlib
import threading
import time

from django.conf import settings
from django.core.cache import cache
from rest_framework.throttling import BaseThrottle

from .permissions import principal_of
from .ratelimit import bucket_params, take


def client_ip(request) -> str:
    """The address as seen by the outermost TRUSTED proxy. X-Forwarded-For entries to its left can be forged by the client."""
    remote = request.META.get("REMOTE_ADDR", "unknown")
    trusted = settings.TRUSTED_PROXY_COUNT
    if trusted <= 0:
        return remote
    chain = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    return chain[-trusted] if len(chain) >= trusted else remote


class ScopedThrottle(BaseThrottle):
    """Token bucket per (scope, caller). The caller is the user or device key; anonymous endpoints use the client address.

    The bucket is read, spent and written under one process lock, so concurrent requests cannot both spend the same token."""

    BUCKETS: dict | None = None  # tests may override; defaults to settings.THROTTLE_BUCKETS
    fixed_scope: str | None = None  # a throttle that always spends from one named bucket, whatever the view says
    _lock = threading.Lock()

    def __init__(self):
        self._wait = 0

    def identity(self, request) -> str:
        principal = principal_of(request)
        return principal.key if principal else f"ip:{client_ip(request)}"

    def allow_request(self, request, view):
        scope = self.fixed_scope or getattr(view, "throttle_scope", None)
        if not scope:
            return True
        per_minute, burst = (self.BUCKETS or settings.THROTTLE_BUCKETS)[scope]
        capacity, refill = bucket_params(per_minute=per_minute, burst=burst, workers=settings.WEB_CONCURRENCY)
        digest = hashlib.sha256(self.identity(request).encode()).hexdigest()[:32]
        key = f"tb:{scope}:{digest}"
        now = time.time()
        with self._lock:
            tokens, last = cache.get(key) or (None, now)
            allowed, tokens, stored_at, self._wait = take(
                tokens, last, now=now, capacity=capacity, refill_per_second=refill
            )
            cache.set(key, (tokens, stored_at), timeout=int(capacity / refill) + 60)
        return allowed

    def wait(self):
        return self._wait or None


class LoginThrottle(ScopedThrottle):
    """5/min per IP + email: slows guessing against one account and protects the server from hashing DoS."""

    def identity(self, request) -> str:
        email = request.data.get("email", "") if hasattr(request.data, "get") else ""
        return f"{client_ip(request)}|{str(email).strip().lower()[:254]}"


class LoginAccountThrottle(ScopedThrottle):
    """15/min per ACCOUNT, whatever the address. The per-address bucket above is only as good as `client_ip`: a caller who reaches
    the origin directly can choose their own address when TRUSTED_PROXY_COUNT counts a proxy they bypass. This one is looser (an
    honest user never meets it) and exists so guessing at one account, and the Argon2 work it costs, stays bounded either way."""

    fixed_scope = "login_account"

    def identity(self, request) -> str:
        email = request.data.get("email", "") if hasattr(request.data, "get") else ""
        email = str(email).strip().lower()[:254]
        return f"account|{email}" if email else f"ip:{client_ip(request)}"
