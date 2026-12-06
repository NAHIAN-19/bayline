"""State machine scenarios. Each test names one policy line from docs/04-domain-engine.md."""

import pytest

from app.junctions.domain.errors import DomainRejection
from app.junctions.domain.invariants import has_conflicting_greens
from app.junctions.domain.state_machine import bind_command_id, initial_state
from app.junctions.domain.types import (
    AckOutcome,
    AckResult,
    AuditEvent,
    CommandOutcome,
    CommandStatus,
    CommandType,
    ControllerStatus,
    Mode,
    Phase,
    RecordAudit,
    RedispatchCommand,
    ResolveCommand,
    SendControllerCommand,
    Signal,
    VehicleType,
)

from .conftest import Plant, at

pytestmark = pytest.mark.domain
TRUCK, EMER, EMP = VehicleType.TRUCK, VehicleType.EMERGENCY, VehicleType.EMPLOYEE_VEHICLE
RED_ALL = {"N": Signal.RED, "S": Signal.RED, "E": Signal.RED, "W": Signal.RED}
EW_GREEN = {"N": Signal.RED, "S": Signal.RED, "E": Signal.GREEN, "W": Signal.GREEN}


def sent_of(effects):
    return [e for e in effects if isinstance(e, SendControllerCommand)]


# ======================================================================================= start-up
def test_a_new_junction_starts_all_red_automatic_with_unknown_controller(cfg):
    s = initial_state(cfg, at(0))
    assert (s.mode, s.phase, s.active_group) == (Mode.AUTOMATIC, Phase.ALL_RED, None)
    assert s.desired_signals == s.actual_signals == RED_ALL
    assert s.controller_status is ControllerStatus.UNKNOWN
    assert s.next_wakeup_at == at(2)  # all_red_seconds


def test_first_green_is_the_first_configured_group_when_queues_are_empty(plant):
    r = plant.tick(2)
    assert plant.state.phase is Phase.GREEN and plant.state.active_group == "NS"
    assert len(sent_of(r.effects)) == 1


def test_a_tick_before_the_wakeup_changes_nothing(plant):
    before = plant.state
    r = plant.tick(1.9)
    assert r.state == before and r.effects == ()


def test_a_command_is_not_an_execution_desired_differs_from_actual_until_ack(plant):
    plant.tick(2)
    s = plant.state
    assert s.desired_signals["N"] is Signal.GREEN
    assert s.actual_signals == RED_ALL  # I4: nothing is assumed
    assert s.pending_command is not None and s.next_wakeup_at == s.pending_command.ack_deadline == at(5)


def test_ack_confirms_actual_and_starts_the_phase_timer_at_the_ack(plant):
    plant.tick(2)
    r = plant.ack(2.3)
    s = plant.state
    assert r.outcome is AckOutcome.CONFIRMED
    assert s.actual_signals == s.desired_signals
    assert s.controller_status is ControllerStatus.ONLINE
    assert s.pending_command is None and s.phase_started_at == at(2.3)
    assert ResolveCommand(1, CommandStatus.ACKED) in r.effects


# ================================================================================ clearance sequence
def test_full_switch_runs_green_yellow_all_red_green_with_timers_from_each_ack(plant):
    plant.bring_up()
    plant.queue(("E", TRUCK, 1, 3))
    plant.telemetry(8)  # green for 5.7s >= min_green, NS queue empty -> switch
    assert (plant.state.phase, plant.state.active_group, plant.state.target_group) == (Phase.YELLOW, "NS", "EW")
    plant.ack(8.2)  # yellow confirmed at 8.2 -> ends at 13.2, NOT 8 + 5
    assert plant.state.next_wakeup_at == at(13.2)
    plant.tick(13.1)
    assert plant.state.phase is Phase.YELLOW
    plant.tick(13.2)
    assert plant.state.phase is Phase.ALL_RED
    plant.ack(13.4)
    plant.tick(15.3)
    assert plant.state.phase is Phase.ALL_RED  # 2s clearance counted from the ACK at 13.4
    plant.tick(15.4)
    assert (plant.state.phase, plant.state.active_group) == (Phase.GREEN, "EW")
    assert plant.desired_phases() == [
        (Phase.ALL_RED, None),
        (Phase.GREEN, "NS"),
        (Phase.YELLOW, "NS"),
        (Phase.ALL_RED, None),
        (Phase.GREEN, "EW"),
    ]


