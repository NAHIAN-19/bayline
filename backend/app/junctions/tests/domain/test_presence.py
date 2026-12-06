"""When may a long-present vehicle be written off as a sensor ghost? Pure rule, no database."""

from datetime import UTC, datetime, timedelta

import pytest

from app.junctions.domain.presence import expiry_cutoff
from app.junctions.domain.types import Mode

pytestmark = pytest.mark.domain

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
MAX = 900


def cutoff(**kw):
    args = dict(mode=Mode.AUTOMATIC, mode_since=NOW - HOUR, max_seconds=MAX, hold_until=None)
    args.update(kw)
    return expiry_cutoff(NOW, **args)


def test_normal_automatic_operation_expires_after_the_limit():
    assert cutoff() == NOW - timedelta(seconds=MAX)


@pytest.mark.parametrize("mode", [Mode.MANUAL, Mode.EMERGENCY, Mode.DEGRADED, Mode.FAIL_SAFE])
def test_nobody_is_being_served_so_nothing_is_a_ghost(mode):
    """A controller outage or an incident is exactly when vehicles really do wait. The queue must survive it."""
    assert cutoff(mode=mode) is None


def test_zero_disables_expiry_for_a_junction():
    assert cutoff(max_seconds=0) is None


def test_vehicles_get_a_fresh_window_after_the_junction_returns_to_automatic():
    """FAIL_SAFE for 20 minutes, then back in service: waiting vehicles are not instantly written off."""
    assert cutoff(mode_since=NOW - timedelta(seconds=60)) is None
    assert cutoff(mode_since=NOW - timedelta(seconds=MAX + 1)) == NOW - timedelta(seconds=MAX)


def test_operator_hold_suspends_expiry_while_it_lasts():
    assert cutoff(hold_until=NOW + timedelta(minutes=5)) is None


def test_a_finished_hold_also_restarts_the_clock():
    just_ended = NOW - timedelta(seconds=30)
    assert cutoff(hold_until=just_ended) is None
    long_ago = NOW - timedelta(seconds=MAX + 1)
    assert cutoff(hold_until=long_ago) == NOW - timedelta(seconds=MAX)


def test_rows_from_before_mode_since_existed_still_expire():
    assert cutoff(mode_since=None) == NOW - timedelta(seconds=MAX)
