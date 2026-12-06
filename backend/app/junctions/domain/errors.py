"""Domain errors. Services map these to HTTP errors; the domain never knows about HTTP."""

from __future__ import annotations


class DomainRejection(Exception):
    """A request that is valid in shape but not allowed in the current state. `code` is a stable API error code."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason


class InvariantViolation(Exception):
    """A hard safety invariant was about to be (or was) broken. Never swallowed silently."""


class TopologyError(ValueError):
    """Invalid junction topology (phase groups / directions)."""