def test_no_switch_before_min_green_but_a_wakeup_is_set_for_it(plant):
    plant.bring_up()  # confirmed at 2.3
    plant.queue(("E", TRUCK, 1, 3))
    plant.telemetry(3)
    assert plant.state.phase is Phase.GREEN
    assert plant.state.next_wakeup_at == at(7.3)


def test_a_tick_after_an_hour_of_downtime_still_takes_only_one_clearance_step(plant):
    plant.bring_up()
    plant.queue(("E", TRUCK, 1, 3))
    plant.telemetry(8)
    plant.ack(8.2)
    plant.tick(8.2 + 3600)
    assert plant.state.phase is Phase.ALL_RED  # I6: never straight to GREEN
    assert plant.state.pending_command is not None


def test_idle_green_only_wakes_for_the_sensor_fallback_rotation(plant):
    plant.bring_up()  # confirmed 2.3, recall_seconds 120
    plant.tick(7.3)
    assert plant.state.next_wakeup_at == at(122.3)  # no polling in between: an idle junction costs nothing


# ------------------------------------------------------------------- sensor failure fallback (recall)
def test_silent_sensors_cannot_strand_a_direction_forever_the_junction_rotates_anyway(plant):
    """A dead detector on EW means no ARRIVED events. Without a fallback NS would stay GREEN indefinitely."""
    plant.bring_up()
    plant.tick(122.3)
    assert (plant.state.phase, plant.state.active_group, plant.state.target_group) == (Phase.YELLOW, "NS", "EW")
    assert "PHASE_CHANGED" in plant.audit


def test_fallback_rotation_walks_every_group_in_config_order_through_full_clearances(cfg3):
    p = Plant(cfg3)
    p.run(700)
    greens = [g for (ph, g) in p.desired_phases() if ph is Phase.GREEN]
    assert greens[:4] == ["A", "B", "C", "A"]
    for prev, cur in zip(p.history, p.history[1:]):
        if cur.phase is Phase.GREEN and prev.phase is not Phase.GREEN:
            assert prev.phase is Phase.ALL_RED


def test_fallback_rotation_can_be_disabled(cfg):
    from dataclasses import replace

    p = Plant(replace(cfg, recall_seconds=0)).bring_up()
    p.tick(7.3)
    assert p.state.next_wakeup_at is None
    p.tick(100000)
    assert p.state.phase is Phase.GREEN


def test_fallback_rotation_still_applies_when_only_the_active_group_has_vehicles(plant):
    """A busy lane must not hide a dead detector elsewhere: other groups still get their turn every recall_seconds."""
    plant.bring_up()
    plant.queue(("N", TRUCK, 3, 100))
    plant.telemetry(110)
    assert plant.state.phase is Phase.GREEN and plant.state.next_wakeup_at == at(122.3)
    plant.tick(122.3)
    assert (plant.state.phase, plant.state.target_group) == (Phase.YELLOW, "EW")


def test_scoring_not_the_fallback_decides_when_another_group_has_vehicles(plant):
    plant.bring_up()
    plant.queue(("E", TRUCK, 1, 3))
    plant.telemetry(8)
    assert plant.state.phase is Phase.YELLOW and plant.state.target_group == "EW"  # at 8 s, long before recall


def test_manual_and_emergency_holds_are_never_rotated_away_by_the_fallback(plant):
    plant.bring_up()
    plant.manual(3, "N", ttl=600)
    plant.tick(200)
    assert plant.state.phase is Phase.GREEN and plant.state.mode is Mode.MANUAL


def test_generic_topology_serves_a_three_group_junction_safely(cfg3):
    p = Plant(cfg3)
    p.queue(("RAMP", TRUCK, 2, 0))
    p.run(60)
    assert ("GREEN", "C") in [(str(a), b) for a, b in p.desired_phases()]
    for prev, cur in zip(p.history, p.history[1:]):
        if cur.phase is Phase.GREEN and prev.phase is not Phase.GREEN:
            assert prev.phase is Phase.ALL_RED  # GREEN is only entered from ALL_RED
        assert not has_conflicting_greens(cfg3, cur.desired_signals)


