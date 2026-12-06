from datetime import UTC, datetime, timedelta

import pytest

from app.junctions.domain.types import JunctionConfig, PhaseGroup

T0 = datetime(2026, 12, 7, 4, 0, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


@pytest.fixture
def cfg() -> JunctionConfig:
    return JunctionConfig(
        groups=(PhaseGroup("NS", ("N", "S")), PhaseGroup("EW", ("E", "W"))),
    )


@pytest.fixture
def cfg3() -> JunctionConfig:
    """A non-standard topology: proves nothing hardcodes N/S/E/W or two groups."""
    return JunctionConfig(
        groups=(
            PhaseGroup("A", ("NORTH",)),
            PhaseGroup("B", ("EAST", "WEST")),
            PhaseGroup("C", ("RAMP",)),
        ),
    )


# ---------------------------------------------------------------------------------------------
# Plant: plays the role of "services + controller" around the pure engine, so tests read like scenarios.
# It binds command ids (the DB would), records effects, and can auto-run a well-behaved controller.
# ---------------------------------------------------------------------------------------------
from app.junctions.domain.scoring import build_queues  # noqa: E402
from app.junctions.domain.state_machine import (  # noqa: E402
    Ack,
    Command,
    bind_command_id,
    initial_state,
    on_ack,
    on_command,
    on_recover,
    on_telemetry,
    on_tick,
)
from app.junctions.domain.types import (  # noqa: E402
    AckResult,
    CommandType,
    QueueRow,
    RecordAudit,
    SendControllerCommand,
)


class Plant:
    def __init__(self, cfg, start=0.0):
        self.cfg = cfg
        self.state = initial_state(cfg, at(start))
        self.queues = build_queues(cfg, [])
        self.seq = 0
        self.sent: list[tuple[int, SendControllerCommand]] = []
        self.audit: list[str] = []
        self.effects: list = []
        self.history: list = [self.state]

    # -- environment --
    def queue(self, *items):
        """items: (direction, VehicleType, count, oldest_arrival_seconds)"""
        self.queues = build_queues(
            self.cfg, [QueueRow(direction=d, vehicle_type=t, count=n, oldest_arrival=at(a)) for d, t, n, a in items]
        )

    # -- plumbing --
    def _apply(self, result):
        state = result.state
        self.effects = list(result.effects)
        for e in result.effects:
            if isinstance(e, SendControllerCommand):
                self.seq += 1
                state = bind_command_id(state, self.seq)
                self.sent.append((self.seq, e))
            elif isinstance(e, RecordAudit):
                self.audit.append(str(e.event_type))
        self.state = state
        self.history.append(state)
        return result

    @property
    def pending_id(self):
        return self.state.pending_command.command_id if self.state.pending_command else None

    # -- inputs --
    def tick(self, t):
        return self._apply(on_tick(self.state, self.cfg, self.queues, at(t)))

    def telemetry(self, t, emergency_arrival=None):
        return self._apply(on_telemetry(self.state, self.cfg, self.queues, at(t), emergency_arrival=emergency_arrival))

    def command(self, t, type_, direction=None, ttl=None):
        return self._apply(on_command(self.state, self.cfg, self.queues, Command(type_, direction, ttl), at(t)))

    def manual(self, t, direction, ttl=None):
        return self.command(t, CommandType.MANUAL_GREEN_REQUEST, direction, ttl)

    def ack(self, t, result=AckResult.ACK, reported=None, command_id=None):
        cid = self.pending_id if command_id is None else command_id
        return self._apply(on_ack(self.state, self.cfg, self.queues, Ack(cid, result, reported), at(t)))

    def recover(self, t):
        return self._apply(on_recover(self.state, self.cfg, at(t)))

    # -- scenarios --
    def bring_up(self):
        """Initial ALL_RED -> first GREEN confirmed. Ends at t=2.3 with the first group GREEN."""
        self.tick(2)
        self.ack(2.3)
        return self

    def run(self, until, latency=0.3, limit=2000):
        """Drive a well-behaved controller: ACK `latency` after each command, tick whenever a wakeup is due."""
        for _ in range(limit):
            st = self.state
            ack_at = (st.pending_command.issued_at + timedelta(seconds=latency)) if st.pending_command else None
            wake = st.next_wakeup_at
            nxt = min([x for x in (ack_at, wake) if x is not None], default=None)
            if nxt is None or (nxt - T0).total_seconds() > until:
                return self
            t = (nxt - T0).total_seconds()
            if ack_at is not None and nxt == ack_at and (wake is None or ack_at <= wake):
                self.ack(t)
            else:
                self.tick(t)
        raise AssertionError("run() did not settle: possible busy loop")

    def desired_phases(self):
        out = []
        for s in self.history:
            key = (s.phase, s.active_group)
            if not out or out[-1] != key:
                out.append(key)
        return out


@pytest.fixture
def plant(cfg):
    return Plant(cfg)
