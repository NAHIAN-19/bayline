import pytest

from app.junctions.domain.scoring import (
    WeightedScoreStrategy,
    build_queues,
    emergency_group,
    group_score,
    group_wait,
)
from app.junctions.domain.types import QueueRow, VehicleType

from .conftest import at

pytestmark = pytest.mark.domain
S = WeightedScoreStrategy()
TRUCK, FORK, EMP, EMER = (VehicleType.TRUCK, VehicleType.FORKLIFT, VehicleType.EMPLOYEE_VEHICLE, VehicleType.EMERGENCY)


def rows(*items):
    return [QueueRow(direction=d, vehicle_type=t, count=n, oldest_arrival=at(a)) for d, t, n, a in items]


def choose(cfg, queues, *, active="NS", elapsed=10, now=at(0)):
    return S.choose(cfg, queues, active_group=active, green_elapsed=elapsed, now=now)


def test_queue_view_covers_every_direction_and_weights_by_type(cfg):
    q = build_queues(cfg, rows(("N", TRUCK, 2, 0), ("N", FORK, 1, 3)))
    assert set(q) == {"N", "S", "E", "W"}
    assert q["N"].count == 3 and q["N"].weighted == 2 * 5 + 3 and q["N"].oldest_arrival == at(0)
    assert q["S"].count == 0 and q["S"].oldest_arrival is None


def test_group_score_is_zero_for_an_empty_group(cfg):
    assert group_score(cfg, build_queues(cfg, []), "NS", at(100)) == 0


def test_group_score_adds_queue_priority_and_wait(cfg):
    q = build_queues(cfg, rows(("E", TRUCK, 1, 0), ("W", FORK, 1, 4)))
    # Q = 5 + 3 ; W = now - oldest = 10 ; no starvation term below the threshold
    assert group_wait(cfg, q, "EW", at(10)) == 10
    assert group_score(cfg, q, "EW", at(10)) == 8 + 0.5 * 10


def test_starvation_term_kicks_in_after_the_threshold(cfg):
    q = build_queues(cfg, rows(("E", EMP, 1, 0)))
    # W = 40 > threshold 30: S = 5 * (40 - 30) = 50 ; Q = 1 ; 0.5 * 40 = 20
    assert group_score(cfg, q, "EW", at(40)) == 1 + 20 + 50


def test_nothing_waiting_means_stay_green(cfg):
    assert choose(cfg, build_queues(cfg, [])) is None


def test_no_switch_before_min_green(cfg):
    q = build_queues(cfg, rows(("E", TRUCK, 3, 0)))
    assert choose(cfg, q, elapsed=4.9) is None
    assert choose(cfg, q, elapsed=5) == "EW"


def test_empty_current_queue_hands_over_to_the_waiting_group(cfg):
    assert choose(cfg, build_queues(cfg, rows(("W", EMP, 1, 0)))) == "EW"


def test_hysteresis_prevents_flapping_between_close_scores(cfg):
    # NS = 2 trucks = 10, EW = 12 -> 12 < 1.25 * 10: stay. EW = 13 -> switch.
    stay = build_queues(cfg, rows(("N", TRUCK, 2, 0), ("E", TRUCK, 2, 0), ("W", EMP, 2, 0)))
    go = build_queues(cfg, rows(("N", TRUCK, 2, 0), ("E", TRUCK, 2, 0), ("W", FORK, 1, 0)))
    assert choose(cfg, stay, now=at(0)) is None
    assert choose(cfg, go, now=at(0)) == "EW"


def test_max_wait_forces_the_starved_group_even_against_a_huge_queue(cfg):
    q = build_queues(cfg, rows(("N", TRUCK, 50, 55), ("E", EMP, 1, 0)))
    assert choose(cfg, q, now=at(61)) == "EW"  # W(EW) = 61 >= max_wait 60


def test_max_green_forces_a_switch_to_the_best_waiting_group(cfg):
    q = build_queues(cfg, rows(("N", TRUCK, 9, 0), ("E", EMP, 1, 0)))
    assert choose(cfg, q, elapsed=29, now=at(0)) is None
    assert choose(cfg, q, elapsed=30, now=at(0)) == "EW"


def test_equal_scores_go_to_the_longer_wait(cfg3):
    # B: one truck, W=0 -> 5.0.  C: one forklift, W=4 -> 3 + 2.0 = 5.0.  Same score: the longer wait (C) wins.
    q = build_queues(cfg3, rows(("EAST", TRUCK, 1, 10), ("RAMP", FORK, 1, 6)))
    assert group_score(cfg3, q, "B", at(10)) == group_score(cfg3, q, "C", at(10))
    assert choose(cfg3, q, active="A", now=at(10)) == "C"


def test_fully_equal_candidates_go_to_the_lower_config_position(cfg3):
    q = build_queues(cfg3, rows(("EAST", TRUCK, 1, 5), ("RAMP", TRUCK, 1, 5)))
    assert choose(cfg3, q, active="A", now=at(5)) == "B"


def test_choice_is_a_pure_function_of_its_inputs(cfg):
    q = build_queues(cfg, rows(("N", TRUCK, 2, 0), ("E", FORK, 4, 1)))
    assert {choose(cfg, q, now=at(7)) for _ in range(20)} == {choose(cfg, q, now=at(7))}


def test_initial_choice_with_no_active_group_picks_best_or_first(cfg):
    assert S.choose(cfg, build_queues(cfg, []), active_group=None, green_elapsed=0, now=at(0)) == "NS"
    q = build_queues(cfg, rows(("E", TRUCK, 1, 0)))
    assert S.choose(cfg, q, active_group=None, green_elapsed=0, now=at(0)) == "EW"


def test_emergency_group_is_the_oldest_emergency_arrival(cfg):
    q = build_queues(cfg, rows(("E", EMER, 1, 7), ("N", EMER, 1, 3), ("N", TRUCK, 4, 0)))
    assert emergency_group(cfg, q) == "NS"
    assert emergency_group(cfg, build_queues(cfg, rows(("N", TRUCK, 4, 0)))) is None
