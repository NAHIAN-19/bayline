import time
from datetime import timedelta

import pytest
from django.utils import timezone

from app.audit.models import AuditLog
from app.junctions import services
from app.junctions.models import ControllerCommand, JunctionState
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import age, pending_command, settle_green
from app.junctions.ticker import Ticker

pytestmark = pytest.mark.django_db


def test_a_tick_advances_a_due_junction_through_the_engine():
    junction = make_junction("A", controller_mode="MANUAL")
    age(junction, 60)  # the initial ALL_RED clearance has long elapsed
    ticker = Ticker(recover=False)
    ticker.run_once()
    assert pending_command(junction) is not None, "the scheduler should have asked for the first GREEN"


def test_nothing_happens_before_the_deadline():
    junction = make_junction("A", controller_mode="MANUAL")
    Ticker(recover=False).run_once()
    assert not ControllerCommand.objects.filter(junction=junction).exists()


def test_the_ticker_never_dies_on_an_error_and_reports_it(monkeypatch):
    ticker = Ticker(recover=False)

    def boom(**_):
        raise RuntimeError("database went away")

    monkeypatch.setattr(services, "tick_due_junctions", boom)
    ticker.run_once()  # must not raise
    status = ticker.status()
    assert status["last_error"] == "RuntimeError" and status["consecutive_errors"] == 1
    monkeypatch.undo()
    ticker.run_once()
    assert ticker.status()["consecutive_errors"] == 0, "a good iteration clears the error streak"


def test_boot_recovery_runs_once_before_any_tick(controller, django_capture_on_commit_callbacks, make_user):
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    from app.junctions.domain.types import CommandType  # a YELLOW command is in flight when the process "crashes"
    from app.shared.permissions import Principal

    services.junction_command_submit(
        actor=Principal("user", make_user("OPERATOR").pk, role="OPERATOR"),
        junction_id=junction.pk,
        command_type=CommandType.MANUAL_GREEN_REQUEST,
        direction="E",
        ttl_seconds=60,
        idempotency_key=None,
        correlation_id=None,
    )
    stale = pending_command(junction)
    assert stale.desired_phase == "YELLOW"
    controller.sent.clear()

    ticker = Ticker()
    with django_capture_on_commit_callbacks(execute=True):
        ticker.run_once()
        ticker.run_once()
    state = JunctionState.objects.get(pk=junction.pk)
    assert state.mode == "DEGRADED" and state.degraded_reason == "RECOVERY"
    assert set(state.desired_signals.values()) == {"RED"}
    assert [c.desired_phase for c in controller.sent] == ["ALL_RED"], (
        "only the safe command goes out; the stale YELLOW never does"
    )
    assert AuditLog.objects.filter(junction=junction, event_type="RECOVERY_RESUMED").count() == 1, (
        "recovery ran exactly once"
    )


def test_a_failed_boot_recovery_is_retried_not_skipped(monkeypatch):
    calls = []

    def flaky(**_):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db not ready")
        return 0

    monkeypatch.setattr(services, "junction_recover_all", flaky)
    ticker = Ticker()
    ticker.run_once()
    assert ticker.status()["recovered"] is False
    ticker.run_once()
    assert ticker.status()["recovered"] is True and len(calls) == 2


def test_ghost_vehicles_are_expired_on_the_housekeeping_cadence(monkeypatch):
    seen = []
    from app.telemetry import services as telemetry_services

    monkeypatch.setattr(telemetry_services, "telemetry_expire_stale", lambda **_: seen.append(1) or 0)
    ticker = Ticker(housekeeping_every=timedelta(seconds=30), recover=False)
    ticker.run_once(now=timezone.now())
    ticker.run_once(now=timezone.now() + timedelta(seconds=1))
    assert len(seen) == 1, "housekeeping is throttled"
    ticker.run_once(now=timezone.now() + timedelta(seconds=31))
    assert len(seen) == 2


def test_status_reports_staleness():
    ticker = Ticker(recover=False)
    assert ticker.status()["running"] is False
    ticker.run_once()
    assert ticker.status()["last_tick_age_seconds"] < 2


@pytest.mark.django_db(transaction=True)
def test_the_thread_ticks_and_stops_cleanly():
    junction = make_junction("A", controller_mode="MANUAL")
    age(junction, 60)
    ticker = Ticker(interval=0.02, recover=False)
    ticker.start()
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and pending_command(junction) is None:
            time.sleep(0.02)
        assert pending_command(junction) is not None
        assert ticker.status()["running"] is True
    finally:
        ticker.stop()
    assert ticker.status()["running"] is False
