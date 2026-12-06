"""Property test (ADR-014): random interleavings never break the hard safety invariants.

Asserted after EVERY step, whatever the sequence of telemetry / commands / acks / ticks / crashes:
  I1  desired signals never contain two conflicting greens
  I2  a GREEN is only entered from ALL_RED; never GREEN -> GREEN; phases move along the legal edges
      (the single exception is the deliberate jump to the safe ALL_RED while DEGRADED / FAIL_SAFE)
  I5  queue counts equal the number of present vehicles (so never negative)
  I6  clearance durations are honoured: no GREEN before all_red_seconds since the confirmed ALL_RED, no ALL_RED
      before yellow_seconds since the confirmed YELLOW, however large the time jump
"""

from datetime import timedelta

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from app.junctions.domain.errors import DomainRejection
from app.junctions.domain.invariants import has_conflicting_greens
from app.junctions.domain.scoring import build_queues
from app.junctions.domain.telemetry import apply_vehicle_event
from app.junctions.domain.topology import all_directions
from app.junctions.domain.types import (
    AckResult,
    CommandType,
    EventKind,
    JunctionConfig,
    Mode,
    Phase,
    PhaseGroup,
    QueueRow,
    SendControllerCommand,
    Signal,
    TelemetryOutcome,
    VehicleType,
)

from .conftest import T0, Plant, at

pytestmark = pytest.mark.domain

CONFIGS = [
    JunctionConfig(groups=(PhaseGroup("NS", ("N", "S")), PhaseGroup("EW", ("E", "W")))),
    JunctionConfig(groups=(PhaseGroup("A", ("NORTH",)), PhaseGroup("B", ("EAST", "WEST")), PhaseGroup("C", ("RAMP",)))),
]
FAULTY_ACKS = [AckResult.ACK, AckResult.ACK, AckResult.ACK, AckResult.NACK, AckResult.OFFLINE]
LEGAL = {(Phase.GREEN, Phase.YELLOW), (Phase.YELLOW, Phase.ALL_RED), (Phase.ALL_RED, Phase.GREEN)}


