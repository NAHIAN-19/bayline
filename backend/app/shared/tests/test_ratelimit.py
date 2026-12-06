"""Token bucket maths: a burst allowance that refills at a steady rate. Pure, no database, no clock."""

import pytest

from app.shared.ratelimit import bucket_params, take

pytestmark = pytest.mark.domain


def test_a_fresh_bucket_allows_the_whole_burst_then_refuses():
    tokens, last = None, 0.0
    allowed = []
    for _ in range(7):
        ok, tokens, last, _wait = take(tokens, last, now=0.0, capacity=5, refill_per_second=1.0)
        allowed.append(ok)
    assert allowed == [True] * 5 + [False] * 2


def test_it_refills_steadily_not_all_at_once():
    tokens, last = None, 0.0
    for _ in range(5):
        _, tokens, last, _w = take(tokens, last, now=0.0, capacity=5, refill_per_second=1.0)
    ok, tokens, last, _w = take(tokens, last, now=0.5, capacity=5, refill_per_second=1.0)
    assert not ok, "half a token is not enough"
    ok, tokens, last, _w = take(tokens, last, now=1.0, capacity=5, refill_per_second=1.0)
    assert ok, "one full token has accrued after one second"
    ok, *_ = take(tokens, last, now=1.0, capacity=5, refill_per_second=1.0)
    assert not ok


def test_idle_time_never_banks_more_than_the_capacity():
    tokens, last = 0.0, 0.0  # empty, then a very long silence
    allowed = 0
    while True:
        ok, tokens, last, _w = take(tokens, last, now=1_000_000.0, capacity=3, refill_per_second=1.0)
        if not ok:
            break
        allowed += 1
    assert allowed == 3


def test_retry_after_is_the_time_until_one_token():
    tokens, last = None, 0.0
    for _ in range(5):
        _, tokens, last, _w = take(tokens, last, now=0.0, capacity=5, refill_per_second=0.2)
    ok, _t, _l, wait = take(tokens, last, now=0.0, capacity=5, refill_per_second=0.2)
    assert not ok and wait == 5  # one token every 5 s
    ok, _t, _l, wait = take(tokens, last, now=3.0, capacity=5, refill_per_second=0.2)
    assert not ok and wait == 2


def test_a_clock_that_goes_backwards_does_not_mint_tokens():
    tokens, last = None, 100.0
    for _ in range(3):
        _, tokens, last, _w = take(tokens, last, now=100.0, capacity=3, refill_per_second=1.0)
    ok, *_ = take(tokens, last, now=50.0, capacity=3, refill_per_second=1.0)
    assert not ok


def test_params_come_from_per_minute_and_burst():
    assert bucket_params(per_minute=60, burst=10, workers=1) == (10, 1.0)


def test_several_workers_share_the_budget():
    """Each worker keeps its own bucket, so each gets its share: the total stays about the configured rate."""
    capacity, refill = bucket_params(per_minute=60, burst=10, workers=2)
    assert capacity == 5 and refill == pytest.approx(0.5)
    assert bucket_params(per_minute=5, burst=5, workers=2)[0] == 3  # rounds up, never to zero
    assert bucket_params(per_minute=1, burst=1, workers=8)[0] == 1
