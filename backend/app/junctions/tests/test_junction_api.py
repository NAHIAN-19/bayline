import uuid

import pytest

from app.junctions.models import Junction
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import settle_green

pytestmark = pytest.mark.django_db

GROUPS = [{"name": "NS", "directions": ["N", "S"]}, {"name": "EW", "directions": ["E", "W"]}]


def create_body(**over):
    return {"code": "B", "name": "Junction B", "phase_groups": GROUPS, **over}


# ---- create
def test_admin_creates_a_junction_starting_all_red(client, bearer):
    r = client.post("/api/junctions", create_body(), format="json", **bearer("ADMIN"))
    assert r.status_code == 201, r.content
    data = r.json()["data"]
    assert data["code"] == "B"
    assert data["state"]["phase"] == "ALL_RED"
    assert set(data["state"]["desired_signals"].values()) == {"RED"}
    assert data["config"]["timings"]["yellow_seconds"] == 5


def test_creation_is_audited(client, bearer):
    r = client.post("/api/junctions", create_body(), format="json", **bearer("ADMIN"))
    jid = r.json()["data"]["id"]
    h = client.get(f"/api/junctions/{jid}/history", **bearer("VIEWER")).json()["data"]
    assert [i["event_type"] for i in h["items"]] == ["JUNCTION_CREATED"]


def test_any_topology_is_accepted(client, bearer):
    groups = [
        {"name": "A", "directions": ["NORTH"]},
        {"name": "B", "directions": ["EAST", "WEST"]},
        {"name": "C", "directions": ["RAMP"]},
    ]
    r = client.post("/api/junctions", create_body(phase_groups=groups), format="json", **bearer("ADMIN"))
    assert r.status_code == 201
    assert set(r.json()["data"]["queues"]) == {"NORTH", "EAST", "WEST", "RAMP"}


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR"])
def test_only_admin_can_create(client, bearer, role):
    r = client.post("/api/junctions", create_body(), format="json", **bearer(role))
    assert r.status_code == 403
    assert Junction.objects.count() == 0


def test_create_requires_authentication(client):
    assert client.post("/api/junctions", create_body(), format="json").status_code == 401


@pytest.mark.parametrize(
    "mutation",
    [
        {"yellow_seconds": 4},  # below the mandatory clearance
        {"all_red_seconds": 1},
        {"min_green_seconds": 30, "max_green_seconds": 10},
        {"surprise": 1},  # unknown key inside timings
    ],
)
def test_unsafe_or_unknown_timings_are_rejected(client, bearer, mutation):
    r = client.post("/api/junctions", create_body(timings=mutation), format="json", **bearer("ADMIN"))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert Junction.objects.count() == 0


@pytest.mark.parametrize(
    "body",
    [
        create_body(phase_groups=[GROUPS[0]]),  # one group cannot conflict
        create_body(
            phase_groups=[{"name": "A", "directions": ["N"]}, {"name": "B", "directions": ["N"]}]
        ),  # shared direction
        create_body(code="b"),
        create_body(code="B\n"),  # trailing newline must not slip through
        create_body(extra="x"),
        create_body(phase_groups="NS"),
    ],
)
def test_malformed_topology_is_rejected(client, bearer, body):
    r = client.post("/api/junctions", body, format="json", **bearer("ADMIN"))
    assert r.status_code == 400
    assert Junction.objects.count() == 0


def test_duplicate_code_is_a_field_error_not_a_500(client, bearer):
    make_junction("B")
    r = client.post("/api/junctions", create_body(), format="json", **bearer("ADMIN"))
    assert r.status_code == 400
    assert "code" in r.json()["error"]["fields"]


# ---- list / snapshot
def test_list_shows_junctions_to_a_viewer(client, bearer):
    make_junction("A")
    make_junction("B")
    r = client.get("/api/junctions", **bearer("VIEWER"))
    assert r.status_code == 200
    assert sorted(j["code"] for j in r.json()["data"]) == ["A", "B"]


def test_snapshot_has_desired_and_actual_signals(client, bearer):
    j = make_junction("A")
    d = client.get(f"/api/junctions/{j.pk}", **bearer("VIEWER")).json()["data"]
    assert (
        d["state"]["desired_signals"]
        == d["state"]["actual_signals"]
        == {"N": "RED", "S": "RED", "E": "RED", "W": "RED"}
    )
    assert d["state"]["alerts"] == []
    assert d["server_time"]


def test_unknown_junction_is_404_and_malformed_id_does_not_route(client, bearer):
    assert client.get(f"/api/junctions/{uuid.uuid4()}", **bearer("VIEWER")).status_code == 404
    assert client.get("/api/junctions/not-a-uuid", **bearer("VIEWER")).status_code == 404


def test_reads_require_authentication(client):
    j = make_junction("A")
    for url in ("/api/junctions", f"/api/junctions/{j.pk}", f"/api/junctions/{j.pk}/history"):
        assert client.get(url).status_code == 401