# =================================================================================== desired vs actual
def test_ack_timeout_marks_the_command_timed_out_and_degrades_to_a_safe_all_red(plant):
    plant.tick(2)
    r = plant.tick(5)
    s = plant.state
    assert s.mode is Mode.DEGRADED and s.degraded_reason == "ACK_TIMEOUT"
    assert s.desired_signals == RED_ALL and s.phase is Phase.ALL_RED
    assert ResolveCommand(1, CommandStatus.TIMED_OUT) in r.effects
    assert s.timed_out_command.command_id == 1
    assert sent_of(r.effects)[0].desired_phase is Phase.ALL_RED
    assert AuditEvent.CONTROLLER_TIMEOUT in [e.event_type for e in r.effects if isinstance(e, RecordAudit)]


def test_nack_degrades(plant):
    plant.tick(2)
    r = plant.ack(2.2, AckResult.NACK)
    assert plant.state.mode is Mode.DEGRADED and plant.state.degraded_reason == "NACK"
    assert r.outcome is AckOutcome.NACKED
    assert ResolveCommand(1, CommandStatus.NACKED) in r.effects


def test_divergent_reported_signals_degrade_and_record_the_divergence(plant):
    plant.tick(2)  # desired NS green
    r = plant.ack(2.2, reported=EW_GREEN)  # controller says EW is green instead
    s = plant.state
    assert r.outcome is AckOutcome.DIVERGED
    assert s.mode is Mode.DEGRADED and s.actual_signals == EW_GREEN
    assert "DESIRED_ACTUAL_DIVERGENCE" in plant.audit


def test_a_reported_conflicting_green_goes_straight_to_fail_safe(plant):
    plant.tick(2)
    bad = {"N": Signal.GREEN, "S": Signal.GREEN, "E": Signal.GREEN, "W": Signal.RED}
    plant.ack(2.2, reported=bad)
    assert plant.state.mode is Mode.FAIL_SAFE
    assert plant.state.desired_signals == RED_ALL
    assert "FAIL_SAFE_ENTERED" in plant.audit


def test_controller_offline_goes_to_fail_safe_and_supersedes_the_unsafe_command(plant):
    plant.tick(2)  # command 1 wants NS green
    r = plant.ack(2.2, AckResult.OFFLINE)
    s = plant.state
    assert s.mode is Mode.FAIL_SAFE and s.controller_status is ControllerStatus.OFFLINE
    assert s.desired_signals == RED_ALL
    (cmd,) = sent_of(r.effects)
    assert cmd.desired_phase is Phase.ALL_RED and cmd.supersedes_command_id == 1


def test_degraded_self_heals_after_the_cooldown(plant):
    plant.tick(2)
    plant.tick(5)  # timeout -> DEGRADED, ALL_RED command id 2
    plant.ack(5.5)  # safe state confirmed
    assert plant.state.mode is Mode.DEGRADED and plant.state.next_wakeup_at == at(15.5)  # degraded_cooldown 10s
    plant.tick(15.4)
    assert plant.state.mode is Mode.DEGRADED
    plant.tick(15.5)
    assert plant.state.mode is Mode.AUTOMATIC and plant.state.phase is Phase.ALL_RED
    plant.tick(15.5)
    assert plant.state.phase is Phase.GREEN  # normal GREEN entry from ALL_RED


def test_degraded_retries_the_safe_command_then_gives_up_into_fail_safe(plant):
    plant.tick(2)
    plant.tick(5)  # DEGRADED, command 2
    plant.tick(8)  # retry 1, command 3
    assert plant.state.degraded_retries == 1
    plant.tick(11)  # retry 2, command 4
    assert plant.state.degraded_retries == 2 and plant.state.mode is Mode.DEGRADED
    plant.tick(14)  # retries exhausted
    assert plant.state.mode is Mode.FAIL_SAFE
    assert plant.state.pending_command is not None  # a fresh safe command so an ACK can bring it back
    assert plant.state.next_wakeup_at == plant.state.pending_command.ack_deadline


def test_fail_safe_holds_and_never_progresses_on_its_own(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.OFFLINE)
    plant.queue(("E", TRUCK, 5, 0))
    plant.tick(500)  # even with a huge wait the junction stays all red
    plant.tick(500)
    assert plant.state.mode is Mode.FAIL_SAFE and plant.state.phase is Phase.ALL_RED


