"""Query budgets (docs/08) and N+1 guards. Counted on committed rows (transaction=True) and without the BEGIN/COMMIT
bookkeeping statements, so the numbers mean "queries the code chose to run". A request signed in as a person includes ONE
authentication query (session + account + token_version in a single join, ADR-007); a device-key request has its own key lookup."""

import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from app.accounts.models import User
from app.audit.models import AuditLog
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import pending_command, settle_green
from app.telemetry.models import VehicleTrack

pytestmark = pytest.mark.django_db(transaction=True)

BOOKKEEPING = ("BEGIN", "COMMIT", "SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK")


def queries(call):
    with CaptureQueriesContext(connection) as ctx:
        response = call()
    real = [q["sql"] for q in ctx.captured_queries if not q["sql"].startswith(BOOKKEEPING)]
    return response, len(real)


def telemetry(junction, **over):
    return {
        "event_id": str(uuid.uuid4()),
        "junction_id": str(junction.pk),
        "direction": "N",
        "vehicle_id": "T1",
        "vehicle_type": "TRUCK",
        "event_type": "VEHICLE_ARRIVED",
        "sequence_no": 1,
        "timestamp": timezone.now().isoformat(),
        **over,
    }


@pytest.fixture
def green():
    junction = make_junction("A", controller_mode="MANUAL")
    settle_green(junction)
    return junction


def test_budget_junction_list(client, bearer, green):
    auth = bearer("VIEWER")
    r, n = queries(lambda: client.get("/api/junctions", **auth))
    assert r.status_code == 200 and n <= 2, n


def test_budget_junction_snapshot(client, bearer, green):
    auth = bearer("VIEWER")
    r, n = queries(lambda: client.get(f"/api/junctions/{green.pk}", **auth))
    assert r.status_code == 200 and n <= 3, n


def test_budget_history_page(client, bearer, green):
    auth = bearer("VIEWER")
    r, n = queries(lambda: client.get(f"/api/junctions/{green.pk}/history", **auth))
    assert r.status_code == 200 and n <= 3, n


def test_budget_telemetry_event(client, bearer, green):
    auth = bearer("OPERATOR")
    r, n = queries(lambda: client.post("/api/telemetry/events", telemetry(green), format="json", **auth))
    assert r.status_code == 201 and n <= 8, n


def test_budget_telemetry_duplicate_is_cheaper(client, bearer, green):
    h, body = bearer("OPERATOR"), telemetry(green)
    client.post("/api/telemetry/events", body, format="json", **h)
    r, n = queries(lambda: client.post("/api/telemetry/events", body, format="json", **h))
    assert r.status_code == 200 and n <= 3, n


def test_budget_command(client, bearer, green):
    auth = bearer("OPERATOR")
    body = {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}
    r, n = queries(lambda: client.post(f"/api/junctions/{green.pk}/commands", body, format="json", **auth))
    assert r.status_code == 202 and n <= 8, n


def test_budget_controller_ack(client, bearer, green):
    h = bearer("OPERATOR")
    client.post(
        f"/api/junctions/{green.pk}/commands", {"type": "MANUAL_GREEN_REQUEST", "direction": "E"}, format="json", **h
    )
    body = {"junction_id": str(green.pk), "command_id": pending_command(green).pk, "result": "ACK"}
    r, n = queries(lambda: client.post("/api/controller/ack", body, format="json", **h))
    assert r.status_code == 200 and n <= 7, n


def test_budget_login(client, make_user):
    make_user("OPERATOR", email="budget@example.com", password="correct horse battery staple")
    body = {"email": "budget@example.com", "password": "correct horse battery staple"}
    r, n = queries(lambda: client.post("/api/auth/login", body, format="json"))
    assert r.status_code == 200 and n <= 3, n


def test_jwt_authentication_costs_no_queries(client, bearer):
    headers = bearer("VIEWER")
    _, with_auth = queries(lambda: client.get("/api/health?check=ready", **headers))
    _, without = queries(lambda: client.get("/api/health?check=ready"))
    assert with_auth == without


# ---- N+1 guards: the count must not grow with the data
def test_listing_junctions_does_not_scale_with_junction_count(client, bearer):
    h = bearer("VIEWER")
    make_junction("A")
    _, one = queries(lambda: client.get("/api/junctions", **h))
    for code in "BCDEFGH":
        make_junction(code)
    r, many = queries(lambda: client.get("/api/junctions", **h))
    assert len(r.json()["data"]) == 8 and many == one


def test_snapshot_does_not_scale_with_queued_vehicles(client, bearer, green):
    h = bearer("VIEWER")
    _, empty = queries(lambda: client.get(f"/api/junctions/{green.pk}", **h))
    VehicleTrack.objects.bulk_create(
        VehicleTrack(
            junction=green,
            vehicle_id=f"V{i}",
            direction="N" if i % 2 else "E",
            vehicle_type="TRUCK",
            present=True,
            last_seq=1,
            arrived_at=timezone.now(),
        )
        for i in range(200)
    )
    r, loaded = queries(lambda: client.get(f"/api/junctions/{green.pk}", **h))
    assert r.json()["data"]["queues"]["N"]["count"] == 100 and loaded == empty


def test_history_does_not_scale_with_rows(client, bearer, green):
    h = bearer("VIEWER")
    _, few = queries(lambda: client.get(f"/api/junctions/{green.pk}/history?limit=5", **h))
    AuditLog.objects.bulk_create(
        AuditLog(
            junction=green,
            event_type="VEHICLE_ARRIVED",
            direction="N",
            mode="AUTOMATIC",
            actor_type="SYSTEM",
            state_version=1,
            payload={},
        )
        for _ in range(150)
    )
    r, many = queries(lambda: client.get(f"/api/junctions/{green.pk}/history?limit=200", **h))
    assert len(r.json()["data"]["items"]) >= 150 and many == few


def test_ingesting_into_a_busy_junction_costs_the_same(client, bearer, green):
    h = bearer("OPERATOR")
    _, first = queries(
        lambda: client.post("/api/telemetry/events", telemetry(green, vehicle_id="A1"), format="json", **h)
    )
    for i in range(30):
        client.post("/api/telemetry/events", telemetry(green, vehicle_id=f"B{i}"), format="json", **h)
    _, later = queries(
        lambda: client.post("/api/telemetry/events", telemetry(green, vehicle_id="C1"), format="json", **h)
    )
    assert later <= first


def test_user_model_unused_import_guard():
    assert User  # keeps the import honest for linters when fixtures change
