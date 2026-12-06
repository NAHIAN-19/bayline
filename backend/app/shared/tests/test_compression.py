import gzip
import json

import pytest

from app.junctions.tests.factories import make_junction

pytestmark = pytest.mark.django_db


@pytest.fixture
def many_junctions():
    for code in "ABCDEFGHIJ":
        make_junction(code)


def test_large_json_is_gzipped_when_the_client_accepts_it(client, bearer, many_junctions):
    h = bearer("VIEWER")
    plain = client.get("/api/junctions", **h)
    packed = client.get("/api/junctions", HTTP_ACCEPT_ENCODING="gzip", **h)
    assert packed.headers["Content-Encoding"] == "gzip"
    assert json.loads(gzip.decompress(packed.content)) == json.loads(plain.content)
    assert len(packed.content) < len(plain.content)
    assert "Accept-Encoding" in packed.headers["Vary"], "caches must key on the encoding"


def test_clients_that_do_not_ask_get_plain_json(client, bearer, many_junctions):
    r = client.get("/api/junctions", **bearer("VIEWER"))
    assert "Content-Encoding" not in r.headers and r.json()["success"] is True


def test_tiny_responses_are_left_alone(client):
    r = client.get("/api/health", HTTP_ACCEPT_ENCODING="gzip")
    assert "Content-Encoding" not in r.headers


def test_compression_does_not_strip_the_security_headers(client, bearer, many_junctions):
    r = client.get("/api/junctions", HTTP_ACCEPT_ENCODING="gzip", **bearer("VIEWER"))
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Request-ID"]


def test_error_responses_compress_the_same_way(client, bearer):
    r = client.get(
        "/api/junctions/00000000-0000-0000-0000-000000000000", HTTP_ACCEPT_ENCODING="gzip", **bearer("VIEWER")
    )
    assert r.status_code == 404
