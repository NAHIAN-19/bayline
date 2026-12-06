"""Domain vocabulary and data shapes. Pure data: no behavior, no framework imports (docs/04-domain-engine.md)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Mode(StrEnum):
    AUTOMATIC = "AUTOMATIC"
    MANUAL = "MANUAL"
    EMERGENCY = "EMERGENCY"
    DEGRADED = "DEGRADED"
    FAIL_SAFE = "FAIL_SAFE"


class Phase(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    ALL_RED = "ALL_RED"


class Signal(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"


class ControllerStatus(StrEnum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    UNKNOWN = "UNKNOWN"


class VehicleType(StrEnum):
    EMERGENCY = "EMERGENCY"
    TRUCK = "TRUCK"
    FORKLIFT = "FORKLIFT"
    EMPLOYEE_VEHICLE = "EMPLOYEE_VEHICLE"


class EventKind(StrEnum):
    VEHICLE_ARRIVED = "VEHICLE_ARRIVED"
    VEHICLE_CLEARED = "VEHICLE_CLEARED"


class TelemetryOutcome(StrEnum):
    APPLIED = "APPLIED"
    IGNORED_STALE = "IGNORED_STALE"
    IGNORED_REDUNDANT = "IGNORED_REDUNDANT"
    IGNORED_INCONSISTENT = "IGNORED_INCONSISTENT"


class CommandType(StrEnum):
    MANUAL_GREEN_REQUEST = "MANUAL_GREEN_REQUEST"
    RETURN_TO_AUTOMATIC = "RETURN_TO_AUTOMATIC"


class CommandOutcome(StrEnum):
    ACCEPTED = "ACCEPTED"
    NOOP = "NOOP"


class AckResult(StrEnum):
    ACK = "ACK"
    NACK = "NACK"
    OFFLINE = "OFFLINE"


class AckOutcome(StrEnum):
    CONFIRMED = "CONFIRMED"
    NACKED = "NACKED"
    OFFLINE_REPORTED = "OFFLINE_REPORTED"
    DIVERGED = "DIVERGED"
    LATE_CONFIRMED = "LATE_CONFIRMED"
    LATE_IGNORED = "LATE_IGNORED"
    NOOP = "NOOP"


class CommandStatus(StrEnum):
    PENDING = "PENDING"
    ACKED = "ACKED"
    NACKED = "NACKED"
    TIMED_OUT = "TIMED_OUT"
    SUPERSEDED = "SUPERSEDED"


class AuditEvent(StrEnum):
    VEHICLE_ARRIVED = "VEHICLE_ARRIVED"
    VEHICLE_CLEARED = "VEHICLE_CLEARED"
    VEHICLE_EVENT_IGNORED = "VEHICLE_EVENT_IGNORED"
    VEHICLE_EXPIRED = "VEHICLE_EXPIRED"
    PHASE_CHANGED = "PHASE_CHANGED"
    MODE_CHANGED = "MODE_CHANGED"
    COMMAND_ACCEPTED = "COMMAND_ACCEPTED"
    COMMAND_REJECTED = "COMMAND_REJECTED"
    CONTROLLER_COMMAND_SENT = "CONTROLLER_COMMAND_SENT"
    CONTROLLER_ACK = "CONTROLLER_ACK"
    CONTROLLER_NACK = "CONTROLLER_NACK"
    CONTROLLER_OFFLINE = "CONTROLLER_OFFLINE"
    CONTROLLER_TIMEOUT = "CONTROLLER_TIMEOUT"
    LATE_ACK = "LATE_ACK"
    DESIRED_ACTUAL_DIVERGENCE = "DESIRED_ACTUAL_DIVERGENCE"
    EMERGENCY_PREEMPT = "EMERGENCY_PREEMPT"
    EMERGENCY_DURING_FAIL_SAFE = "EMERGENCY_DURING_FAIL_SAFE"
    MANUAL_OVERRIDDEN_BY_EMERGENCY = "MANUAL_OVERRIDDEN_BY_EMERGENCY"
    MANUAL_EXPIRED = "MANUAL_EXPIRED"
    FAIL_SAFE_ENTERED = "FAIL_SAFE_ENTERED"
    RECOVERY_RESUMED = "RECOVERY_RESUMED"
    JUNCTION_CREATED = "JUNCTION_CREATED"
    JUNCTION_UPDATED = "JUNCTION_UPDATED"
    QUEUE_HOLD_SET = "QUEUE_HOLD_SET"
    QUEUE_HOLD_RELEASED = "QUEUE_HOLD_RELEASED"
    JUNCTION_OUT_OF_SERVICE = "JUNCTION_OUT_OF_SERVICE"
    JUNCTION_IN_SERVICE = "JUNCTION_IN_SERVICE"
    JUNCTION_RETIRED = "JUNCTION_RETIRED"


Signals = Mapping[str, Signal]


@dataclass(frozen=True)
class PhaseGroup:
    name: str
    directions: tuple[str, ...]


@dataclass(frozen=True)
class JunctionConfig:
    groups: tuple[PhaseGroup, ...]
    yellow_seconds: int = 5
    all_red_seconds: int = 2
    min_green_seconds: int = 5
    max_green_seconds: int = 30
    ack_timeout_seconds: int = 3
    starvation_threshold_seconds: int = 30
    max_wait_seconds: int = 60
    manual_ttl_default_seconds: int = 60
    emergency_timeout_seconds: int = 120
    max_degraded_retries: int = 2
    degraded_cooldown_seconds: int = 10
    # Sensor-failure fallback: a GREEN held this long with nothing waiting elsewhere rotates to the next group. 0 = off.
    recall_seconds: int = 120
    # Global scoring constants (docs/04): passed in from app_vars, not per-junction columns.
    weights: Mapping[VehicleType, int] = field(
        default_factory=lambda: {
            VehicleType.EMERGENCY: 1000,
            VehicleType.TRUCK: 5,
            VehicleType.FORKLIFT: 3,
            VehicleType.EMPLOYEE_VEHICLE: 1,
        }
    )
    wait_coeff: float = 0.5
    starvation_rate: float = 5.0
    hysteresis: float = 1.25


@dataclass(frozen=True)
class PendingCommand:
    """A command the controller has not yet confirmed. `command_id` is bound by the service once the outbox row exists."""

    desired_phase: Phase
    desired_group: str | None
    desired_signals: Signals
    issued_at: datetime
    ack_deadline: datetime
    command_id: int | None = None


@dataclass(frozen=True)
class JunctionState:
    mode: Mode
    phase: Phase
    active_group: str | None
    target_group: str | None
    desired_signals: Signals
    actual_signals: Signals
    controller_status: ControllerStatus
    phase_started_at: datetime
    next_wakeup_at: datetime | None = None
    manual_group: str | None = None
    manual_expires_at: datetime | None = None
    emergency_group: str | None = None
    emergency_started_at: datetime | None = None
    pending_command: PendingCommand | None = None
    timed_out_command: PendingCommand | None = None
    degraded_retries: int = 0
    degraded_reason: str | None = None
    mode_since: datetime | None = None  # when the CURRENT mode was entered (alerts say "FAIL_SAFE since ...")
    version: int = 0


@dataclass(frozen=True)
class VehicleTrack:
    last_seq: int
    present: bool
    direction: str
    vehicle_type: VehicleType
    arrived_at: datetime | None = None


@dataclass(frozen=True)
class QueueRow:
    """One row of the DB summary: present vehicles of one type in one direction."""

    direction: str
    vehicle_type: VehicleType
    count: int
    oldest_arrival: datetime


@dataclass(frozen=True)
class DirectionQueue:
    count: int = 0
    weighted: int = 0
    oldest_arrival: datetime | None = None
    emergency_count: int = 0
    emergency_oldest: datetime | None = None


QueueView = Mapping[str, DirectionQueue]


# ---- Effects: the engine returns data, services perform the side effects ----


@dataclass(frozen=True)
class SendControllerCommand:
    desired_phase: Phase
    desired_group: str | None
    desired_signals: Signals
    ack_deadline: datetime
    supersedes_command_id: int | None = None


@dataclass(frozen=True)
class RedispatchCommand:
    command_id: int


@dataclass(frozen=True)
class ResolveCommand:
    command_id: int
    status: CommandStatus


@dataclass(frozen=True)
class RecordAudit:
    event_type: AuditEvent
    direction: str | None = None
    payload: Mapping[str, object] = field(default_factory=dict)


Effect = SendControllerCommand | RedispatchCommand | ResolveCommand | RecordAudit
