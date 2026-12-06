"""ADMIN-only user and device management, with search, filter and sort."""

import pytest

from app.accounts.models import DeviceKey, User
from app.accounts.services import _issue, device_key_create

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


@pytest.fixture
def roster(make_user):
    for email, role in [
        ("zoe@example.com", "VIEWER"),
        ("amy@example.com", "OPERATOR"),
        ("bob@factory.test", "OPERATOR"),
        ("cat@example.com", "VIEWER"),
    ]:
        make_user(role, email=email)


def emails(r):
    return [i["email"] for i in r.json()["data"]["items"]]


# ------------------------------------------------------------------------------------------------ roles
@pytest.mark.parametrize("path", ["/api/users", "/api/devices"])
@pytest.mark.parametrize("role", ["OPERATOR", "VIEWER"])
def test_only_admins_reach_administration(client, bearer, path, role):
    assert client.get(path, **bearer(role)).status_code == 403


@pytest.mark.parametrize("path", ["/api/users", "/api/devices"])
def test_anonymous_and_devices_are_refused(client, device_headers, path):
    assert client.get(path).status_code == 401
    assert client.get(path, **device_headers("TELEMETRY")).status_code == 403


# --------------------------------------------------------------------------------------------- list users
def test_users_default_sort_is_email(client, ah, roster):
    assert emails(client.get("/api/users", **ah)) == sorted(
        ["root@example.com", "zoe@example.com", "amy@example.com", "bob@factory.test", "cat@example.com"]
    )


def test_users_search_filter_sort_and_page(client, ah, roster):
    assert emails(client.get("/api/users?search=EXAMPLE.com&role=OPERATOR", **ah)) == ["amy@example.com"]
    assert emails(client.get("/api/users?sort=-email&limit=2", **ah)) == ["zoe@example.com", "root@example.com"]
    page2 = client.get("/api/users?sort=-email&limit=2&offset=2", **ah).json()["data"]
    assert page2["total"] == 5 and [i["email"] for i in page2["items"]] == ["cat@example.com", "bob@factory.test"]


def test_search_treats_percent_and_underscore_literally(client, ah, roster):
    assert emails(client.get("/api/users?search=%25", **ah)) == []
    assert emails(client.get("/api/users?search=_", **ah)) == []


def test_users_filter_by_active_status(client, ah, roster):
    User.objects.filter(email="amy@example.com").update(is_active=False)
    assert emails(client.get("/api/users?is_active=false", **ah)) == ["amy@example.com"]


def test_users_list_counts_sessions_without_extra_queries(client, ah, roster, django_assert_max_num_queries):
    for u in User.objects.all()[:3]:
        _issue(u)
    with django_assert_max_num_queries(5):  # session lookup + savepoint-free count + page (+ the JWT check)
        r = client.get("/api/users", **ah)
    by_email = {i["email"]: i["active_sessions"] for i in r.json()["data"]["items"]}
    assert max(by_email.values()) >= 1


@pytest.mark.parametrize(
    "query",
    [
        "sort=password",
        "sort=-password",
        "role=SUPERUSER",
        "limit=0",
        "limit=101",
        "offset=-1",
        "limit=abc",
        "bogus=1",
        "is_active=maybe",
    ],
)
def test_bad_list_queries_are_400(client, ah, query):
    assert client.get(f"/api/users?{query}", **ah).status_code == 400


def test_user_list_never_exposes_credentials(client, ah, roster):
    item = client.get("/api/users", **ah).json()["data"]["items"][0]
    assert set(item) == {"id", "email", "role", "is_active", "created_at", "active_sessions"}


# ------------------------------------------------------------------------------------------- create user
def test_create_user_and_sign_in(client, ah):
    r = client.post(
        "/api/users",
        {"email": "New.Person@Example.com", "password": "a long passphrase 42", "role": "OPERATOR"},
        format="json",
        **ah,
    )
    assert r.status_code == 201, r.content
    assert r.json()["data"]["email"] == "new.person@example.com" and "password" not in r.json()["data"]
    login = client.post(
        "/api/auth/login", {"email": "new.person@example.com", "password": "a long passphrase 42"}, format="json"
    )
    assert login.status_code == 200