def test_a_stalled_ticker_self_corrects_on_read(client, bearer, monkeypatch):
    """If nothing ticked for a while, reading the snapshot advances the overdue deadline (ADR-004)."""
    from datetime import timedelta

    from django.utils import timezone

    from app.junctions.models import ControllerCommand

    j = make_junction("A")
    from app.junctions import services

    future = timezone.now() + timedelta(seconds=10)
    services.junction_snapshot(junction_id=j.pk, now=future)
    assert ControllerCommand.objects.filter(junction=j, status="PENDING").count() == 1


# ---- history
def test_history_lists_events_newest_first_with_filters_and_paging(client, bearer):
    j = make_junction("A")
    settle_green(j)
    h = bearer("VIEWER")
    full = client.get(f"/api/junctions/{j.pk}/history", **h).json()["data"]
    ids = [i["id"] for i in full["items"]]
    assert ids == sorted(ids, reverse=True) and len(ids) >= 2
    only = client.get(f"/api/junctions/{j.pk}/history?event_type=CONTROLLER_ACK", **h).json()["data"]
    assert only["items"] and {i["event_type"] for i in only["items"]} == {"CONTROLLER_ACK"}
    page = client.get(f"/api/junctions/{j.pk}/history?limit=1", **h).json()["data"]
    assert len(page["items"]) == 1 and page["next_cursor"] == page["items"][0]["id"]
    nxt = client.get(f"/api/junctions/{j.pk}/history?limit=1&cursor={page['next_cursor']}", **h).json()["data"]
    assert nxt["items"][0]["id"] < page["items"][0]["id"]


@pytest.mark.parametrize(
    "qs",
    [
        "event_type=NOPE",
        "mode=SIDEWAYS",
        "limit=0",
        "limit=201",
        "limit=abc",
        "from=2026-01-01T00:00:00",
        "from=2026-02-01T00:00:00Z&to=2026-01-01T00:00:00Z",
        "bogus=1",
        "cursor=-1",
        "direction=n",
    ],
)
def test_history_rejects_bad_filters(client, bearer, qs):
    j = make_junction("A")
    r = client.get(f"/api/junctions/{j.pk}/history?{qs}", **bearer("VIEWER"))
    assert r.status_code == 400, qs


def test_history_of_unknown_junction_is_404(client, bearer):
    assert client.get(f"/api/junctions/{uuid.uuid4()}/history", **bearer("VIEWER")).status_code == 404


def test_history_has_no_write_methods(client, bearer):
    j = make_junction("A")
    for method in ("post", "put", "patch", "delete"):
        r = getattr(client, method)(f"/api/junctions/{j.pk}/history", **bearer("ADMIN"))
        assert r.status_code == 405


# ------------------------------------------------------------------------- list: search, filter, sort
@pytest.fixture
def fleet():
    from app.junctions.tests.factories import make_junction

    make_junction("GATE", name="North Gate")
    make_junction("DOCK", name="Loading Dock")
    make_junction("YARD", name="Yard Crossing")


def codes(r):
    return [j["code"] for j in r.json()["data"]]


def test_list_defaults_to_code_order(client, bearer, fleet):
    assert codes(client.get("/api/junctions", **bearer("VIEWER"))) == ["DOCK", "GATE", "YARD"]


def test_list_search_matches_code_or_name_ignoring_case(client, bearer, fleet):
    h = bearer("VIEWER")
    assert codes(client.get("/api/junctions?search=gate", **h)) == ["GATE"]
    assert codes(client.get("/api/junctions?search=CROSS", **h)) == ["YARD"]
    assert codes(client.get("/api/junctions?search=zzz", **h)) == []
    assert codes(client.get("/api/junctions?search=%25", **h)) == [], "% is a plain character, not a wildcard"


def test_list_sort_and_limit(client, bearer, fleet):
    h = bearer("VIEWER")
    assert codes(client.get("/api/junctions?sort=-code", **h)) == ["YARD", "GATE", "DOCK"]
    assert codes(client.get("/api/junctions?sort=name", **h)) == ["DOCK", "GATE", "YARD"]  # Loading, North, Yard
    assert codes(client.get("/api/junctions?sort=-name&limit=2", **h)) == ["YARD", "GATE"]


def test_list_filters_by_mode_and_controller_status(client, bearer, fleet):
    from app.junctions.models import JunctionState

    JunctionState.objects.filter(junction__code="DOCK").update(controller_status="ONLINE")
    h = bearer("VIEWER")
    assert codes(client.get("/api/junctions?controller_status=ONLINE", **h)) == ["DOCK"]
    assert codes(client.get("/api/junctions?mode=AUTOMATIC", **h)) == ["DOCK", "GATE", "YARD"]
    assert codes(client.get("/api/junctions?mode=MANUAL", **h)) == []


@pytest.mark.parametrize(
    "query", ["sort=secret", "mode=BOGUS", "controller_status=x", "limit=0", "limit=101", "unknown=1", "sort=-nope"]
)
def test_list_rejects_bad_queries(client, bearer, query):
    assert client.get(f"/api/junctions?{query}", **bearer("VIEWER")).status_code == 400