class JunctionMachine(RuleBasedStateMachine):
    @initialize(cfg_index=st.integers(0, len(CONFIGS) - 1))
    def start(self, cfg_index):
        self.cfg = CONFIGS[cfg_index]
        self.plant = Plant(self.cfg)
        self.dirs = all_directions(self.cfg)
        self.tracks = {}
        self.t = 0.0
        self.sent_total = 0

    # ---- helpers
    def _advance(self, dt):
        self.t += dt
        return self.t

    def _requeue(self):
        counts = {}
        for track in self.tracks.values():
            if track.present:
                key = (track.direction, track.vehicle_type)
                n, oldest = counts.get(key, (0, track.arrived_at))
                counts[key] = (n + 1, min(oldest, track.arrived_at))
        self.plant.queues = build_queues(
            self.cfg, [QueueRow(d, vt, n, oldest) for (d, vt), (n, oldest) in counts.items()]
        )

    def _checked(self, call):
        prev = self.plant.state
        now = at(self.t)
        try:
            result = call()
        except DomainRejection:
            return None
        self._verify_step(prev, self.plant.state, now, result)
        return result

    def _verify_step(self, prev, cur, now, result):
        cfg = self.cfg
        assert not has_conflicting_greens(cfg, cur.desired_signals), "I1: conflicting desired greens"
        for e in result.effects:
            if isinstance(e, SendControllerCommand):
                assert not has_conflicting_greens(cfg, e.desired_signals)
        if cur.phase != prev.phase:
            degraded_jump = cur.phase is Phase.ALL_RED and cur.mode in (Mode.DEGRADED, Mode.FAIL_SAFE)
            assert (prev.phase, cur.phase) in LEGAL or degraded_jump, f"I2: illegal edge {prev.phase}->{cur.phase}"
            if cur.phase is Phase.GREEN:
                assert prev.phase is Phase.ALL_RED, "I2: GREEN entered from somewhere other than ALL_RED"
                assert prev.pending_command is None
                assert now - prev.phase_started_at >= timedelta(seconds=cfg.all_red_seconds), "I6: ALL_RED cut short"
            if prev.phase is Phase.YELLOW and cur.phase is Phase.ALL_RED and not degraded_jump:
                assert now - prev.phase_started_at >= timedelta(seconds=cfg.yellow_seconds), "I6: YELLOW cut short"
        elif prev.phase is Phase.GREEN and cur.phase is Phase.GREEN:
            assert cur.active_group == prev.active_group, "I2: GREEN -> GREEN"
        if cur.mode is Mode.FAIL_SAFE:
            assert all(v is Signal.RED for v in cur.desired_signals.values())
        sends = [e for e in result.effects if isinstance(e, SendControllerCommand)]
        assert len(sends) <= 1

    # ---- environment rules
    @rule(dt=st.integers(0, 400))
    def tick(self, dt):
        t = self._advance(dt / 10)
        self._checked(lambda: self.plant.tick(t))

    @rule(jitter=st.integers(0, 3))
    def tick_when_the_engine_asked_to_wake(self, jitter):
        """What the real ticker does: tick at next_wakeup_at. This is what exposes a clearance cut short by a bug."""
        wake = self.plant.state.next_wakeup_at
        if wake is None:
            return
        t = max(self.t, (wake - T0).total_seconds()) + jitter / 10
        self.t = t
        self._checked(lambda: self.plant.tick(t))

    @rule(dt=st.integers(0, 600), jump=st.sampled_from([0, 0, 0, 3600]))
    def tick_after_a_long_pause(self, dt, jump):
        t = self._advance(dt / 10 + jump)
        self._checked(lambda: self.plant.tick(t))

    @rule(
        dt=st.integers(0, 50),
        vehicle=st.integers(0, 4),
        direction=st.integers(0, 7),
        kind=st.sampled_from(list(EventKind)),
        vtype=st.sampled_from(list(VehicleType)),
        seq=st.integers(0, 12),
    )
    def telemetry(self, dt, vehicle, direction, kind, vtype, seq):
        t = self._advance(dt / 10)
        d = self.dirs[direction % len(self.dirs)]
        track, outcome = apply_vehicle_event(
            self.tracks.get(vehicle), kind=kind, direction=d, vehicle_type=vtype, seq=seq, now=at(t)
        )
        self.tracks[vehicle] = track
        self._requeue()
        arrival = (
            d
            if (
                outcome is TelemetryOutcome.APPLIED
                and kind is EventKind.VEHICLE_ARRIVED
                and track.vehicle_type is VehicleType.EMERGENCY
            )
            else None
        )
        self._checked(lambda: self.plant.telemetry(t, emergency_arrival=arrival))

    @rule(
        dt=st.integers(0, 50),
        direction=st.integers(0, 7),
        ttl=st.integers(10, 600),
        kind=st.sampled_from(list(CommandType)),
    )
    def command(self, dt, direction, ttl, kind):
        t = self._advance(dt / 10)
        d = self.dirs[direction % len(self.dirs)]
        self._checked(lambda: self.plant.command(t, kind, d if kind is CommandType.MANUAL_GREEN_REQUEST else None, ttl))

    @rule(dt=st.integers(0, 50), result=st.sampled_from(FAULTY_ACKS))
    def controller_ack(self, dt, result):
        t = self._advance(dt / 10)
        self._checked(lambda: self.plant.ack(t, result))

    @rule(dt=st.integers(0, 10))
    def healthy_controller_ack(self, dt):
        """Most real acks are fine; this keeps the happy path (full clearance cycles) deeply explored."""
        t = self._advance(dt / 10)
        self._checked(lambda: self.plant.ack(t))

    @rule(
        dt=st.integers(0, 50),
        pick=st.integers(0, 7),
        result=st.sampled_from(list(AckResult)),
        garbage=st.booleans(),
        data=st.data(),
    )
    def hostile_ack(self, dt, pick, result, garbage, data):
        """Wrong ids, replays, and reported signals that diverge or even conflict."""
        t = self._advance(dt / 10)
        reported = None
        if garbage:
            reported = {d: data.draw(st.sampled_from(list(Signal))) for d in self.dirs}
        cid = max(0, self.plant.seq - pick)
        before = self.plant.state
        known = {c.command_id for c in (before.pending_command, before.timed_out_command) if c is not None}
        res = self._checked(lambda: self.plant.ack(t, result, reported, command_id=cid))
        if cid not in known:
            assert res.effects == () and self.plant.state == before, "an unrelated ack changed the state"

    @rule(dt=st.integers(0, 50))
    def crash_and_recover(self, dt):
        t = self._advance(dt / 10)
        self._checked(lambda: self.plant.recover(t))

    # ---- global invariants
    @invariant()
    def queue_counts_equal_present_vehicles(self):
        if not hasattr(self, "plant"):
            return
        for d in self.dirs:
            present = sum(1 for t in self.tracks.values() if t.present and t.direction == d)
            assert self.plant.queues[d].count == present >= 0

    @invariant()
    def at_most_one_pending_command_and_desired_is_derived(self):
        if not hasattr(self, "plant"):
            return
        s = self.plant.state
        assert not has_conflicting_greens(self.cfg, s.desired_signals)
        if s.pending_command is not None:
            assert s.pending_command.command_id is not None


TestJunctionInvariants = JunctionMachine.TestCase
TestJunctionInvariants.settings = settings(max_examples=150, stateful_step_count=60, deadline=None)
