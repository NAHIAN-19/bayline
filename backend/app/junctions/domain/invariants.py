"""Hard safety invariants (docs/04: I1, I2). Enforced on every produced state and every reported actual state."""

from __future__ import annotations

from .errors import InvariantViolation
from .types import JunctionConfig, Phase, Signal, Signals

_LEGAL_EDGES = {
    (Phase.GREEN, Phase.YELLOW),
    (Phase.YELLOW, Phase.ALL_RED),
    (Phase.ALL_RED, Phase.GREEN),
}


def has_conflicting_greens(config: JunctionConfig, signals: Signals) -> bool:
    """True when directions of two different phase groups are GREEN at the same time (I1)."""
    green_groups = 0
    for group in config.groups:
        if any(signals.get(d) == Signal.GREEN for d in group.directions):
            green_groups += 1
    return green_groups > 1


def assert_no_conflicting_greens(config: JunctionConfig, signals: Signals) -> None:
    if has_conflicting_greens(config, signals):
        raise InvariantViolation(f"conflicting greens: {dict(signals)}")


def assert_legal_edge(src: Phase, dst: Phase) -> None:
    """I2: GREEN -> YELLOW -> ALL_RED -> GREEN only. No GREEN -> GREEN, no skipped step."""
    if (src, dst) not in _LEGAL_EDGES:
        raise InvariantViolation(f"illegal phase transition {src} -> {dst}")
