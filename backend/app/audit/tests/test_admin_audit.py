"""Every administrative change is written to an append-only log that only administrators can read."""

import json
import uuid

import pytest

from app.accounts.models import User
from app.accounts.services import _issue
from app.audit.models import AdminAuditEntry
from app.junctions.tests.factories import make_junction
from app.junctions.tests.helpers import ack_pending, settle_green
from app.shared.models import ImmutableRecordError

pytestmark = pytest.mark.django_db

PW = "correct horse battery staple"


def headers_for(user):
    return {"HTTP_AUTHORIZATION": f"Bearer {_issue(user).access}"}


@pytest.fixture
def admin(make_user):
    return make_user("ADMIN", email="root@example.com")


@pytest.fixture
def ah(admin):
    return headers_for(admin)


def entries(**filters):
    return list(AdminAuditEntry.objects.filter(**filters).order_by("id"))


def last():
    return AdminAuditEntry.objects.order_by("-id").first()


# ------------------------------------------------------------------------------------------------- users
def test_creating_a_user_is_recorded_with_who_and_what(client, admin, ah):
    r = client.post(
        "/api/users",
        {"email": "amy@example.com", "password": "a long passphrase 42", "role": "OPERATOR"},
        format="json",
        **ah,
    )
    assert r.status_code == 201
    e = last()
    assert (e.action, e.target_type, e.target_label) == ("USER_CREATED", "USER", "amy@example.com")
    assert e.target_id == str(r.json()["data"]["id"])
    assert e.actor_id == admin.pk
    assert e.detail == {"role": "OPERATOR"}


def test_a_role_change_records_before_and_after(client, ah, make_user):
    amy = make_user("VIEWER", email="amy@example.com")
    client.patch(f"/api/users/{amy.pk}", {"role": "OPERATOR"}, format="json", **ah)
    e = last()
    assert e.action == "USER_UPDATED" and e.target_label == "amy@example.com"
    assert e.detail["changes"]["role"] == {"from": "VIEWER", "to": "OPERATOR"}


def test_deactivation_is_recorded(client, ah, make_user):
    amy = make_user("VIEWER", email="amy@example.com")
    client.patch(f"/api/users/{amy.pk}", {"is_active": False}, format="json", **ah)
    assert last().detail["changes"]["is_active"] == {"from": True, "to": False}


def test_a_password_reset_is_recorded_but_never_the_password(client, ah, make_user):
    amy = make_user("VIEWER", email="amy@example.com")
    client.patch(f"/api/users/{amy.pk}", {"password": "brand new passphrase 77"}, format="json", **ah)
    e = last()
    assert e.detail["changes"]["password"] == "reset"
    assert "brand new passphrase" not in json.dumps(e.detail)


def test_the_new_users_password_is_never_stored_either(client, ah):
    client.post("/api/users", {"email": "amy@example.com", "password": "a long passphrase 42"}, format="json", **ah)
    assert "passphrase" not in json.dumps(last().detail) + last().target_label


def test_signing_a_user_out_is_recorded_with_the_count(client, ah, make_user):
    amy = make_user("OPERATOR", email="amy@example.com")
    _issue(amy)
    client.post(f"/api/users/{amy.pk}/sign-out", **ah)
    e = last()
    assert e.action == "USER_SIGNED_OUT" and e.detail == {"sessions_ended": 1}


def test_changes_that_change_nothing_leave_no_entry(client, ah, make_user):
    amy = make_user("VIEWER", email="amy@example.com")
    client.patch(f"/api/users/{amy.pk}", {"role": "VIEWER", "is_active": True}, format="json", **ah)
    assert not AdminAuditEntry.objects.exists()


def test_a_refused_request_leaves_no_entry(client, admin, ah, make_user):
    make_user("VIEWER", email="amy@example.com")
    client.post(
        "/api/users", {"email": "AMY@example.com", "password": "a long passphrase 42"}, format="json", **ah
    )  # duplicate
    client.patch(f"/api/users/{admin.pk}", {"role": "VIEWER"}, format="json", **ah)  # self
    client.post("/api/users", {"email": "x@example.com", "password": "short"}, format="json", **ah)  # weak password
    assert not AdminAuditEntry.objects.exists()