def test_new_users_default_to_viewer(client, ah):
    r = client.post("/api/users", {"email": "v@example.com", "password": "a long passphrase 42"}, format="json", **ah)
    assert r.json()["data"]["role"] == "VIEWER"


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not-an-email", "password": "a long passphrase 42"},
        {"email": "x@example.com", "password": "short"},
        {"email": "x@example.com", "password": "password1234"},
        {"email": "x@example.com", "password": "a long passphrase 42", "role": "ROOT"},
        {"email": "x@example.com", "password": "a long passphrase 42", "is_active": False},
        {"email": "x@example.com", "password": "a long passphrase 42", "is_staff": True},
    ],
)
def test_bad_user_input_is_400(client, ah, body):
    assert client.post("/api/users", body, format="json", **ah).status_code == 400


def test_duplicate_email_ignoring_case_is_a_field_error(client, ah, roster):
    r = client.post("/api/users", {"email": "ZOE@example.com", "password": "a long passphrase 42"}, format="json", **ah)
    assert r.status_code == 400 and "email" in r.json()["error"]["fields"]


# ------------------------------------------------------------------------------------------- update user
def test_a_demotion_signs_the_user_out_immediately(client, ah, make_user):
    op = make_user("OPERATOR", email="op@example.com")
    op_headers = headers_for(op)
    assert client.get("/api/junctions", **op_headers).status_code == 200
    r = client.patch(f"/api/users/{op.pk}", {"role": "VIEWER"}, format="json", **ah)
    assert r.status_code == 200 and r.json()["data"]["role"] == "VIEWER"
    assert client.get("/api/junctions", **op_headers).status_code == 401, (
        "their old token must die with the role change"
    )
    fresh = client.post("/api/auth/login", {"email": "op@example.com", "password": PW}, format="json")
    assert fresh.status_code == 200 and fresh.json()["data"]["user"]["role"] == "VIEWER"


def test_deactivation_blocks_login_and_existing_tokens(client, ah, make_user):
    op = make_user("OPERATOR", email="op@example.com")
    held = headers_for(op)
    client.patch(f"/api/users/{op.pk}", {"is_active": False}, format="json", **ah)
    assert client.get("/api/junctions", **held).status_code == 401
    assert client.post("/api/auth/login", {"email": "op@example.com", "password": PW}, format="json").status_code == 401
    client.patch(f"/api/users/{op.pk}", {"is_active": True}, format="json", **ah)
    assert client.post("/api/auth/login", {"email": "op@example.com", "password": PW}, format="json").status_code == 200


def test_admin_password_reset_ends_sessions(client, ah, make_user):
    op = make_user("OPERATOR", email="op@example.com")
    held = headers_for(op)
    r = client.patch(f"/api/users/{op.pk}", {"password": "reset by the admin 99"}, format="json", **ah)
    assert r.status_code == 200
    assert client.get("/api/junctions", **held).status_code == 401
    assert (
        client.post(
            "/api/auth/login", {"email": "op@example.com", "password": "reset by the admin 99"}, format="json"
        ).status_code
        == 200
    )


def test_an_unchanged_value_keeps_sessions_alive(client, ah, make_user):
    op = make_user("OPERATOR", email="op@example.com")
    held = headers_for(op)
    client.patch(f"/api/users/{op.pk}", {"role": "OPERATOR"}, format="json", **ah)
    assert client.get("/api/junctions", **held).status_code == 200


@pytest.mark.parametrize("body", [{"role": "VIEWER"}, {"is_active": False}, {"password": "a new long passphrase 7"}])
def test_an_admin_cannot_modify_themselves(client, admin, ah, body):
    r = client.patch(f"/api/users/{admin.pk}", body, format="json", **ah)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CANNOT_MODIFY_SELF"
    admin.refresh_from_db()
    assert admin.role == "ADMIN" and admin.is_active


