"""Deterministic scheduling (docs/04 "Scheduling"). Pure functions of (config, queues, now): same input, same output.

Q(g) = sum of weight[type] over vehicles queued in group g
W(g) = now - oldest queued arrival in g (seconds), 0 when empty
S(g) = 0 if W(g) < starvation_threshold else starvation_rate * (W(g) - starvation_threshold)
score(g) = 0 if the queue is empty else Q(g) + wait_coeff * W(g) + S(g)
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol

from .types import DirectionQueue, JunctionConfig, PhaseGroup, QueueRow, QueueView, VehicleType


def build_queues(config: JunctionConfig, rows: Iterable[QueueRow]) -> QueueView:
    """Fold the DB summary (one row per direction and vehicle type) into a per-direction view covering every direction."""
    acc: dict[str, dict] = {
        d: {"count": 0, "weighted": 0, "oldest": None, "e_count": 0, "e_oldest": None}
        for g in config.groups
        for d in g.directions
    }
    for row in rows:
        a = acc[row.direction]
        a["count"] += row.count
        a["weighted"] += row.count * config.weights[row.vehicle_type]
        a["oldest"] = _earliest(a["oldest"], row.oldest_arrival)
        if row.vehicle_type is VehicleType.EMERGENCY:
            a["e_count"] += row.count
            a["e_oldest"] = _earliest(a["e_oldest"], row.oldest_arrival)
    return {
        d: DirectionQueue(
            count=a["count"],
            weighted=a["weighted"],
            oldest_arrival=a["oldest"],
            emergency_count=a["e_count"],
            emergency_oldest=a["e_oldest"],
        )
        for d, a in acc.items()
    }


def _earliest(a: datetime | None, b: datetime | None) -> datetime | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _group(config: JunctionConfig, name: str) -> PhaseGroup:
    return next(g for g in config.groups if g.name == name)


def group_count(config: JunctionConfig, queues: QueueView, group: str) -> int:
    return sum(queues[d].count for d in _group(config, group).directions)


def group_wait(config: JunctionConfig, queues: QueueView, group: str, now: datetime) -> float:
    oldest = None
    for d in _group(config, group).directions:
        oldest = _earliest(oldest, queues[d].oldest_arrival)
    return 0.0 if oldest is None else max(0.0, (now - oldest).total_seconds())


def group_score(config: JunctionConfig, queues: QueueView, group: str, now: datetime) -> float:
    if group_count(config, queues, group) == 0:
        return 0.0
    q = sum(queues[d].weighted for d in _group(config, group).directions)
    w = group_wait(config, queues, group, now)
    s = (
        0.0
        if w < config.starvation_threshold_seconds
        else config.starvation_rate * (w - config.starvation_threshold_seconds)
    )
    return q + config.wait_coeff * w + s


def emergency_group(config: JunctionConfig, queues: QueueView) -> str | None:
    """The group of the oldest queued EMERGENCY vehicle (first arrival wins); ties go to config order."""
    best: tuple[datetime, str] | None = None
    for g in config.groups:
        oldest = None
        for d in g.directions:
            oldest = _earliest(oldest, queues[d].emergency_oldest)
        if oldest is not None and (best is None or oldest < best[0]):
            best = (oldest, g.name)
    return None if best is None else best[1]


class SchedulingStrategy(Protocol):
    """Extension point (OCP): swap the scoring policy without touching the state machine."""

    def choose(
        self,
        config: JunctionConfig,
        queues: QueueView,
        *,
        active_group: str | None,
        green_elapsed: float,
        now: datetime,
    ) -> str | None: ...


class WeightedScoreStrategy:
    def choose(
        self,
        config: JunctionConfig,
        queues: QueueView,
        *,
        active_group: str | None,
        green_elapsed: float,
        now: datetime,
    ) -> str | None:
        """Group to switch to, or None to keep the current GREEN. `active_group=None` picks the first GREEN after ALL_RED."""
        if active_group is None:
            return self._best(config, queues, [g.name for g in config.groups], now)
        if green_elapsed < config.min_green_seconds:
            return None
        waiting = [g.name for g in config.groups if g.name != active_group and group_count(config, queues, g.name) > 0]
        if not waiting:
            return None
        starved = [g for g in waiting if group_wait(config, queues, g, now) >= config.max_wait_seconds]
        if starved:
            return self._longest_wait(config, queues, starved, now)
        if green_elapsed >= config.max_green_seconds or group_count(config, queues, active_group) == 0:
            return self._best(config, queues, waiting, now)
        best = self._best(config, queues, waiting, now)
        if group_score(config, queues, best, now) >= config.hysteresis * group_score(config, queues, active_group, now):
            return best
        return None

    @staticmethod
    def _best(config: JunctionConfig, queues: QueueView, names: list[str], now: datetime) -> str:
        # max score, then longer wait, then lower config position (max keeps the first of equals; names are in config order)
        return max(
            names,
            key=lambda g: (group_score(config, queues, g, now), group_wait(config, queues, g, now)),
        )

    @staticmethod
    def _longest_wait(config: JunctionConfig, queues: QueueView, names: list[str], now: datetime) -> str:
        return max(names, key=lambda g: group_wait(config, queues, g, now))
