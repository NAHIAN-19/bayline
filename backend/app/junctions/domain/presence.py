"""Sensor-ghost policy (ADR-017): when may a vehicle that has been "present" for a long time be written off?

Pure: the caller passes `now` and the facts. The answer is a cutoff time (vehicles that arrived before it are ghosts) or None
(nobody is a ghost right now). Being wrong in the generous direction costs a few unneeded greens; being wrong the other way
silently erases a real queue, so every doubt resolves to "keep them".
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .types import Mode


def expiry_cutoff(
    now: datetime,
    *,
    mode: Mode,
    mode_since: datetime | None,
    max_seconds: int,
    hold_until: datetime | None,
) -> datetime | None:
    # 0 turns the fallback off for this junction.
    if max_seconds <= 0:
        return None
    # Only normal automatic operation serves queues. In MANUAL/EMERGENCY/DEGRADED/FAIL_SAFE vehicles wait through no fault of
    # their sensors (a controller outage, an incident), so the clock does not run.
    if mode is not Mode.AUTOMATIC:
        return None
    # An operator who knows the detectors are right (accident, roadworks) can pause the sweep for a while.
    if hold_until is not None and now < hold_until:
        return None
    cutoff = now - timedelta(seconds=max_seconds)
    # After a stop (return to AUTOMATIC, or a hold ending) everyone gets a fresh window instead of being written off at once.
    restarted = max((t for t in (mode_since, hold_until) if t is not None), default=None)
    if restarted is not None and restarted > cutoff:
        return None
    return cutoff