def test_duplicate_and_unknown_acks_are_harmless_noops(plant):
    plant.tick(2)
    plant.ack(2.3)
    before = plant.state
    r = plant.ack(2.4, command_id=1)  # already resolved
    assert r.outcome is AckOutcome.NOOP and r.state == before and r.effects == ()
    assert plant.ack(2.5, command_id=999).outcome is AckOutcome.NOOP


def test_a_late_ack_in_fail_safe_confirms_the_safe_state_and_allows_return_to_automatic(plant):
    plant.tick(2)
    plant.tick(5)
    plant.tick(8)
    plant.tick(11)
    plant.tick(14)  # FAIL_SAFE with pending safe command 5 (deadline 17)
    plant.tick(17)  # times out; no mode change in FAIL_SAFE
    assert plant.state.pending_command is None and plant.state.timed_out_command.command_id == 5
    with pytest.raises(DomainRejection) as e:
        plant.command(18, CommandType.RETURN_TO_AUTOMATIC)  # controller status unconfirmed
    assert e.value.code == "COMMAND_NOT_ALLOWED"
    r = plant.ack(20, command_id=5)  # the delayed ACK finally arrives
    assert r.outcome is AckOutcome.LATE_CONFIRMED
    assert plant.state.controller_status is ControllerStatus.ONLINE and plant.state.actual_signals == RED_ALL
    assert plant.state.mode is Mode.FAIL_SAFE  # a human still decides
    assert "LATE_ACK" in plant.audit
    out = plant.command(21, CommandType.RETURN_TO_AUTOMATIC)
    assert out.outcome is CommandOutcome.ACCEPTED and plant.state.mode is Mode.AUTOMATIC


def test_a_late_ack_that_no_longer_matches_is_only_logged(plant):
    plant.tick(2)
    plant.tick(5)  # command 1 (GREEN NS) timed out; DEGRADED wants ALL_RED (command 2 pending)
    before = plant.state
    r = plant.ack(6, command_id=1)
    assert r.outcome is AckOutcome.LATE_IGNORED
    assert r.state.actual_signals == before.actual_signals and r.state.mode is Mode.DEGRADED


def test_return_to_automatic_from_fail_safe_needs_online_and_all_red_actual(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.OFFLINE)
    with pytest.raises(DomainRejection) as e:
        plant.command(3, CommandType.RETURN_TO_AUTOMATIC)
    assert e.value.code == "COMMAND_NOT_ALLOWED"
    plant.ack(4)  # ACK for the safe command: controller is back and reports ALL_RED
    assert plant.state.mode is Mode.FAIL_SAFE and plant.state.controller_status is ControllerStatus.ONLINE
    assert plant.command(5, CommandType.RETURN_TO_AUTOMATIC).outcome is CommandOutcome.ACCEPTED
    assert plant.state.mode is Mode.AUTOMATIC and plant.state.phase_started_at == at(5)


def test_only_one_controller_command_is_ever_issued_per_step(plant):
    for step in (lambda: plant.tick(2), lambda: plant.ack(2.2, AckResult.NACK), lambda: plant.tick(5.2)):
        step()
        assert len(sent_of(plant.effects)) <= 1


# ================================================================================ manual arbitration
def test_manual_request_for_the_other_group_waits_for_min_green_then_clears_safely(plant):
    plant.bring_up()  # NS green confirmed 2.3
    r = plant.manual(3, "E", ttl=30)
    s = plant.state
    assert r.outcome is CommandOutcome.ACCEPTED
    assert (s.mode, s.manual_group, s.manual_expires_at) == (Mode.MANUAL, "EW", at(33))
    assert s.phase is Phase.GREEN and s.next_wakeup_at == at(7.3)  # honours min_green
    plant.tick(7.3)
    assert (plant.state.phase, plant.state.active_group, plant.state.target_group) == (Phase.YELLOW, "NS", "EW")


def test_manual_request_after_min_green_starts_the_clearance_immediately(plant):
    plant.bring_up()
    plant.manual(10, "W")
    assert plant.state.phase is Phase.YELLOW


