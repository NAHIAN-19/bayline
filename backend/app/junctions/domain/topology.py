"""Topology is data (ADR-011): nothing here knows about N/S/E/W or the number of groups."""

from __future__ import annotations

import re

from .errors import TopologyError
from .types import JunctionConfig, Phase, PhaseGroup, Signal, Signals

MAX_GROUPS = 8
MAX_DIRECTIONS_PER_GROUP = 8
_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,7}")  # ASCII only; applied with fullmatch (a trailing newline must not pass)


def validate_topology(groups: tuple[PhaseGroup, ...]) -> None:
    if not 2 <= len(groups) <= MAX_GROUPS:
        raise TopologyError(f"a junction needs 2 to {MAX_GROUPS} phase groups")
    group_names: set[str] = set()
    directions: set[str] = set()
    for group in groups:
        if not _NAME.fullmatch(group.name):
            raise TopologyError(f"invalid group name {group.name!r}")
        if group.name in group_names:
            raise TopologyError(f"duplicate group name {group.name!r}")
        group_names.add(group.name)
        if not 1 <= len(group.directions) <= MAX_DIRECTIONS_PER_GROUP:
            raise TopologyError(f"group {group.name!r} needs 1 to {MAX_DIRECTIONS_PER_GROUP} directions")
        for direction in group.directions:
            if not _NAME.fullmatch(direction):
                raise TopologyError(f"invalid direction {direction!r}")
            if direction in directions:
                raise TopologyError(f"direction {direction!r} appears more than once")
            directions.add(direction)


def all_directions(config: JunctionConfig) -> tuple[str, ...]:
    return tuple(d for g in config.groups for d in g.directions)


def group_of(config: JunctionConfig, direction: str) -> str:
    for group in config.groups:
        if direction in group.directions:
            return group.name
    raise ValueError(f"unknown direction {direction!r}")


def group_names(config: JunctionConfig) -> tuple[str, ...]:
    return tuple(g.name for g in config.groups)


def all_red(config: JunctionConfig) -> Signals:
    return {d: Signal.RED for d in all_directions(config)}


def derive_signals(config: JunctionConfig, phase: Phase, active_group: str | None) -> Signals:
    """Signals are derived from (phase, one active group), so two conflicting greens cannot be produced (I1)."""
    if phase is Phase.ALL_RED:
        return all_red(config)
    if active_group is None:
        raise ValueError(f"phase {phase} needs an active group")
    lit = Signal.GREEN if phase is Phase.GREEN else Signal.YELLOW
    signals = dict(all_red(config))
    for group in config.groups:
        if group.name == active_group:
            for direction in group.directions:
                signals[direction] = lit
            return signals
    raise ValueError(f"unknown group {active_group!r}")
