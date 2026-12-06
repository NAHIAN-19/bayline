"""ADMIN actions beyond editing: sign a user out, rotate a device key."""

import pytest

from app.accounts.models import DeviceKey, UserSession
from app.accounts.services import _issue, device_key_create

pytestmark = pytest.mark.django_db


def headers_for(user):
    return {"HTTP_AUTHORIZATION": f"Bearer {_issue(user).access}"}


@pytest.fixture
def admin(make_user):
    return make_user("ADMIN", email="root@example.com")


@pytest.fixture
def ah(admin):
    return headers_for(admin)


# ------------------------------------------------------------------------------------------------ sign out
def test_an_admin_signs_a_user_out_of_every_device(client, ah, make_user):
    amy = make_user("OPERATOR", email="amy@example.com")
    token = headers_for(amy)
    _issue(amy)  # a second device
    assert UserSession.objects.filter(user=amy).count() == 2
    assert client.get("/api/auth/me", **token).status_code == 200

    r = client.post(f"/api/users/{amy.pk}/sign-out", **ah)

    assert r.status_code == 200, r.content
    assert r.json()["data"]["sessions_ended"] == 2
    assert UserSession.objects.filter(user=amy).count() == 0
    assert client.get("/api/auth/me", **token).status_code == 401  # on the very next request


def test_the_account_stays_usable_so_they_can_sign_in_again(client, ah, make_user):
    amy = make_user("OPERATOR", email="amy@example.com")
    client.post(f"/api/users/{amy.pk}/sign-out", **ah)
    r = client.post(
        "/api/auth/login", {"email": "amy@example.com", "password": "correct horse battery staple"}, format="json"
    )
    assert r.status_code == 200


def test_signing_out_someone_with_no_sessions_is_fine(client, ah, make_user):
    amy = make_user("VIEWER", email="amy@example.com")
    r = client.post(f"/api/users/{amy.pk}/sign-out", **ah)
    assert r.status_code == 200 and r.json()["data"]["sessions_ended"] == 0


def test_an_admin_cannot_sign_themselves_out_this_way(client, admin, ah):
    r = client.post(f"/api/users/{admin.pk}/sign-out", **ah)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CANNOT_MODIFY_SELF"


def test_unknown_user_is_404(client, ah):
    assert client.post("/api/users/999999/sign-out", **ah).status_code == 404


@pytest.mark.parametrize("role", ["OPERATOR", "VIEWER"])
def test_only_admins_may_sign_people_out(client, bearer, make_user, role):
    amy = make_user("VIEWER", email="amy@example.com")
    assert client.post(f"/api/users/{amy.pk}/sign-out", **bearer(role)).status_code == 403


# --------------------------------------------------------------------------------------------- rotate a key
def test_rotating_gives_a_new_key_once_and_kills_the_old_one(client, ah, device_headers):
    device, old_key = device_key_create(name="gate-sensor", scope="TELEMETRY")
    old = {"HTTP_AUTHORIZATION": f"Device {old_key}"}
    assert client.post("/api/telemetry/events", {}, format="json", **old).status_code == 400  # authenticated, bad body

    r = client.post(f"/api/devices/{device.pk}/rotate-key", **ah)

    assert r.status_code == 200, r.content
    data = r.json()["data"]
    new_key = data["key"]
    assert new_key != old_key and data["id"] == device.pk and data["name"] == "gate-sensor"
    assert client.post("/api/telemetry/events", {}, format="json", **old).status_code == 401
    assert (
        client.post("/api/telemetry/events", {}, format="json", HTTP_AUTHORIZATION=f"Device {new_key}").status_code
        == 400
    )
    assert DeviceKey.objects.count() == 1  # same device, same history: not a new record


def test_the_new_key_is_not_stored_in_clear(client, ah):
    device, _ = device_key_create(name="d", scope="CONTROLLER")
    key = client.post(f"/api/devices/{device.pk}/rotate-key", **ah).json()["data"]["key"]
    row = DeviceKey.objects.get(pk=device.pk)
    assert key not in (row.key_hash, row.key_prefix) and key.startswith("bl_")
    assert len(row.key_hash) == 64


def test_the_list_never_shows_the_new_key(client, ah):
    device, _ = device_key_create(name="d", scope="CONTROLLER")
    key = client.post(f"/api/devices/{device.pk}/rotate-key", **ah).json()["data"]["key"]
    assert key not in client.get("/api/devices", **ah).content.decode()


def test_rotating_a_revoked_device_does_not_revive_it(client, ah, device_headers):
    device, _ = device_key_create(name="d", scope="TELEMETRY")
    DeviceKey.objects.filter(pk=device.pk).update(is_active=False)
    r = client.post(f"/api/devices/{device.pk}/rotate-key", **ah)
    assert r.status_code == 200 and r.json()["data"]["is_active"] is False
    key = r.json()["data"]["key"]
    assert (
        client.post("/api/telemetry/events", {}, format="json", HTTP_AUTHORIZATION=f"Device {key}").status_code == 401
    )


def test_rotating_an_unknown_device_is_404(client, ah):
    assert client.post("/api/devices/999999/rotate-key", **ah).status_code == 404


@pytest.mark.parametrize("role", ["OPERATOR", "VIEWER"])
def test_only_admins_may_rotate(client, bearer, role):
    device, _ = device_key_create(name="d", scope="TELEMETRY")
    assert client.post(f"/api/devices/{device.pk}/rotate-key", **bearer(role)).status_code == 403


def test_a_device_key_cannot_rotate_keys(client, device_headers):
    device, _ = device_key_create(name="d", scope="TELEMETRY")
    assert client.post(f"/api/devices/{device.pk}/rotate-key", **device_headers("TELEMETRY")).status_code == 403