def test_update_validation_and_not_found(client, ah, make_user):
    op = make_user("OPERATOR", email="op@example.com")
    assert client.patch(f"/api/users/{op.pk}", {}, format="json", **ah).status_code == 400
    assert client.patch(f"/api/users/{op.pk}", {"role": "ROOT"}, format="json", **ah).status_code == 400
    assert client.patch(f"/api/users/{op.pk}", {"email": "x@example.com"}, format="json", **ah).status_code == 400
    assert client.patch(f"/api/users/{op.pk}", {"password": "short"}, format="json", **ah).status_code == 400
    assert client.patch("/api/users/999999", {"role": "VIEWER"}, format="json", **ah).status_code == 404


def test_there_is_no_user_delete(client, ah, make_user):
    op = make_user("OPERATOR", email="op@example.com")
    assert client.delete(f"/api/users/{op.pk}", **ah).status_code == 405


# --------------------------------------------------------------------------------------------- devices
def test_create_device_returns_the_key_once_and_it_works(client, ah, controller):
    r = client.post("/api/devices", {"name": "gate-sensor", "scope": "TELEMETRY"}, format="json", **ah)
    assert r.status_code == 201
    key = r.json()["data"]["key"]
    assert key.startswith("bl_") and DeviceKey.objects.get().key_hash != key
    listed = client.get("/api/devices", **ah).json()["data"]["items"][0]
    assert "key" not in listed and listed["key_prefix"] == key[3:11]
    # the key authenticates a telemetry caller (an unknown junction proves auth + scope passed: 404, not 401/403)
    probe = client.post("/api/telemetry/events", {}, format="json", HTTP_AUTHORIZATION=f"Device {key}")
    assert probe.status_code == 400


def test_device_list_search_filter_sort(client, ah):
    for name, scope in [("east-detector", "TELEMETRY"), ("west-detector", "TELEMETRY"), ("plc-1", "CONTROLLER")]:
        device_key_create(name=name, scope=scope)
    assert [d["name"] for d in client.get("/api/devices?search=DETECTOR&sort=-name", **ah).json()["data"]["items"]] == [
        "west-detector",
        "east-detector",
    ]
    assert [d["name"] for d in client.get("/api/devices?scope=CONTROLLER", **ah).json()["data"]["items"]] == ["plc-1"]


def test_revoking_a_device_key_takes_effect_at_once(client, ah, device_headers):
    headers = device_headers("TELEMETRY")
    device = DeviceKey.objects.get()
    assert client.post("/api/telemetry/events", {}, format="json", **headers).status_code == 400  # authenticated
    r = client.patch(f"/api/devices/{device.pk}", {"is_active": False}, format="json", **ah)
    assert r.status_code == 200 and r.json()["data"]["is_active"] is False
    assert client.post("/api/telemetry/events", {}, format="json", **headers).status_code == 401
    client.patch(f"/api/devices/{device.pk}", {"is_active": True}, format="json", **ah)
    assert client.post("/api/telemetry/events", {}, format="json", **headers).status_code == 400


@pytest.mark.parametrize(
    "body",
    [
        {"name": "x", "scope": "ADMIN"},
        {"scope": "TELEMETRY"},
        {"name": "", "scope": "TELEMETRY"},
        {"name": "x", "scope": "TELEMETRY", "key": "bl_x"},
    ],
)
def test_bad_device_input_is_400(client, ah, body):
    assert client.post("/api/devices", body, format="json", **ah).status_code == 400


def test_device_update_validation(client, ah):
    device, _ = device_key_create(name="d", scope="TELEMETRY")
    assert client.patch(f"/api/devices/{device.pk}", {}, format="json", **ah).status_code == 400
    assert client.patch(f"/api/devices/{device.pk}", {"scope": "CONTROLLER"}, format="json", **ah).status_code == 400
    assert client.patch("/api/devices/999999", {"name": "x"}, format="json", **ah).status_code == 404
