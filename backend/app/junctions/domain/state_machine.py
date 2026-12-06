"""The junction state machine (docs/04-domain-engine.md). Pure: `now` is an argument, there is no I/O.

Every public function takes the current state and returns a `StepResult(state, effects, outcome)`. Services own the
lock, persistence and side effects; this module only decides. Phase changes go through `_Step._issue`, and the
clearance order GREEN -> YELLOW -> ALL_RED -> GREEN is the only path (`assert_legal_edge`), except the deliberate
jump to the safe ALL_RED when the controller misbehaves (DEGRADED / FAIL_SAFE).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from .errors import DomainRejection
from .invariants import assert_legal_edge, assert_no_conflicting_greens, has_conflicting_greens
from .scoring import SchedulingStrategy, WeightedScoreStrategy, emergency_group, group_count
from .topology import all_red, derive_signals, group_of
from .types import (
    AckOutcome,
    AckResult,
    AuditEvent,
    CommandOutcome,
    CommandStatus,
    CommandType,
    ControllerStatus,
    Effect,
    JunctionConfig,
    JunctionState,
    Mode,
    PendingCommand,
    Phase,
    QueueView,
    RecordAudit,
    RedispatchCommand,
    ResolveCommand,
    SendControllerCommand,
    Signals,
)

MANUAL_TTL_MIN_SECONDS = 10
MANUAL_TTL_MAX_SECONDS = 600
# While GREEN with vehicles waiting elsewhere, re-evaluate the scheduler this often (wait-time scores change with time).
RECHECK_SECONDS = 1.0

_DEFAULT_STRATEGY = WeightedScoreStrategy()
OUT_OF_SERVICE_REASON = "OUT_OF_SERVICE"  # the degraded_reason of a junction a person took out of service


@dataclass(frozen=True)
class Command:
    type: CommandType
    direction: str | None = None
    ttl_seconds: int | None = None


@dataclass(frozen=True)
class Ack:
    command_id: int | None
    result: AckResult
    reported_signals: Signals | None = None


@dataclass(frozen=True)
class StepResult:
    state: JunctionState
    effects: tuple[Effect, ...] = ()
    outcome: CommandOutcome | AckOutcome | None = None


# ------------------------------------------------------------------------------------------ public API
def initial_state(config: JunctionConfig, now: datetime) -> JunctionState:
    """ALL_RED is assumed (controller UNKNOWN); the first GREEN is chosen by the scheduler once the clearance elapsed."""
    red = all_red(config)
    return JunctionState(
        mode=Mode.AUTOMATIC,
        phase=Phase.ALL_RED,
        active_group=None,
        target_group=None,
        desired_signals=red,
        actual_signals=red,
        controller_status=ControllerStatus.UNKNOWN,
        phase_started_at=now,
        next_wakeup_at=now + timedelta(seconds=config.all_red_seconds),
        mode_since=now,
    )


def bind_command_id(state: JunctionState, command_id: int) -> JunctionState:
    """The service calls this after inserting the outbox row, so acks can be matched to the pending command."""
    assert state.pending_command is not None
    return replace(state, pending_command=replace(state.pending_command, command_id=command_id))


def on_tick(
    state: JunctionState,
    config: JunctionConfig,
    queues: QueueView,
    now: datetime,
    strategy: SchedulingStrategy = _DEFAULT_STRATEGY,
) -> StepResult:
    """Handle whatever is due. At most ONE phase step, so a tick after long downtime never skips a clearance step (I6)."""
    st = _Step(state, config, queues, now, strategy)
    if state.mode is not Mode.FAIL_SAFE:
        st.expire_modes()
        st.reconcile_emergency()
    st.handle_ack_timeout()
    st.progress()
    st.settle()
    return st.finish()


def on_telemetry(
    state: JunctionState,
    config: JunctionConfig,
    queues: QueueView,
    now: datetime,
    *,
    emergency_arrival: str | None = None,
    strategy: SchedulingStrategy = _DEFAULT_STRATEGY,
) -> StepResult:
    """Queues changed. `emergency_arrival` is the direction of an APPLIED EMERGENCY arrival (starts preemption, audited once)."""
    st = _Step(state, config, queues, now, strategy)
    if emergency_arrival is not None:
        st.start_emergency(emergency_arrival)
    else:
        st.reconcile_emergency()
    st.progress()
    st.settle()
    return st.finish()


def on_command(
    state: JunctionState,
    config: JunctionConfig,
    queues: QueueView,
    command: Command,
    now: datetime,
    strategy: SchedulingStrategy = _DEFAULT_STRATEGY,
) -> StepResult:
    """Operator intent. Raises DomainRejection (409 codes) when not allowed; clients never write signals (I3)."""
    st = _Step(state, config, queues, now, strategy)
    if command.type is CommandType.MANUAL_GREEN_REQUEST:
        outcome = st.manual_green(command.direction, command.ttl_seconds)
    else:
        outcome = st.return_to_automatic()
    if outcome is CommandOutcome.NOOP:
        return StepResult(state, (), CommandOutcome.NOOP)
    st.progress()
    st.settle()
    return st.finish(outcome)


def on_ack(
    state: JunctionState,
    config: JunctionConfig,
    queues: QueueView,
    ack: Ack,
    now: datetime,
    strategy: SchedulingStrategy = _DEFAULT_STRATEGY,
) -> StepResult:
    """Controller response. Confirms the ACTUAL state; a divergence, NACK, OFFLINE or timeout never counts as success."""
    st = _Step(state, config, queues, now, strategy)
    outcome = st.apply_ack(ack)
    if outcome is AckOutcome.NOOP:
        return StepResult(state, (), AckOutcome.NOOP)
    st.progress()
    st.settle()
    return st.finish(outcome)


def on_out_of_service(state: JunctionState, config: JunctionConfig, queues: QueueView, now: datetime) -> StepResult:
    """A person took the junction out of service (accident, roadworks). Same safe behaviour as FAIL_SAFE: desired is the
    all red, nothing progresses on its own, and only a human brings it back. Works from any mode; idempotent."""
    st = _Step(state, config, queues, now, _DEFAULT_STRATEGY)
    st.to_fail_safe(OUT_OF_SERVICE_REASON)
    st.settle()
    return st.finish()


def on_recover(state: JunctionState, config: JunctionConfig, now: datetime) -> StepResult:
    """Boot recovery: assume nothing about the controller. Idempotent."""
    st = _Step(state, config, {}, now, _DEFAULT_STRATEGY)
    st.recover()
    st.settle()
    return st.finish()


# --------------------------------------------------------------------------------------------- internals
class _Step:
    """One event's worth of decisions: holds the evolving state and the collected effects."""

    def __init__(self, state, config, queues, now, strategy) -> None:
        self.s: JunctionState = state
        self.cfg: JunctionConfig = config
        self.q: QueueView = queues
        self.now: datetime = now
        self.strategy: SchedulingStrategy = strategy
        self.fx: list[Effect] = []

    # ---- plumbing
    def set(self, **changes) -> None:
        self.s = replace(self.s, **changes)

    def audit(self, event: AuditEvent, direction: str | None = None, **payload) -> None:
        self.fx.append(RecordAudit(event, direction, payload))

    def finish(self, outcome=None) -> StepResult:
        assert_no_conflicting_greens(self.cfg, self.s.desired_signals)  # I1 on every produced state
        return StepResult(self.s, tuple(self.fx), outcome)

    def set_mode(self, mode: Mode, **changes) -> None:
        if mode is not self.s.mode:
            self.audit(AuditEvent.MODE_CHANGED, **{"from": str(self.s.mode), "to": str(mode)})
            changes["mode_since"] = self.now
        self.set(mode=mode, **changes)

    # ---- controller commands (desired state; the ACK confirms the actual state)
    def _issue(self, phase: Phase, group: str | None, *, target: str | None) -> None:
        signals = derive_signals(self.cfg, phase, group)
        deadline = self.now + timedelta(seconds=self.cfg.ack_timeout_seconds)
        pending = self.s.pending_command
        supersedes = pending.command_id if pending is not None else None
        if (self.s.phase, self.s.active_group) != (phase, group):
            self.audit(
                AuditEvent.PHASE_CHANGED,
                **{"from": str(self.s.phase), "to": str(phase), "group": group, "target": target},
            )
        self.fx.append(SendControllerCommand(phase, group, signals, deadline, supersedes))
        self.audit(AuditEvent.CONTROLLER_COMMAND_SENT, phase=str(phase), group=group)
        self.set(
            phase=phase,
            active_group=group,
            target_group=target,
            desired_signals=signals,
            pending_command=PendingCommand(phase, group, signals, self.now, deadline),
        )

    def _issue_safe_all_red(self) -> None:
        self._issue(Phase.ALL_RED, None, target=None)

    # ---- faults: DEGRADED self-heal and FAIL_SAFE
    def to_degraded(self, reason: str) -> None:
        s = self.s
        if s.mode is Mode.DEGRADED:
            if s.degraded_retries >= self.cfg.max_degraded_retries:
                self.to_fail_safe("RETRIES_EXHAUSTED")
                return
            self._enter_degraded(s.degraded_reason or reason, s.degraded_retries + 1)
        else:
            self._enter_degraded(reason, 0)

    def _enter_degraded(self, reason: str, retries: int) -> None:
        self.set_mode(
            Mode.DEGRADED,
            degraded_reason=reason,
            degraded_retries=retries,
            manual_group=None,
            manual_expires_at=None,
            emergency_group=None,
            emergency_started_at=None,
        )
        self._issue_safe_all_red()  # automatic progression is suspended; head for the safe state

    def to_fail_safe(self, reason: str) -> None:
        if self.s.mode is not Mode.FAIL_SAFE:
            self.set_mode(
                Mode.FAIL_SAFE,
                degraded_reason=reason,
                manual_group=None,
                manual_expires_at=None,
                emergency_group=None,
                emergency_started_at=None,
            )
            self.audit(AuditEvent.FAIL_SAFE_ENTERED, reason=reason)
        self._ensure_safe_command()

    def _ensure_safe_command(self) -> None:
        pending = self.s.pending_command
        if pending is not None and pending.desired_phase is Phase.ALL_RED:
            return  # already heading to the safe state; an ACK will confirm it
        self._issue_safe_all_red()

    # ---- timers
    def expire_modes(self) -> None:
        s = self.s
        if s.mode is Mode.MANUAL and s.manual_expires_at is not None and self.now >= s.manual_expires_at:
            self.audit(AuditEvent.MANUAL_EXPIRED, group=s.manual_group)
            self.set_mode(Mode.AUTOMATIC, manual_group=None, manual_expires_at=None)
        s = self.s
        if (
            s.mode is Mode.EMERGENCY
            and s.emergency_started_at is not None
            and self.now >= s.emergency_started_at + timedelta(seconds=self.cfg.emergency_timeout_seconds)
        ):
            self._end_emergency("TIMEOUT")

    def handle_ack_timeout(self) -> None:
        p = self.s.pending_command
        if p is None or self.now < p.ack_deadline:
            return
        assert p.command_id is not None, "pending command was never bound to an outbox id"
        self.fx.append(ResolveCommand(p.command_id, CommandStatus.TIMED_OUT))
        self.audit(AuditEvent.CONTROLLER_TIMEOUT, command_id=p.command_id)
        self.set(pending_command=None, timed_out_command=p)
        if self.s.mode is not Mode.FAIL_SAFE:
            self.to_degraded("ACK_TIMEOUT")

    # ---- the one phase step that is due (if any)
    def phase_due(self) -> datetime | None:
        s, cfg = self.s, self.cfg
        if s.pending_command is not None or s.mode is Mode.FAIL_SAFE:
            return None
        if s.mode is Mode.DEGRADED:
            red = all_red(cfg)
            if s.desired_signals == red and s.actual_signals == red:
                return s.phase_started_at + timedelta(seconds=cfg.degraded_cooldown_seconds)
            return None
        started = s.phase_started_at
        if s.phase is Phase.YELLOW:
            return started + timedelta(seconds=cfg.yellow_seconds)
        if s.phase is Phase.ALL_RED:
            return started + timedelta(seconds=cfg.all_red_seconds)
        # GREEN
        if s.mode is Mode.EMERGENCY:
            return self.now if s.emergency_group != s.active_group else None  # ignores min_green
        if s.mode is Mode.MANUAL:
            return started + timedelta(seconds=cfg.min_green_seconds) if s.manual_group != s.active_group else None
        if not self._anyone_waiting_elsewhere():
            # Idle: telemetry (not a poll) wakes us when something arrives. The only timer left is the sensor-failure
            # fallback: if detectors went silent, other groups must not wait forever behind one green.
            if cfg.recall_seconds <= 0:
                return None
            return started + timedelta(seconds=cfg.recall_seconds)
        min_at = started + timedelta(seconds=cfg.min_green_seconds)
        if self.now < min_at:
            return min_at
        if self._choose_automatic() is not None:
            return self.now
        return self.now + timedelta(seconds=RECHECK_SECONDS)

    def _anyone_waiting_elsewhere(self) -> bool:
        return any(group_count(self.cfg, self.q, g.name) > 0 for g in self.cfg.groups if g.name != self.s.active_group)

    def _choose_automatic(self) -> str | None:
        s = self.s
        elapsed = (self.now - s.phase_started_at).total_seconds()
        choice = self.strategy.choose(
            self.cfg, self.q, active_group=s.active_group, green_elapsed=elapsed, now=self.now
        )
        if choice is None and self.cfg.recall_seconds > 0 and elapsed >= self.cfg.recall_seconds:
            if not self._anyone_waiting_elsewhere():
                return self._next_group_after(s.active_group)  # fixed-time fallback, still through the full clearance
        return choice

    def _next_group_after(self, active: str | None) -> str:
        names = [g.name for g in self.cfg.groups]
        return names[(names.index(active) + 1) % len(names)] if active in names else names[0]

    def progress(self) -> None:
        due = self.phase_due()
        if due is None or due > self.now:
            return
        s = self.s
        if s.mode is Mode.DEGRADED:
            self._resume_from_degraded()
        elif s.phase is Phase.YELLOW:
            assert_legal_edge(Phase.YELLOW, Phase.ALL_RED)
            self._issue(Phase.ALL_RED, None, target=s.target_group)
        elif s.phase is Phase.ALL_RED:
            target = self._green_target()
            assert_legal_edge(Phase.ALL_RED, Phase.GREEN)
            self._issue(Phase.GREEN, target, target=None)
        else:
            target = self._yellow_target()
            if target is None:
                return
            assert_legal_edge(Phase.GREEN, Phase.YELLOW)
            self._issue(Phase.YELLOW, s.active_group, target=target)

    def _yellow_target(self) -> str | None:
        s = self.s
        if s.mode is Mode.EMERGENCY:
            return s.emergency_group
        if s.mode is Mode.MANUAL:
            return s.manual_group
        return self._choose_automatic()

    def _green_target(self) -> str:
        # target_group is the single source: emergency, manual and the scheduler all set it when YELLOW/ALL_RED begins.
        if self.s.target_group:
            return self.s.target_group
        return self.strategy.choose(self.cfg, self.q, active_group=None, green_elapsed=0, now=self.now)

    def _resume_from_degraded(self) -> None:
        self.set(degraded_reason=None, degraded_retries=0)
        queued = emergency_group(self.cfg, self.q)
        if queued is not None:  # emergencies that arrived while degraded are applied now
            self.set_mode(Mode.EMERGENCY, emergency_group=queued, emergency_started_at=self.now, target_group=queued)
            self.audit(AuditEvent.EMERGENCY_PREEMPT, group=queued, after="RECOVERY")
        else:
            self.set_mode(Mode.AUTOMATIC)

    def settle(self) -> None:
        s = self.s
        wakeups: list[datetime] = []
        if s.pending_command is not None:
            wakeups.append(s.pending_command.ack_deadline)
        if s.mode is Mode.MANUAL and s.manual_expires_at is not None:
            wakeups.append(s.manual_expires_at)
        if s.mode is Mode.EMERGENCY and s.emergency_started_at is not None:
            wakeups.append(s.emergency_started_at + timedelta(seconds=self.cfg.emergency_timeout_seconds))
        due = self.phase_due()
        if due is not None:
            wakeups.append(due)
        self.set(next_wakeup_at=min(wakeups) if wakeups else None)

    # ---- emergency
    def start_emergency(self, direction: str) -> None:
        s = self.s
        if s.mode is Mode.FAIL_SAFE:
            self.audit(AuditEvent.EMERGENCY_DURING_FAIL_SAFE, direction)
            return
        if s.mode is Mode.DEGRADED:
            return  # stays queued; applied when the junction recovers
        if s.mode is Mode.EMERGENCY:
            self.reconcile_emergency()  # first arrival wins; others are served after it clears
            return
        if s.mode is Mode.MANUAL:
            self.audit(AuditEvent.MANUAL_OVERRIDDEN_BY_EMERGENCY, group=s.manual_group)
            self.set(manual_group=None, manual_expires_at=None)
        group = emergency_group(self.cfg, self.q) or group_of(self.cfg, direction)
        in_transition = self.s.phase is not Phase.GREEN
        self.set_mode(
            Mode.EMERGENCY,
            emergency_group=group,
            emergency_started_at=self.now,
            target_group=group if in_transition else self.s.target_group,
        )
        self.audit(AuditEvent.EMERGENCY_PREEMPT, direction, group=group)

    def reconcile_emergency(self) -> None:
        s = self.s
        if s.mode is not Mode.EMERGENCY:
            return
        group = emergency_group(self.cfg, self.q)
        if group is None:
            self._end_emergency("CLEARED")
        elif group != s.emergency_group:
            self.set(emergency_group=group, target_group=group if s.phase is not Phase.GREEN else s.target_group)

    def _end_emergency(self, reason: str) -> None:
        # Manual is not restored: the operator re-issues it (docs/04).
        self.set_mode(Mode.AUTOMATIC, emergency_group=None, emergency_started_at=None)
        self.audit(AuditEvent.MODE_CHANGED, reason=reason)

    # ---- operator commands
    def manual_green(self, direction: str | None, ttl: int | None) -> CommandOutcome:
        s, cfg = self.s, self.cfg
        if s.mode in (Mode.EMERGENCY, Mode.DEGRADED, Mode.FAIL_SAFE):
            raise DomainRejection("COMMAND_NOT_ALLOWED", f"manual requests are not allowed in {s.mode}")
        if direction is None:
            raise ValueError("MANUAL_GREEN_REQUEST needs a direction")
        group = group_of(cfg, direction)  # ValueError for an unknown direction: services validate first
        ttl = cfg.manual_ttl_default_seconds if ttl is None else ttl
        if not MANUAL_TTL_MIN_SECONDS <= ttl <= MANUAL_TTL_MAX_SECONDS:
            raise ValueError(f"ttl_seconds must be {MANUAL_TTL_MIN_SECONDS}..{MANUAL_TTL_MAX_SECONDS}")
        if s.phase is not Phase.GREEN and s.target_group is not None:
            if group == s.target_group:
                return CommandOutcome.NOOP
            raise DomainRejection("TRANSITION_IN_PROGRESS", f"the junction is already clearing toward {s.target_group}")
        self.audit(AuditEvent.COMMAND_ACCEPTED, direction, type="MANUAL_GREEN_REQUEST", group=group, ttl_seconds=ttl)
        self.set_mode(
            Mode.MANUAL,
            manual_group=group,
            manual_expires_at=self.now + timedelta(seconds=ttl),
            target_group=group if s.phase is Phase.ALL_RED else s.target_group,
        )
        return CommandOutcome.ACCEPTED

    def return_to_automatic(self) -> CommandOutcome:
        s = self.s
        if s.mode is Mode.AUTOMATIC:
            return CommandOutcome.NOOP
        if s.mode in (Mode.EMERGENCY, Mode.DEGRADED):
            raise DomainRejection("COMMAND_NOT_ALLOWED", f"cannot return to automatic while {s.mode}")
        if s.mode is Mode.FAIL_SAFE:
            if s.controller_status is not ControllerStatus.ONLINE or dict(s.actual_signals) != dict(all_red(self.cfg)):
                raise DomainRejection(
                    "COMMAND_NOT_ALLOWED", "FAIL_SAFE exit needs an ONLINE controller that reports ALL_RED"
                )
            self.set_mode(Mode.AUTOMATIC, degraded_reason=None, degraded_retries=0, phase_started_at=self.now)
        else:
            self.set_mode(Mode.AUTOMATIC, manual_group=None, manual_expires_at=None)
        self.audit(AuditEvent.COMMAND_ACCEPTED, type="RETURN_TO_AUTOMATIC")
        return CommandOutcome.ACCEPTED

    # ---- controller acks
    def apply_ack(self, ack: Ack) -> AckOutcome:
        pending, timed_out = self.s.pending_command, self.s.timed_out_command
        if pending is not None and pending.command_id is not None and ack.command_id == pending.command_id:
            return self._ack_live(ack, pending)
        if timed_out is not None and ack.command_id == timed_out.command_id:
            return self._ack_late(ack, timed_out)
        return AckOutcome.NOOP  # duplicate of a resolved command, or not ours (the service answers 404 for unknown ids)

    def _ack_live(self, ack: Ack, pending: PendingCommand) -> AckOutcome:
        cid = pending.command_id
        assert cid is not None
        if ack.result is AckResult.OFFLINE:
            self.audit(AuditEvent.CONTROLLER_OFFLINE, command_id=cid)
            self.set(controller_status=ControllerStatus.OFFLINE)  # the command stays PENDING: it was not executed
            self.to_fail_safe("CONTROLLER_OFFLINE")
            return AckOutcome.OFFLINE_REPORTED
        self.set(pending_command=None)
        if ack.result is AckResult.NACK:
            self.fx.append(ResolveCommand(cid, CommandStatus.NACKED))
            self.audit(AuditEvent.CONTROLLER_NACK, command_id=cid)
            if self.s.mode is Mode.FAIL_SAFE:
                self._ensure_safe_command()
            else:
                self.to_degraded("NACK")
            return AckOutcome.NACKED
        reported = dict(ack.reported_signals) if ack.reported_signals is not None else dict(pending.desired_signals)
        self.fx.append(ResolveCommand(cid, CommandStatus.ACKED))
        if has_conflicting_greens(self.cfg, reported):
            self.audit(AuditEvent.DESIRED_ACTUAL_DIVERGENCE, command_id=cid, conflicting_greens=True)
            self.set(actual_signals=reported, controller_status=ControllerStatus.ONLINE)
            self.to_fail_safe("ACTUAL_CONFLICTING_GREENS")
            return AckOutcome.DIVERGED
        if reported != dict(pending.desired_signals):
            self.audit(AuditEvent.DESIRED_ACTUAL_DIVERGENCE, command_id=cid, conflicting_greens=False)
            self.set(actual_signals=reported, controller_status=ControllerStatus.ONLINE)
            if self.s.mode is Mode.FAIL_SAFE:
                self._ensure_safe_command()
            else:
                self.to_degraded("DIVERGENCE")
            return AckOutcome.DIVERGED
        self.audit(AuditEvent.CONTROLLER_ACK, command_id=cid)
        # Timers start HERE, at the confirmed change: a clearance interval is real, not assumed (ADR-005, I6).
        self.set(actual_signals=reported, controller_status=ControllerStatus.ONLINE, phase_started_at=self.now)
        return AckOutcome.CONFIRMED

    def _ack_late(self, ack: Ack, timed_out: PendingCommand) -> AckOutcome:
        s = self.s
        self.audit(AuditEvent.LATE_ACK, command_id=ack.command_id, result=str(ack.result))
        if ack.result is not AckResult.ACK:
            return AckOutcome.LATE_IGNORED
        reported = dict(ack.reported_signals) if ack.reported_signals is not None else dict(timed_out.desired_signals)
        matches_now = (
            s.pending_command is None
            and dict(timed_out.desired_signals) == dict(s.desired_signals)
            and reported == dict(s.desired_signals)
            and not has_conflicting_greens(self.cfg, reported)
        )
        if not matches_now:
            return AckOutcome.LATE_IGNORED  # recorded only: the world moved on
        self.set(
            actual_signals=reported,
            controller_status=ControllerStatus.ONLINE,
            phase_started_at=self.now,  # never backdated
            timed_out_command=None,
        )
        return AckOutcome.LATE_CONFIRMED

    # ---- crash recovery
    def recover(self) -> None:
        s = self.s
        self.audit(AuditEvent.RECOVERY_RESUMED, mode=str(s.mode))
        self.set(controller_status=ControllerStatus.UNKNOWN)  # the real controller state is unknown after our crash
        pending = self.s.pending_command
        if pending is not None and pending.command_id is not None and pending.desired_phase is Phase.ALL_RED:
            # Only the SAFE command is re-sent (idempotent by command_id, ADR-005). A stale GREEN/YELLOW is never
            # re-sent after a crash; entering DEGRADED below supersedes it with ALL_RED.
            self.fx.append(RedispatchCommand(pending.command_id))
        if s.mode is Mode.FAIL_SAFE:
            self._ensure_safe_command()
        elif s.mode is Mode.DEGRADED and s.degraded_reason == "RECOVERY" and pending is not None:
            return  # already recovering: running recovery twice is harmless
        else:
            self._enter_degraded("RECOVERY", 0)
