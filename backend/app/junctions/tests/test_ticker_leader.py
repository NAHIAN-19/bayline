"""Several workers, one ticker (ADR-019). Exactly one process holds a PostgreSQL advisory lock and runs the timers; the rest wait.

This matters most for boot recovery: it assumes nothing about the controller and re-sends ALL_RED, which is right after a crash but
wrong if it ran on a live junction just because one worker restarted (or because a deploy briefly overlaps old and new instances)."""

import threading
import time

import pytest
from django.db import connection

from app.junctions import services
from app.junctions.tests.factories import make_junction
from app.junctions.ticker import LeaderLock, Ticker, leader_present

pytestmark = pytest.mark.django_db(transaction=True)


def wait_for(predicate, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def locks():
    made = []

    def make():
        lock = LeaderLock()
        made.append(lock)
        return lock

    yield make
    for lock in made:
        lock.release()


def test_only_one_process_can_hold_the_lock(locks):
    a, b = locks(), locks()
    assert a.try_acquire() is True
    assert b.try_acquire() is False
    assert leader_present() is True


def test_the_lock_passes_on_when_the_holder_lets_go_or_dies(locks):
    a, b = locks(), locks()
    a.try_acquire()
    a.release()
    assert leader_present() is False
    assert b.try_acquire() is True


def test_a_killed_connection_frees_the_lock(locks):
    """The leader process dying (kill -9) drops its connection; PostgreSQL then releases the lock by itself."""
    a, b = locks(), locks()
    a.try_acquire()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype='advisory' AND granted AND pid <> pg_backend_pid()"
        )
    assert wait_for(lambda: b.try_acquire())
    assert a.held() is False, "the old leader notices it lost the lock"


def test_two_tickers_one_leader_and_a_standby_that_never_ticks(monkeypatch):
    ticks = {"first": 0, "second": 0}
    first, second = Ticker(interval=0.02, recover=False), Ticker(interval=0.02, recover=False)
    for name, t in (("first", first), ("second", second)):
        original = t.run_once
        t.run_once = lambda now=None, name=name, original=original: (
            ticks.__setitem__(name, ticks[name] + 1),
            original(now),
        )[1]
    try:
        first.start()
        assert wait_for(lambda: first.status()["role"] == "leader")
        second.start()
        assert wait_for(lambda: ticks["first"] > 3)
        time.sleep(0.3)
        assert second.status()["role"] == "standby" and ticks["second"] == 0
    finally:
        first.stop()
        second.stop()


def test_when_the_leader_stops_a_standby_takes_over_and_recovers_first(monkeypatch):
    recoveries = []
    real = services.junction_recover_all
    monkeypatch.setattr(
        services, "junction_recover_all", lambda **kw: recoveries.append(threading.current_thread().name) or real(**kw)
    )
    make_junction("A")
    first, second = Ticker(interval=0.02), Ticker(interval=0.02)
    try:
        first.start()
        assert wait_for(lambda: first.status()["recovered"])
        second.start()
        time.sleep(0.3)
        assert len(recoveries) == 1, "a second worker starting up must NOT run crash recovery on a live system"
        first.stop()
        assert wait_for(lambda: second.status()["role"] == "leader" and second.status()["recovered"])
        assert len(recoveries) == 2, "taking over a dead leader's duty does recover (assume nothing)"
    finally:
        first.stop()
        second.stop()


def test_ready_check_reports_the_role_and_whether_anyone_leads(client, settings):
    settings.RUN_TICKER = True
    data = client.get("/api/health?check=ready").json()["data"]
    assert data["ticker"]["role"] in {"leader", "standby"} and "leader_present" in data["ticker"]


def test_a_standby_is_healthy_while_some_leader_exists_and_degraded_when_none_does(client, settings, monkeypatch):
    from app.junctions import ticker as ticker_module

    settings.RUN_TICKER = True
    standby = {
        "running": True,
        "recovered": False,
        "ticks": 0,
        "last_tick_age_seconds": None,
        "consecutive_errors": 0,
        "last_error": None,
        "role": "standby",
    }
    monkeypatch.setattr(ticker_module.ticker, "status", lambda: standby)
    monkeypatch.setattr(ticker_module, "leader_present", lambda: True)
    assert client.get("/api/health?check=ready").json()["data"]["status"] == "ok"
    monkeypatch.setattr(ticker_module, "leader_present", lambda: False)
    assert client.get("/api/health?check=ready").json()["data"]["status"] == "degraded"


def test_a_leader_that_lost_the_lock_and_got_it_back_recovers_again(monkeypatch):
    """While it did not hold the lock another process may have run the junctions, so its picture of the world is stale."""
    from app.junctions import ticker as ticker_module

    monkeypatch.setattr(ticker_module, "LEADER_CHECK_SECONDS", 0.05)
    recoveries = []
    real = services.junction_recover_all
    monkeypatch.setattr(services, "junction_recover_all", lambda **kw: recoveries.append(1) or real(**kw))
    make_junction("A")
    t = Ticker(interval=0.02)
    t.standby_poll = 0.05
    try:
        t.start()
        assert wait_for(lambda: t.status()["recovered"] and len(recoveries) == 1)
        with connection.cursor() as cursor:  # the leader's lock connection is cut (network blip, failover)
            cursor.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype='advisory' AND granted AND pid <> pg_backend_pid()"
            )
        assert wait_for(lambda: len(recoveries) == 2), "it re-acquired the lock and must assume nothing again"
        assert t.status()["role"] == "leader"
    finally:
        t.stop()