def test_the_entry_carries_the_request_id_for_log_correlation(client, ah):
    client.post(
        "/api/users",
        {"email": "amy@example.com", "password": "a long passphrase 42"},
        format="json",
        HTTP_X_REQUEST_ID=str(uuid.uuid4()),
        **ah,
    )
    assert last().correlation_id is not None


# ------------------------------------------------------------------------------------------------ devices
def test_device_lifecycle_is_recorded_without_any_key(client, ah):
    r = client.post("/api/devices", {"name": "gate-sensor", "scope": "TELEMETRY"}, format="json", **ah)
    device_id, key = r.json()["data"]["id"], r.json()["data"]["key"]
    client.patch(f"/api/devices/{device_id}", {"is_active": False}, format="json", **ah)
    client.post(f"/api/devices/{device_id}/rotate-key", **ah)
    got = entries(target_type="DEVICE")
    assert [e.action for e in got] == ["DEVICE_CREATED", "DEVICE_UPDATED", "DEVICE_KEY_ROTATED"]
    assert all(e.target_label == "gate-sensor" for e in got)
    assert got[0].detail == {"scope": "TELEMETRY"}
    assert got[1].detail["changes"]["is_active"] == {"from": True, "to": False}
    dump = json.dumps([e.detail for e in got])
    assert key not in dump and "bl_" not in dump


# ----------------------------------------------------------------------------------------------- junctions
def test_junction_changes_are_recorded(client, ah):
    r = client.post(
        "/api/junctions",
        {
            "code": "B",
            "name": "Junction B",
            "phase_groups": [{"name": "NS", "directions": ["N", "S"]}, {"name": "EW", "directions": ["E", "W"]}],
        },
        format="json",
        **ah,
    )
    jid = r.json()["data"]["id"]
    client.patch(f"/api/junctions/{jid}", {"name": "Gate B"}, format="json", **ah)
    got = entries(target_type="JUNCTION")
    assert [e.action for e in got] == ["JUNCTION_CREATED", "JUNCTION_UPDATED"]
    assert got[0].target_label == "B" and got[0].target_id == jid
    assert got[1].detail["changes"]["name"] == {"from": "Junction B", "to": "Gate B"}


def test_taking_a_junction_out_of_service_is_recorded_whoever_does_it(client, bearer):
    j = make_junction("A", controller_mode="MANUAL")
    settle_green(j)
    client.put(
        f"/api/junctions/{j.pk}/status",
        {"status": "OUT_OF_SERVICE", "reason": "accident"},
        format="json",
        **bearer("OPERATOR"),
    )
    ack_pending(j)
    client.put(f"/api/junctions/{j.pk}/status", {"status": "ACTIVE"}, format="json", **bearer("OPERATOR"))
    got = entries(target_type="JUNCTION")
    assert [e.action for e in got] == ["JUNCTION_STATUS_CHANGED", "JUNCTION_STATUS_CHANGED"]
    assert got[0].detail == {"from": "ACTIVE", "to": "OUT_OF_SERVICE", "reason": "accident"}
    assert got[1].detail == {"from": "OUT_OF_SERVICE", "to": "ACTIVE"}


# ------------------------------------------------------------------------------------------ append only
def test_entries_cannot_be_changed_or_deleted():
    e = AdminAuditEntry.objects.create(
        action="USER_CREATED", target_type="USER", target_id="1", target_label="x", detail={}
    )
    e.detail = {"edited": True}
    with pytest.raises(ImmutableRecordError):
        e.save()
    with pytest.raises(ImmutableRecordError):
        e.delete()
    with pytest.raises(ImmutableRecordError):
        AdminAuditEntry.objects.all().update(action="X")


def test_the_database_refuses_it_too():
    from django.db import connection, transaction
    from django.db.utils import IntegrityError

    AdminAuditEntry.objects.create(
        action="USER_CREATED", target_type="USER", target_id="1", target_label="x", detail={}
    )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE audit_adminauditentry SET action = 'X'")
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("DELETE FROM audit_adminauditentry")