def test_manual_request_for_the_group_already_green_just_holds_and_extends(plant):
    plant.bring_up()
    plant.manual(3, "N", ttl=20)
    assert plant.state.mode is Mode.MANUAL and plant.state.phase is Phase.GREEN
    assert plant.state.manual_expires_at == at(23)
    plant.manual(10, "S", ttl=60)
    assert plant.state.manual_expires_at == at(70)
    assert plant.state.phase is Phase.GREEN and plant.state.pending_command is None


def test_conflicting_manual_request_mid_transition_is_rejected_first_writer_wins(plant):
    plant.bring_up()
    plant.manual(10, "E")  # transition toward EW begins
    with pytest.raises(DomainRejection) as e:
        plant.manual(10.5, "N")
    assert e.value.code == "TRANSITION_IN_PROGRESS"
    before = plant.state
    assert plant.manual(10.6, "W").outcome is CommandOutcome.NOOP  # same group again
    assert plant.state == before


def test_manual_ttl_default_and_bounds(plant):
    plant.bring_up()
    plant.manual(3, "N")
    assert plant.state.manual_expires_at == at(63)  # default 60 s
    for bad in (9, 601):
        with pytest.raises(ValueError):
            plant.manual(4, "N", ttl=bad)


def test_manual_expiry_returns_to_automatic_without_jumping_the_phase(plant):
    plant.bring_up()
    plant.manual(3, "N", ttl=10)
    plant.tick(13)
    assert plant.state.mode is Mode.AUTOMATIC and plant.state.manual_group is None
    assert plant.state.phase is Phase.GREEN and plant.state.active_group == "NS"
    assert "MANUAL_EXPIRED" in plant.audit


def test_return_to_automatic_is_immediate_and_leaves_the_phase_alone(plant):
    plant.bring_up()
    plant.manual(3, "N")
    r = plant.command(4, CommandType.RETURN_TO_AUTOMATIC)
    assert r.outcome is CommandOutcome.ACCEPTED
    assert plant.state.mode is Mode.AUTOMATIC and plant.state.manual_group is None and plant.state.phase is Phase.GREEN
    assert plant.command(5, CommandType.RETURN_TO_AUTOMATIC).outcome is CommandOutcome.NOOP


def test_manual_is_rejected_when_the_junction_cannot_honour_it(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.OFFLINE)  # FAIL_SAFE
    with pytest.raises(DomainRejection) as e:
        plant.manual(3, "E")
    assert e.value.code == "COMMAND_NOT_ALLOWED"


def test_manual_is_rejected_while_degraded(plant):
    plant.tick(2)
    plant.tick(5)
    with pytest.raises(DomainRejection) as e:
        plant.manual(6, "E")
    assert e.value.code == "COMMAND_NOT_ALLOWED"


# ======================================================================================== emergency
def test_emergency_preempts_immediately_ignoring_min_green_but_not_the_clearance(plant):
    plant.bring_up()  # NS green since 2.3
    plant.queue(("E", EMER, 1, 3))
    plant.telemetry(3, emergency_arrival="E")
    s = plant.state
    assert (s.mode, s.emergency_group) == (Mode.EMERGENCY, "EW")
    assert (s.phase, s.active_group) == (Phase.YELLOW, "NS")  # clearance still starts with YELLOW
    assert "EMERGENCY_PREEMPT" in plant.audit
    plant.ack(3.2)
    plant.tick(8.2)
    plant.ack(8.4)
    plant.tick(10.4)
    assert (plant.state.phase, plant.state.active_group) == (Phase.GREEN, "EW")


def test_emergency_in_the_group_already_green_just_holds_it(plant):
    plant.bring_up()
    plant.queue(("N", EMER, 1, 3))
    r = plant.telemetry(3, emergency_arrival="N")
    assert plant.state.mode is Mode.EMERGENCY and plant.state.phase is Phase.GREEN
    assert sent_of(r.effects) == []


def test_emergency_arriving_while_a_green_command_is_unconfirmed_waits_for_the_ack_then_clears(plant):
    plant.tick(2)  # GREEN NS commanded, not yet confirmed
    plant.queue(("E", EMER, 1, 2.1))
    r = plant.telemetry(2.1, emergency_arrival="E")
    assert plant.state.mode is Mode.EMERGENCY and sent_of(r.effects) == []  # one in-flight command at a time
    plant.ack(2.3)
    assert (plant.state.phase, plant.state.active_group) == (Phase.YELLOW, "NS")


