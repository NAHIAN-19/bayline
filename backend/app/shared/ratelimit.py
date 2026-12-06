"""Token bucket maths (pure: the caller passes `now`; nothing here reads a clock or a cache).

A bucket holds up to `capacity` tokens and refills at `refill_per_second`. Each request spends one. So a client may burst up to
`capacity` requests at once, then is held to the steady rate: friendlier to a console that fires a few calls together than a
fixed window, and it has no window edge where twice the limit gets through.
"""

from __future__ import annotations

import math


def take(
    tokens: float | None, last: float, *, now: float, capacity: int, refill_per_second: float
) -> tuple[bool, float, float, int]:
    """Spend one token. Returns (allowed, tokens_left, timestamp_to_store, retry_after_seconds).

    `tokens=None` is a bucket never seen before: it starts full."""
    if tokens is None:
        tokens, last = float(capacity), now
    elapsed = max(0.0, now - last)  # a clock that steps backwards must not mint tokens
    tokens = min(float(capacity), tokens + elapsed * refill_per_second)
    stored_at = max(now, last)
    if tokens >= 1.0:
        return True, tokens - 1.0, stored_at, 0
    wait = math.ceil((1.0 - tokens) / refill_per_second)
    return False, tokens, stored_at, max(1, wait)


def bucket_params(*, per_minute: int, burst: int, workers: int = 1) -> tuple[int, float]:
    """(capacity, refill per second) for ONE worker process. Each worker keeps its own bucket, so each gets 1/workers of the
    budget; the capacity rounds up so a bucket is never smaller than one request."""
    workers = max(1, workers)
    return max(1, math.ceil(burst / workers)), per_minute / 60.0 / workers
