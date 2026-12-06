"""Taking a junction out of service reuses the FAIL_SAFE behaviour: all red, quiescent, a human decides. Pure rule, no database."""

import pytest

from app.junctions.domain.state_machine import on_out_of_service
from app.junctions.domain.types import CommandType, ControllerStatus, Mode, Phase, Signal, VehicleType

from .conftest import Plant, at

pytestmark = pytest.mark.domain


@pytest.fixture
def plant(cfg):
    return Plant(cfg).bring_up()


def stop(plant, t):
    return plant._apply(on_out_of_service(plant.state, plant.cfg, plant.queues, at(t)))


def test_a_green_junction_is_driven_to_the_safe_all_red(plant):
    assert plant.state.phase is Phase.GREEN
    stop(plant, 10)
    assert plant.state.mode is Mode.FAIL_SAFE
    assert plant.state.desired_signals == {d: Signal.RED for d in "NSEW"}
    assert plant.state.pending_command is not None  # the controller is told, and its ACK confirms the all red
    assert "FAIL_SAFE_ENTERED" in plant.audit


def test_the_reason_is_kept_as_the_degraded_reason(plant):
    stop(plant, 10)
    assert plant.state.degraded_reason == "OUT_OF_SERVICE"


def test_nothing_moves_it_while_out_of_service(plant):
    stop(plant, 10)
    plant.ack(10.3)
    plant.queue(("E", VehicleType.TRUCK, 5, 0))
    plant.tick(900)
    plant.telemetry(901)
    assert plant.state.mode is Mode.FAIL_SAFE and plant.state.phase is Phase.ALL_RED
    assert all(v is not Signal.GREEN for v in plant.state.desired_signals.values())


def test_stopping_twice_is_harmless(plant):
    stop(plant, 10)
    before = plant.state
    stop(plant, 11)
    assert plant.state.mode is Mode.FAIL_SAFE
    assert plant.state.pending_command == before.pending_command


def test_it_works_from_every_mode(plant):
    plant.manual(10, "E", ttl=60)
    stop(plant, 11)
    assert plant.state.mode is Mode.FAIL_SAFE and plant.state.manual_group is None


def test_an_offline_controller_does_not_block_stopping(plant):
    plant.state = plant.state.__class__(**{**plant.state.__dict__, "controller_status": ControllerStatus.OFFLINE})
    stop(plant, 10)
    assert plant.state.mode is Mode.FAIL_SAFE


def test_the_normal_exit_from_fail_safe_brings_it_back(plant):
    stop(plant, 10)
    plant.ack(10.3)
    plant.command(20, CommandType.RETURN_TO_AUTOMATIC)
    assert plant.state.mode is Mode.AUTOMATIC
