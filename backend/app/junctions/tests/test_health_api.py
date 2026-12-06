import pytest

pytestmark = pytest.mark.django_db


def test_liveness_needs_no_auth(client):
    assert client.get("/api/health").json()["data"] == {"status": "ok"}


def test_readiness_reports_database_and_ticker(client):
    data = client.get("/api/health/ready").json()["data"]
    assert data["db"] == "ok"
    assert set(data["ticker"]) >= {"running", "recovered", "last_tick_age_seconds", "consecutive_errors"}


def test_a_dead_ticker_is_reported_as_degraded_not_hidden(client, monkeypatch, settings):
    from app.junctions.ticker import ticker

    settings.RUN_TICKER = True
    monkeypatch.setattr(
        ticker,
        "status",
        lambda: {
            "running": False,
            "recovered": False,
            "ticks": 0,
            "last_tick_age_seconds": None,
            "consecutive_errors": 0,
            "last_error": None,
        },
    )
    r = client.get("/api/health/ready")
    assert r.status_code == 200, "a stalled ticker must not take the API (and its self-correcting reads) offline"
    assert r.json()["data"]["status"] == "degraded"


def test_a_stale_ticker_is_degraded(client, monkeypatch, settings):
    from app.junctions.ticker import ticker

    settings.RUN_TICKER = True
    monkeypatch.setattr(
        ticker,
        "status",
        lambda: {
            "running": True,
            "recovered": True,
            "ticks": 9,
            "last_tick_age_seconds": 60.0,
            "consecutive_errors": 0,
            "last_error": None,
        },
    )
    assert client.get("/api/health/ready").json()["data"]["status"] == "degraded"


def test_a_ticker_that_is_switched_off_is_not_an_alarm(client, settings):
    settings.RUN_TICKER = False
    assert client.get("/api/health/ready").json()["data"]["status"] == "ok"
