"""Hostile-client behaviour that is not specific to one endpoint: bodies, headers, throttling, CORS, information leaks."""

import json
import uuid

import pytest
from django.utils import timezone

from app.junctions.tests.factories import make_junction
from app.shared.throttles import ScopedThrottle

pytestmark = pytest.mark.django_db


@pytest.fixture
def junction():
    return make_junction("A", controller_mode="MANUAL")


def raw_post(client, url, body, headers, content_type="application/json"):
    return client.post(url, data=body, content_type=content_type, **headers)


# ---------------------------------------------------------------- hostile bodies
@pytest.mark.parametrize(
    "body",
    [
        "{" * 4000,  # truncated and absurdly nested
        '{"type":'
        + "[" * 7000
        + "]" * 7000
        + "}",  # parses fine, then blows the stack when a field stringifies it (14 KB)
        '{"type": NaN}',  # not valid JSON
        '{"type": Infinity}',
        "[1, 2, 3]",  # not an object
        '"just a string"',
        "null",
        "",
    ],
)
def test_hostile_json_is_a_400_never_a_500(client, bearer, junction, body):
    r = raw_post(client, f"/api/junctions/{junction.pk}/commands", body, bearer("OPERATOR"))
    assert r.status_code == 400, (body[:30], r.status_code)
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_a_body_over_16kb_is_refused_before_parsing(client, bearer, junction):
    r = raw_post(
        client, f"/api/junctions/{junction.pk}/commands", json.dumps({"type": "x" * 20_000}), bearer("OPERATOR")
    )
    assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_a_non_json_content_type_is_415(client, bearer, junction):
    r = raw_post(
        client,
        f"/api/junctions/{junction.pk}/commands",
        "type=RETURN_TO_AUTOMATIC",
        bearer("OPERATOR"),
        "application/x-www-form-urlencoded",
    )
    assert r.status_code == 415 and r.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"


def test_wrong_methods_get_the_envelope_and_an_allow_header(client, bearer, junction):
    r = client.put(f"/api/junctions/{junction.pk}", {}, format="json", **bearer("ADMIN"))
    assert r.status_code == 405 and r.json()["error"]["code"] == "METHOD_NOT_ALLOWED" and "GET" in r.headers["Allow"]


def test_a_huge_integer_or_float_is_rejected_not_computed(client, bearer, junction):
    for value in (10**400, 1e308, -1):
        body = {
            "event_id": str(uuid.uuid4()),
            "junction_id": str(junction.pk),
            "direction": "N",
            "vehicle_id": "V",
            "vehicle_type": "TRUCK",
            "event_type": "VEHICLE_ARRIVED",
            "sequence_no": value,
            "timestamp": timezone.now().isoformat(),
        }
        assert client.post("/api/telemetry/events", body, format="json", **bearer("OPERATOR")).status_code == 400


# ---------------------------------------------------------------- headers
def test_a_hostile_request_id_is_replaced_not_reflected(client):
    for bad in ("x\r\nSet-Cookie: pwned=1", "<script>alert(1)</script>", "a" * 500):
        r = client.get("/api/health", HTTP_X_REQUEST_ID=bad)
        assert r.headers["X-Request-ID"] != bad and "pwned" not in str(r.headers)
        uuid.UUID(r.headers["X-Request-ID"])


def test_a_safe_request_id_is_kept_for_correlation(client):
    assert client.get("/api/health", HTTP_X_REQUEST_ID="trace-123").headers["X-Request-ID"] == "trace-123"


def test_every_api_response_carries_the_security_headers(client, bearer, junction):
    for response in (
        client.get("/api/health"),
        client.get(f"/api/junctions/{junction.pk}", **bearer("VIEWER")),
        client.get("/api/nope"),
    ):
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Cache-Control"] == "no-store"
        assert "default-src 'none'" in response.headers["Content-Security-Policy"]


def test_error_bodies_never_leak_internals(client, bearer, junction, monkeypatch):
    from app.junctions import services

    def boom(*a, **k):
        raise RuntimeError("secret table junctions_junction password=hunter2 /home/nahian19/dev")

    monkeypatch.setattr(services, "junction_snapshot", boom)
    r = client.get(f"/api/junctions/{junction.pk}", **bearer("VIEWER"))
    assert r.status_code == 500
    text = r.content.decode()
    assert (
        "hunter2" not in text and "junctions_junction" not in text and "/home/" not in text and "Traceback" not in text
    )
    assert r.json()["error"]["extra"]["request_id"] == r.headers["X-Request-ID"], (
        "the client can quote the id for support"
    )


# ---------------------------------------------------------------- CORS
def test_cors_allows_only_listed_origins_with_credentials(client, settings):
    settings.CORS_ALLOWED_ORIGINS = ["https://console.example"]
    ok = client.options(
        "/api/auth/refresh", HTTP_ORIGIN="https://console.example", HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST"
    )
    assert ok.headers["Access-Control-Allow-Origin"] == "https://console.example"
    assert ok.headers["Access-Control-Allow-Credentials"] == "true"
    evil = client.options(
        "/api/auth/refresh", HTTP_ORIGIN="https://evil.example", HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST"
    )
    assert "Access-Control-Allow-Origin" not in evil.headers


# ---------------------------------------------------------------- throttling
@pytest.fixture
def tight_rates(monkeypatch):
    from django.conf import settings

    # burst 3: three calls go through at once, the fourth is refused (the refill is far too slow to matter in a test)
    monkeypatch.setattr(
        ScopedThrottle,
        "BUCKETS",
        {**settings.THROTTLE_BUCKETS, "command": (3, 3), "telemetry": (3, 3), "read": (3, 3)},
    )


def test_commands_are_rate_limited_per_user_with_retry_after(client, bearer, junction, tight_rates):
    noisy, calm = bearer("OPERATOR"), bearer("OPERATOR")
    url = f"/api/junctions/{junction.pk}/commands"
    codes = [client.post(url, {"type": "RETURN_TO_AUTOMATIC"}, format="json", **noisy).status_code for _ in range(5)]
    assert codes[:3] != [429] * 3 and codes[3:] == [429, 429]
    limited = client.post(url, {"type": "RETURN_TO_AUTOMATIC"}, format="json", **noisy)
    assert limited.json()["error"]["code"] == "RATE_LIMITED" and int(limited.headers["Retry-After"]) > 0
    assert client.post(url, {"type": "RETURN_TO_AUTOMATIC"}, format="json", **calm).status_code != 429, (
        "limits are per principal"
    )


def test_invalid_requests_count_against_the_limit_too(client, bearer, junction, tight_rates):
    h = bearer("OPERATOR")
    for _ in range(3):
        assert client.post("/api/telemetry/events", {}, format="json", **h).status_code == 400
    assert client.post("/api/telemetry/events", {}, format="json", **h).status_code == 429


def test_the_throttle_runs_before_any_junction_work(client, bearer, junction, tight_rates, django_assert_num_queries):
    """A throttled request costs only the one authentication lookup (the throttle is keyed by who is calling)."""
    h = bearer("VIEWER")
    for _ in range(3):
        client.get(f"/api/junctions/{junction.pk}", **h)
    with django_assert_num_queries(1):
        assert client.get(f"/api/junctions/{junction.pk}", **h).status_code == 429


def test_unauthenticated_requests_are_rejected_before_the_throttle_counter_for_a_user(client, junction):
    assert client.get(f"/api/junctions/{junction.pk}").status_code == 401
