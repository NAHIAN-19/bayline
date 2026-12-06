"""The controller port (ISP): the one thing the engine's services need from a signal controller."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class DispatchedCommand:
    command_id: int
    junction_id: str
    desired_phase: str
    desired_group: str | None
    desired_signals: Mapping[str, str]
    ack_deadline: datetime
    controller_mode: str  # AUTO | MANUAL (simulation only)
    ack_latency_ms: int  # simulation only


class ControllerPort(Protocol):
    def dispatch(self, command: DispatchedCommand) -> None:
        """Send the command. Called only AFTER the database commit (outbox, ADR-005). Must be idempotent by command_id and
        must not raise into the request: failures surface as a missing ACK, which the engine already handles."""
        ...