# ----------------------------------------------------------------------------------------------- reading
@pytest.fixture
def busy(client, ah, make_user):
    client.post(
        "/api/users",
        {"email": "amy@example.com", "password": "a long passphrase 42", "role": "OPERATOR"},
        format="json",
        **ah,
    )
    client.post("/api/devices", {"name": "gate-sensor", "scope": "TELEMETRY"}, format="json", **ah)
    bob = client.post(
        "/api/users", {"email": "bob@example.com", "password": "a long passphrase 42"}, format="json", **ah
    ).json()["data"]
    client.patch(f"/api/users/{bob['id']}", {"role": "OPERATOR"}, format="json", **ah)


def actions(r):
    assert r.status_code == 200, r.content
    return [i["action"] for i in r.json()["data"]["items"]]


def test_the_log_is_newest_first_with_a_total(client, ah, busy):
    r = client.get("/api/audit-log", **ah)
    assert actions(r) == ["USER_UPDATED", "USER_CREATED", "DEVICE_CREATED", "USER_CREATED"]
    data = r.json()["data"]
    assert data["total"] == 4 and data["limit"] == 50 and data["offset"] == 0
    item = data["items"][0]
    assert set(item) >= {"id", "occurred_at", "action", "target_type", "target_id", "target_label", "detail", "actor"}
    assert item["actor"] == {"id": User.objects.get(email="root@example.com").pk, "email": "root@example.com"}


def test_filters_search_sort_and_paging(client, ah, busy):
    assert actions(client.get("/api/audit-log?action=USER_CREATED", **ah)) == ["USER_CREATED", "USER_CREATED"]
    assert actions(client.get("/api/audit-log?target_type=DEVICE", **ah)) == ["DEVICE_CREATED"]
    assert actions(client.get("/api/audit-log?search=bob", **ah)) == ["USER_UPDATED", "USER_CREATED"]
    assert actions(client.get("/api/audit-log?search=gate", **ah)) == ["DEVICE_CREATED"]
    assert actions(client.get("/api/audit-log?sort=oldest", **ah))[0] == "USER_CREATED"
    page = client.get("/api/audit-log?limit=2&offset=1", **ah).json()["data"]
    assert page["total"] == 4 and len(page["items"]) == 2
    root = User.objects.get(email="root@example.com").pk
    assert len(actions(client.get(f"/api/audit-log?actor_id={root}", **ah))) == 4
    assert actions(client.get("/api/audit-log?actor_id=999999", **ah)) == []
    assert actions(client.get("/api/audit-log?from=2999-01-01T00:00:00Z", **ah)) == []
    assert len(actions(client.get("/api/audit-log?to=2999-01-01T00:00:00Z", **ah))) == 4


@pytest.mark.parametrize(
    "query",
    [
        "action=NOPE",
        "target_type=X",
        "sort=password",
        "limit=0",
        "bogus=1",
        "from=yesterday",
        "since=2020-01-01T00:00:00Z",
    ],
)
def test_bad_queries_are_400(client, ah, query):
    assert client.get(f"/api/audit-log?{query}", **ah).status_code == 400


@pytest.mark.parametrize("role", ["OPERATOR", "VIEWER"])
def test_only_admins_read_the_log(client, bearer, role):
    assert client.get("/api/audit-log", **bearer(role)).status_code == 403


def test_anonymous_and_devices_are_refused(client, device_headers):
    assert client.get("/api/audit-log").status_code == 401
    assert client.get("/api/audit-log", **device_headers("CONTROLLER")).status_code == 403


def test_reading_the_log_is_cheap(client, ah, busy, django_assert_max_num_queries):
    with django_assert_max_num_queries(4):  # auth, count, one page
        client.get("/api/audit-log", **ah)


def test_the_change_and_its_record_stand_or_fall_together(client, ah, make_user, monkeypatch):
    """If the record cannot be written, the change must not happen: no admin action goes unrecorded."""
    amy = make_user("VIEWER", email="amy@example.com")

    def broken(**kwargs):
        raise RuntimeError("audit store down")

    monkeypatch.setattr("app.accounts.services.admin_action_record", broken)
    client.raise_request_exception = False
    r = client.patch(f"/api/users/{amy.pk}", {"role": "ADMIN"}, format="json", **ah)
    assert r.status_code == 500
    assert User.objects.get(pk=amy.pk).role == "VIEWER"