def test_emergency_during_a_transition_retargets_without_skipping_a_step(plant):
    plant.bring_up()
    plant.queue(("E", TRUCK, 1, 3))
    plant.telemetry(8)  # YELLOW(NS) toward EW
    plant.ack(8.2)
    plant.queue(("E", TRUCK, 1, 3), ("N", EMER, 1, 9))
    plant.telemetry(9, emergency_arrival="N")
    assert plant.state.phase is Phase.YELLOW and plant.state.target_group == "NS"
    plant.tick(13.2)
    plant.ack(13.4)
    plant.tick(15.4)
    assert (plant.state.phase, plant.state.active_group) == (Phase.GREEN, "NS")  # via the full clearance


def test_emergency_beats_manual_and_the_override_is_audited(plant):
    plant.bring_up()
    plant.manual(3, "N", ttl=60)
    plant.queue(("E", EMER, 1, 4))
    plant.telemetry(4, emergency_arrival="E")
    s = plant.state
    assert s.mode is Mode.EMERGENCY and s.manual_group is None and s.manual_expires_at is None
    assert "MANUAL_OVERRIDDEN_BY_EMERGENCY" in plant.audit


def test_manual_and_return_to_automatic_are_rejected_during_an_emergency(plant):
    plant.bring_up()
    plant.queue(("N", EMER, 1, 3))
    plant.telemetry(3, emergency_arrival="N")
    for call in (lambda: plant.manual(4, "E"), lambda: plant.command(4, CommandType.RETURN_TO_AUTOMATIC)):
        with pytest.raises(DomainRejection) as e:
            call()
        assert e.value.code == "COMMAND_NOT_ALLOWED"


def test_emergency_ends_when_no_emergency_vehicle_is_queued(plant):
    plant.bring_up()
    plant.queue(("N", EMER, 1, 3))
    plant.telemetry(3, emergency_arrival="N")
    plant.queue()  # the emergency vehicle cleared
    plant.telemetry(6)
    assert plant.state.mode is Mode.AUTOMATIC and plant.state.emergency_group is None


def test_emergency_times_out_if_the_clear_event_is_lost(plant):
    plant.bring_up()
    plant.queue(("N", EMER, 1, 3))
    plant.telemetry(3, emergency_arrival="N")
    assert plant.state.next_wakeup_at == at(123)  # emergency_timeout 120 s
    plant.tick(123)
    assert plant.state.mode is Mode.AUTOMATIC


def test_first_emergency_wins_and_the_next_group_is_served_after_it_clears(plant):
    plant.bring_up()
    plant.queue(("N", EMER, 1, 3), ("E", EMER, 1, 5))
    plant.telemetry(3, emergency_arrival="N")
    plant.telemetry(5, emergency_arrival="E")
    assert plant.state.emergency_group == "NS"
    plant.queue(("E", EMER, 1, 5))  # the NS emergency vehicle cleared
    plant.telemetry(7)
    assert plant.state.mode is Mode.EMERGENCY and plant.state.emergency_group == "EW"


def test_emergency_during_fail_safe_is_audited_and_changes_nothing(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.OFFLINE)
    plant.queue(("E", EMER, 1, 4))
    before = plant.state
    plant.telemetry(4, emergency_arrival="E")
    assert plant.state.mode is Mode.FAIL_SAFE and plant.state.desired_signals == before.desired_signals
    assert "EMERGENCY_DURING_FAIL_SAFE" in plant.audit


def test_emergency_during_degraded_is_queued_and_applies_after_recovery(plant):
    plant.tick(2)
    plant.tick(5)  # DEGRADED
    plant.queue(("E", EMER, 1, 6))
    plant.telemetry(6, emergency_arrival="E")
    assert plant.state.mode is Mode.DEGRADED
    plant.ack(6.5)
    plant.tick(16.5)  # cooldown over -> resumes straight into the emergency
    assert plant.state.mode is Mode.EMERGENCY and plant.state.emergency_group == "EW"
    plant.tick(16.5)
    assert (plant.state.phase, plant.state.active_group) == (Phase.GREEN, "EW")


