import itertools

import pytest

from app.junctions.domain.telemetry import apply_vehicle_event
from app.junctions.domain.types import EventKind as K
from app.junctions.domain.types import TelemetryOutcome as O
from app.junctions.domain.types import VehicleTrack, VehicleType

from .conftest import at

pytestmark = pytest.mark.domain
TRUCK = VehicleType.TRUCK


def ev(track, kind, seq, direction="N", now=at(0)):
    return apply_vehicle_event(track, kind=kind, direction=direction, vehicle_type=TRUCK, seq=seq, now=now)


def test_first_arrival_creates_a_present_track():
    track, outcome = ev(None, K.VEHICLE_ARRIVED, 1, now=at(5))
    assert outcome is O.APPLIED
    assert track == VehicleTrack(last_seq=1, present=True, direction="N", vehicle_type=TRUCK, arrived_at=at(5))


def test_clear_for_an_unseen_vehicle_is_applied_but_leaves_it_absent():
    track, outcome = ev(None, K.VEHICLE_CLEARED, 4)
    assert outcome is O.APPLIED
    assert track.present is False and track.last_seq == 4


def test_late_arrival_after_an_early_clear_is_stale_and_changes_nothing():
    cleared, _ = ev(None, K.VEHICLE_CLEARED, 4)
    track, outcome = ev(cleared, K.VEHICLE_ARRIVED, 3)
    assert outcome is O.IGNORED_STALE
    assert track == cleared


def test_equal_sequence_number_is_stale():
    arrived, _ = ev(None, K.VEHICLE_ARRIVED, 2)
    _, outcome = ev(arrived, K.VEHICLE_ARRIVED, 2)
    assert outcome is O.IGNORED_STALE


def test_arrival_while_present_is_redundant_but_advances_the_sequence():
    arrived, _ = ev(None, K.VEHICLE_ARRIVED, 1, now=at(1))
    track, outcome = ev(arrived, K.VEHICLE_ARRIVED, 5, now=at(9))
    assert outcome is O.IGNORED_REDUNDANT
    assert track.last_seq == 5 and track.arrived_at == at(1)  # wait time is not reset by a duplicate arrival


def test_clear_while_absent_is_redundant():
    cleared, _ = ev(None, K.VEHICLE_CLEARED, 1)
    track, outcome = ev(cleared, K.VEHICLE_CLEARED, 2)
    assert outcome is O.IGNORED_REDUNDANT and track.last_seq == 2


def test_clear_from_a_different_direction_is_inconsistent_and_changes_nothing():
    arrived, _ = ev(None, K.VEHICLE_ARRIVED, 1, direction="N")
    track, outcome = ev(arrived, K.VEHICLE_CLEARED, 2, direction="E")
    assert outcome is O.IGNORED_INCONSISTENT
    assert track == arrived


def test_clear_removes_the_vehicle_and_a_later_arrival_requeues_it():
    arrived, _ = ev(None, K.VEHICLE_ARRIVED, 1)
    cleared, outcome = ev(arrived, K.VEHICLE_CLEARED, 2)
    assert outcome is O.APPLIED and cleared.present is False
    again, outcome = ev(cleared, K.VEHICLE_ARRIVED, 3, now=at(30))
    assert outcome is O.APPLIED and again.present and again.arrived_at == at(30)


def test_every_arrival_order_of_two_events_ends_in_the_state_of_the_highest_sequence():
    """Out-of-order delivery is safe: presence is decided by the highest sequence_no, never by arrival order."""
    events = [(K.VEHICLE_ARRIVED, 1), (K.VEHICLE_CLEARED, 2), (K.VEHICLE_ARRIVED, 3), (K.VEHICLE_CLEARED, 4)]
    for order in itertools.permutations(events):
        track = None
        for kind, seq in order:
            track, _ = ev(track, kind, seq)
        assert track.last_seq == 4
        assert track.present is False
