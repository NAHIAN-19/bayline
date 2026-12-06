"""The token bucket as callers experience it: a burst, then a steady rate, with an honest Retry-After."""

import threading
import time

import pytest
from django.conf import settings

from app.shared import throttles
from app.shared.throttles import ScopedThrottle

pytestmark = pytest.mark.django_db


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(throttles.time, "time", c)
    return c


@pytest.fixture
def one_per_second(monkeypatch):
    # 60/min sustained = one token a second, burst of 3
    monkeypatch.setattr(ScopedThrottle, "BUCKETS", {**settings.THROTTLE_BUCKETS, "read": (60, 3)})


def read(client, headers):
    return client.get("/api/auth/me", **headers)


def test_a_burst_then_refusal_then_a_steady_trickle(client, bearer, clock, one_per_second):
    h = bearer("VIEWER")
    assert [read(client, h).status_code for _ in range(4)] == [200, 200, 200, 429]
    clock.now += 1
    assert read(client, h).status_code == 200, "one token has refilled"
    assert read(client, h).status_code == 429
    clock.now += 10
    assert [read(client, h).status_code for _ in range(4)] == [200, 200, 200, 429], "back to a full burst, never more"


def test_retry_after_says_when_one_token_will_exist(client, bearer, clock, one_per_second):
    h = bearer("VIEWER")
    for _ in range(3):
        read(client, h)
    refused = read(client, h)
    assert refused.status_code == 429 and refused.headers["Retry-After"] == "1"
    assert refused.json()["error"]["code"] == "RATE_LIMITED"
    clock.now += 1
    assert read(client, h).status_code == 200


def test_each_caller_has_their_own_bucket(client, bearer, clock, one_per_second):
    a, b = bearer("VIEWER"), bearer("VIEWER")
    for _ in range(3):
        read(client, a)
    assert read(client, a).status_code == 429
    assert read(client, b).status_code == 200


def test_scopes_do_not_share_a_bucket(client, bearer, clock, monkeypatch):
    monkeypatch.setattr(ScopedThrottle, "BUCKETS", {**settings.THROTTLE_BUCKETS, "read": (60, 1), "auth": (60, 5)})
    h = bearer("VIEWER")
    assert read(client, h).status_code == 200 and read(client, h).status_code == 429
    assert client.get("/api/auth/sessions", **h).status_code == 200  # a different scope ("auth")


def test_login_allows_five_quickly_then_slows_to_one_every_twelve_seconds(client, make_user, clock):
    make_user("OPERATOR")
    body = {"email": "operator@example.com", "password": "wrong password here"}
    codes = [client.post("/api/auth/login", body, format="json").status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    clock.now += 12
    assert client.post("/api/auth/login", body, format="json").status_code == 401, "5 per minute = one per 12 s"
    assert client.post("/api/auth/login", body, format="json").status_code == 429


def test_with_two_workers_each_gets_half(client, bearer, clock, monkeypatch):
    monkeypatch.setattr(ScopedThrottle, "BUCKETS", {**settings.THROTTLE_BUCKETS, "read": (60, 6)})
    monkeypatch.setattr(settings, "WEB_CONCURRENCY", 2)
    h = bearer("VIEWER")
    assert [read(client, h).status_code for _ in range(4)] == [200, 200, 200, 429]


def test_threads_cannot_overspend_the_last_tokens(bearer, clock, monkeypatch, client):
    """Many requests at the same instant: exactly `burst` get through, never more (the read-spend-write is one step)."""
    monkeypatch.setattr(ScopedThrottle, "BUCKETS", {**settings.THROTTLE_BUCKETS, "read": (60, 5)})
    h = bearer("VIEWER")
    # exercise the throttle directly: no database, so threads are cheap and truly concurrent
    from types import SimpleNamespace

    from app.accounts.authentication import AuthenticatedUser
    from app.shared.permissions import Principal

    request = SimpleNamespace(user=AuthenticatedUser(Principal("user", 1, role="VIEWER")), META={})
    view = SimpleNamespace(throttle_scope="read")
    barrier, results = threading.Barrier(40), []
    real_take = throttles.take

    def slow_take(*args, **kwargs):  # widen the window between reading the bucket and writing it back
        time.sleep(0.002)
        return real_take(*args, **kwargs)

    monkeypatch.setattr(throttles, "take", slow_take)

    def hit():
        barrier.wait()
        results.append(ScopedThrottle().allow_request(request, view))

    threads = [threading.Thread(target=hit) for _ in range(40)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count(True) == 5
    del h


def _login(client, email, forged_ip):
    return client.post(
        "/api/auth/login",
        {"email": email, "password": "wrong password here"},
        format="json",
        HTTP_X_FORWARDED_FOR=f"{forged_ip}, 203.0.113.9",  # <what the caller claims>, <the address the platform really saw>
    ).status_code


def test_rotating_a_forged_address_does_not_buy_unlimited_guesses_at_one_account(client, make_user, clock, monkeypatch):
    """With TRUSTED_PROXY_COUNT=2 a caller who reaches the origin directly picks the client address. The per-address bucket then
    never runs dry, so a second bucket keyed by the ACCOUNT bounds guessing however the address changes."""
    monkeypatch.setattr(settings, "TRUSTED_PROXY_COUNT", 2)
    make_user("OPERATOR")
    make_user("VIEWER")
    codes = [_login(client, "operator@example.com", f"10.0.0.{i}") for i in range(60)]
    assert 429 in codes, "60 attempts at one account from 60 'different' addresses were never slowed"
    assert codes.count(401) <= settings.THROTTLE_BUCKETS["login_account"][1], (
        "more guesses than the account bucket's burst"
    )
    assert _login(client, "viewer@example.com", "10.0.9.9") == 401, "another account is not affected"


def test_an_honest_user_is_never_slowed_by_the_account_bucket(client, make_user, clock):
    make_user("OPERATOR")
    codes = [
        client.post(
            "/api/auth/login", {"email": "operator@example.com", "password": "wrong password here"}, format="json"
        ).status_code
        for _ in range(5)
    ]
    assert codes == [401] * 5  # the per-address bucket (5) is what an honest typo-ing user meets first