# ======================================================================================= recovery
def test_recovery_after_a_crash_mid_yellow_restarts_at_a_safe_all_red(plant):
    plant.bring_up()
    plant.queue(("E", TRUCK, 1, 3))
    plant.telemetry(8)  # YELLOW(NS) command 2 pending when the process "dies"
    assert plant.state.phase is Phase.YELLOW and plant.pending_id == 2
    r = plant.recover(100)
    s = plant.state
    assert s.mode is Mode.DEGRADED and s.degraded_reason == "RECOVERY"
    assert s.controller_status is ControllerStatus.UNKNOWN
    assert s.desired_signals == RED_ALL and s.phase is Phase.ALL_RED
    # A stale YELLOW/GREEN must NEVER be re-sent after a crash: it is superseded, not redispatched.
    assert not [e for e in r.effects if isinstance(e, RedispatchCommand)]
    (cmd,) = sent_of(r.effects)
    assert cmd.desired_phase is Phase.ALL_RED and cmd.supersedes_command_id == 2
    assert "RECOVERY_RESUMED" in plant.audit


def test_recovery_redispatches_a_pending_command_only_when_it_is_already_the_safe_all_red(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.OFFLINE)  # FAIL_SAFE with a pending safe ALL_RED command (id 2)
    r = plant.recover(100)
    assert RedispatchCommand(2) in r.effects and sent_of(r.effects) == []


def test_recovery_is_idempotent(plant):
    plant.bring_up()
    plant.recover(100)
    after_first = plant.state
    r = plant.recover(101)
    assert sent_of(r.effects) == []  # no second safe command
    assert plant.state.mode is Mode.DEGRADED and plant.state.pending_command == after_first.pending_command


def test_recovery_from_a_confirmed_state_issues_just_the_safe_command(plant):
    plant.bring_up()
    r = plant.recover(100)
    assert not [e for e in r.effects if isinstance(e, RedispatchCommand)]
    assert len(sent_of(r.effects)) == 1 and plant.state.mode is Mode.DEGRADED


def test_recovery_leaves_fail_safe_in_fail_safe(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.OFFLINE)
    plant.recover(100)
    assert plant.state.mode is Mode.FAIL_SAFE and plant.state.controller_status is ControllerStatus.UNKNOWN


def test_bind_command_id_attaches_the_outbox_id(plant):
    plant.tick(2)
    s = bind_command_id(plant.state, 77)
    assert s.pending_command.command_id == 77


def test_the_engine_refuses_to_produce_conflicting_desired_signals_even_if_derivation_is_broken(plant, monkeypatch):
    """I1 backstop: derive() makes a conflict structurally impossible; this proves the check is still wired in."""
    from app.junctions.domain import state_machine
    from app.junctions.domain.errors import InvariantViolation

    bad = {"N": Signal.GREEN, "S": Signal.GREEN, "E": Signal.GREEN, "W": Signal.GREEN}
    monkeypatch.setattr(state_machine, "derive_signals", lambda *a, **k: bad)
    with pytest.raises(InvariantViolation):
        plant.tick(2)


# ---- mode_since: when the CURRENT mode was entered (operators read "FAIL_SAFE since 14:02"; it must not drift)
def test_mode_since_starts_at_creation(cfg):
    assert initial_state(cfg, at(0)).mode_since == at(0)


def test_mode_since_is_the_moment_the_mode_changed(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.NACK)
    assert plant.state.mode is Mode.DEGRADED and plant.state.mode_since == at(2.2)


def test_other_events_do_not_move_mode_since_while_the_mode_stays(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.NACK)
    entered = plant.state.mode_since
    plant.telemetry(5)
    plant.tick(9)
    with pytest.raises(DomainRejection):  # rejected while DEGRADED; must not touch the timestamp either
        plant.command(10, CommandType.RETURN_TO_AUTOMATIC)
    assert plant.state.mode is Mode.DEGRADED and plant.state.mode_since == entered


def test_mode_since_moves_when_the_mode_changes_again(plant):
    plant.tick(2)
    plant.ack(2.2, AckResult.OFFLINE)
    assert plant.state.mode is Mode.FAIL_SAFE and plant.state.mode_since == at(2.2)
