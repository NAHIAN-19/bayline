"""History: search, actor filter and sort order, with cursors that work both ways."""

import pytest

from app.audit.models import AuditLog
from app.junctions.tests.factories import make_junction

pytestmark = pytest.mark.django_db


@pytest.fixture
def junction():
    return make_junction("A")


@pytest.fixture
def log(junction):
    rows = [
        ("VEHICLE_ARRIVED", "N", "DEVICE", "device:1", {"vehicle_id": "TRUCK-7", "vehicle_type": "TRUCK"}),
        ("VEHICLE_ARRIVED", "E", "DEVICE", "device:1", {"vehicle_id": "FORK-2", "vehicle_type": "FORKLIFT"}),
        ("COMMAND_ACCEPTED", "E", "OPERATOR", "user:9", {"type": "MANUAL_GREEN_REQUEST"}),
        ("PHASE_CHANGED", None, "SYSTEM", None, {"to": "YELLOW"}),
        ("VEHICLE_CLEARED", "N", "DEVICE", "device:1", {"vehicle_id": "TRUCK-7"}),
    ]
    for i, (kind, direction, actor, actor_id, payload) in enumerate(rows):
        AuditLog.objects.create(
            junction=junction,
            event_type=kind,
            direction=direction,
            mode="AUTOMATIC",
            actor_type=actor,
            actor_id=actor_id,
            state_version=i,
            payload=payload,
        )


def get(client, headers, junction, query=""):
    return client.get(f"/api/junctions/{junction.pk}/history?{query}", **headers)


def kinds(r):
    return [i["event_type"] for i in r.json()["data"]["items"]]


def test_default_order_is_newest_first(client, bearer, junction, log):
    assert kinds(get(client, bearer("VIEWER"), junction))[0] == "VEHICLE_CLEARED"


def test_oldest_first(client, bearer, junction, log):
    r = get(client, bearer("VIEWER"), junction, "sort=oldest")
    assert kinds(r) == ["VEHICLE_ARRIVED", "VEHICLE_ARRIVED", "COMMAND_ACCEPTED", "PHASE_CHANGED", "VEHICLE_CLEARED"]


def test_cursor_walks_the_whole_log_without_gaps_or_repeats_in_both_orders(client, bearer, junction, log):
    h = bearer("VIEWER")
    for order in ("newest", "oldest"):
        seen, cursor = [], None
        while True:
            q = f"sort={order}&limit=2" + (f"&cursor={cursor}" if cursor else "")
            data = get(client, h, junction, q).json()["data"]
            seen += [i["id"] for i in data["items"]]
            cursor = data["next_cursor"]
            if not cursor:
                break
        assert len(seen) == 5 and len(set(seen)) == 5
        assert seen == sorted(seen, reverse=(order == "newest"))


def test_search_finds_a_vehicle_in_the_event_details(client, bearer, junction, log):
    r = get(client, bearer("VIEWER"), junction, "search=truck-7")
    assert kinds(r) == ["VEHICLE_CLEARED", "VEHICLE_ARRIVED"]


def test_search_also_matches_event_type_direction_and_actor(client, bearer, junction, log):
    h = bearer("VIEWER")
    assert kinds(get(client, h, junction, "search=phase")) == ["PHASE_CHANGED"]
    assert kinds(get(client, h, junction, "search=user:9")) == ["COMMAND_ACCEPTED"]
    assert set(kinds(get(client, h, junction, "search=forklift"))) == {"VEHICLE_ARRIVED"}


def test_search_treats_wildcards_literally(client, bearer, junction, log):
    h = bearer("VIEWER")
    assert kinds(get(client, h, junction, "search=%25")) == []
    # "VEHICL_" would match "VEHICLE_ARRIVED" if "_" were a one-character wildcard; literally it appears nowhere
    assert kinds(get(client, h, junction, "search=VEHICL_")) == []
    assert len(kinds(get(client, h, junction, "search=VEHICLE_ARRIVED"))) == 2


def test_actor_type_filter_and_it_combines_with_the_others(client, bearer, junction, log):
    h = bearer("VIEWER")
    assert kinds(get(client, h, junction, "actor_type=SYSTEM")) == ["PHASE_CHANGED"]
    assert kinds(get(client, h, junction, "actor_type=DEVICE&direction=N&search=truck")) == [
        "VEHICLE_CLEARED",
        "VEHICLE_ARRIVED",
    ]
    assert kinds(get(client, h, junction, "actor_type=DEVICE&event_type=PHASE_CHANGED")) == []


def test_search_is_scoped_to_this_junction(client, bearer, junction, log):
    other = make_junction("B")
    AuditLog.objects.create(
        junction=other,
        event_type="VEHICLE_ARRIVED",
        actor_type="DEVICE",
        state_version=1,
        payload={"vehicle_id": "TRUCK-7"},
    )
    assert len(kinds(get(client, bearer("VIEWER"), junction, "search=TRUCK-7"))) == 2


@pytest.mark.parametrize("query", ["sort=random", "actor_type=ROBOT", "search=" + "x" * 81, "limit=0", "bogus=1"])
def test_bad_history_queries_are_400(client, bearer, junction, log, query):
    assert get(client, bearer("VIEWER"), junction, query).status_code == 400
