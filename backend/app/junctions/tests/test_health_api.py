import pytest

pytestmark = pytest.mark.django_db


def test_liveness_needs_no_auth(client):
    assert client.get("/api/health").json()["data"] == {"status": "ok"}


def test_readiness_reports_database_and_ticker(client):
    data = client.get("/api/health?check=ready").json()["data"]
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
    r = client.get("/api/health?check=ready")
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
    assert client.get("/api/health?check=ready").json()["data"]["status"] == "degraded"


def test_a_ticker_that_is_switched_off_is_not_an_alarm(client, settings):
    settings.RUN_TICKER = False
    assert client.get("/api/health?check=ready").json()["data"]["status"] == "ok"


def test_one_endpoint_two_depths(client):
    live = client.get("/api/health").json()["data"]
    ready = client.get("/api/health?check=ready").json()["data"]
    assert live == {"status": "ok"}
    assert ready["db"] == "ok" and "ticker" in ready


def test_cache_busting_parameters_are_ignored_but_a_bad_check_is_not(client):
    assert (
        client.get("/api/health?t=12345").status_code == 200
    )  # an uptime pinger adding a cache buster must keep working
    r = client.get("/api/health?check=deep")
    assert r.status_code == 400 and "check" in r.json()["error"]["fields"]


def test_the_old_ready_path_is_gone(client):
    assert client.get("/api/health/ready").status_code == 404


def test_liveness_is_never_rate_limited_but_readiness_is(client, monkeypatch):
    """The platform probe must not be starved by strangers sharing its address; readiness touches the database, so it stays limited."""
    from django.conf import settings

    from app.shared.throttles import ScopedThrottle

    monkeypatch.setattr(ScopedThrottle, "BUCKETS", {**settings.THROTTLE_BUCKETS, "anon": (1, 1)})
    assert [client.get("/api/health").status_code for _ in range(10)] == [200] * 10
    assert client.get("/api/health?check=ready").status_code == 200
    assert client.get("/api/health?check=ready").status_code == 429
