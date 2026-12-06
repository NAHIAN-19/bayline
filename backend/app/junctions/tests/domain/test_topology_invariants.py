import pytest

from app.junctions.domain.errors import InvariantViolation, TopologyError
from app.junctions.domain.invariants import (
    assert_legal_edge,
    assert_no_conflicting_greens,
    has_conflicting_greens,
)
from app.junctions.domain.topology import all_red, derive_signals, group_of, validate_topology
from app.junctions.domain.types import Phase, PhaseGroup, Signal

pytestmark = pytest.mark.domain


# ---- topology ----
def test_green_lights_only_the_active_group(cfg):
    s = derive_signals(cfg, Phase.GREEN, "NS")
    assert s == {"N": Signal.GREEN, "S": Signal.GREEN, "E": Signal.RED, "W": Signal.RED}


def test_yellow_lights_only_the_active_group(cfg):
    s = derive_signals(cfg, Phase.YELLOW, "EW")
    assert s == {"N": Signal.RED, "S": Signal.RED, "E": Signal.YELLOW, "W": Signal.YELLOW}


def test_all_red_ignores_active_group(cfg):
    assert derive_signals(cfg, Phase.ALL_RED, "NS") == all_red(cfg)
    assert set(all_red(cfg).values()) == {Signal.RED}


def test_derive_works_for_any_topology(cfg3):
    s = derive_signals(cfg3, Phase.GREEN, "B")
    assert s["EAST"] == s["WEST"] == Signal.GREEN
    assert s["NORTH"] == s["RAMP"] == Signal.RED


def test_green_without_a_group_is_rejected(cfg):
    with pytest.raises(ValueError):
        derive_signals(cfg, Phase.GREEN, None)


def test_group_of_finds_group_by_direction(cfg3):
    assert group_of(cfg3, "WEST") == "B"
    with pytest.raises(ValueError):
        group_of(cfg3, "UP")


@pytest.mark.parametrize(
    "groups",
    [
        [PhaseGroup("NS", ("N", "S"))],  # < 2 groups
        [PhaseGroup("A", ("N",)), PhaseGroup("B", ("N",))],  # duplicate direction across groups
        [PhaseGroup("A", ("N", "N")), PhaseGroup("B", ("S",))],  # duplicate inside a group
        [PhaseGroup("A", ()), PhaseGroup("B", ("S",))],  # empty group
        [PhaseGroup("A", ("n",)), PhaseGroup("B", ("S",))],  # lowercase
        [PhaseGroup("A", ("N\n",)), PhaseGroup("B", ("S",))],  # trailing newline must not slip through $
        [PhaseGroup("A", ("١",)), PhaseGroup("B", ("S",))],  # unicode digit
        [PhaseGroup("A", ("N",)), PhaseGroup("A", ("S",))],  # duplicate group name
        [PhaseGroup(f"G{i}", (f"D{i}",)) for i in range(9)],  # > 8 groups
        [PhaseGroup("A", tuple(f"D{i}" for i in range(9))), PhaseGroup("B", ("S",))],  # > 8 directions
        [PhaseGroup("A", ("TOOLONGDIR",)), PhaseGroup("B", ("S",))],  # > 8 chars
    ],
)
def test_invalid_topologies_are_rejected(groups):
    with pytest.raises(TopologyError):
        validate_topology(tuple(groups))


def test_valid_topology_passes(cfg3):
    validate_topology(cfg3.groups)


# ---- invariants ----
def test_conflicting_greens_are_detected(cfg):
    bad = {"N": Signal.GREEN, "S": Signal.RED, "E": Signal.GREEN, "W": Signal.RED}
    assert has_conflicting_greens(cfg, bad)
    with pytest.raises(InvariantViolation):
        assert_no_conflicting_greens(cfg, bad)


def test_same_group_greens_are_fine(cfg):
    ok = {"N": Signal.GREEN, "S": Signal.GREEN, "E": Signal.RED, "W": Signal.RED}
    assert not has_conflicting_greens(cfg, ok)
    assert_no_conflicting_greens(cfg, ok)


def test_conflict_detection_uses_the_configured_topology(cfg3):
    bad = {"NORTH": Signal.GREEN, "EAST": Signal.GREEN, "WEST": Signal.RED, "RAMP": Signal.RED}
    assert has_conflicting_greens(cfg3, bad)


@pytest.mark.parametrize(
    "src,dst",
    [(Phase.GREEN, Phase.YELLOW), (Phase.YELLOW, Phase.ALL_RED), (Phase.ALL_RED, Phase.GREEN)],
)
def test_legal_edges_pass(src, dst):
    assert_legal_edge(src, dst)


@pytest.mark.parametrize(
    "src,dst",
    [
        (Phase.GREEN, Phase.GREEN),  # the forbidden direct GREEN -> GREEN
        (Phase.GREEN, Phase.ALL_RED),  # skipping YELLOW
        (Phase.YELLOW, Phase.GREEN),  # skipping ALL_RED
        (Phase.ALL_RED, Phase.YELLOW),
    ],
)
def test_illegal_edges_raise(src, dst):
    with pytest.raises(InvariantViolation):
        assert_legal_edge(src, dst)
