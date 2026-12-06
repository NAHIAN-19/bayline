from io import StringIO

import pytest
from django.core.management import call_command

from app.accounts.models import DeviceKey, User
from app.junctions.models import Junction, JunctionState

pytestmark = pytest.mark.django_db


def seed(**options):
    out = StringIO()
    call_command("seed_demo", stdout=out, **options)
    return out.getvalue()


@pytest.fixture(autouse=True)
def _no_demo_env(monkeypatch):
    for role in ("ADMIN", "OPERATOR", "VIEWER"):
        monkeypatch.delenv(f"DEMO_{role}_PASSWORD", raising=False)


def test_creates_the_three_roles_junction_a_and_two_device_keys():
    output = seed()
    assert sorted(User.objects.values_list("role", flat=True)) == ["ADMIN", "OPERATOR", "VIEWER"]
    junction = Junction.objects.get(code="A")
    assert [g["directions"] for g in junction.phase_groups] == [["N", "S"], ["E", "W"]]
    assert sorted(DeviceKey.objects.values_list("scope", flat=True)) == ["CONTROLLER", "TELEMETRY"]
    assert output.count("bl_") == 2, "each device key is printed exactly once"


def test_generated_passwords_work_and_are_printed_once():
    output = seed()
    admin = User.objects.get(role="ADMIN")
    line = next(row for row in output.splitlines() if admin.email in row)
    password = line.split("password:")[1].strip()
    assert len(password) >= 12 and admin.check_password(password)


def test_running_twice_changes_nothing_and_prints_no_secrets():
    seed()
    hashes = dict(User.objects.values_list("email", "password"))
    keys = set(DeviceKey.objects.values_list("key_hash", flat=True))
    again = seed()
    assert dict(User.objects.values_list("email", "password")) == hashes, "an existing password is never touched"
    assert set(DeviceKey.objects.values_list("key_hash", flat=True)) == keys
    assert Junction.objects.count() == 1
    assert "bl_" not in again and "password:" not in again


def test_passwords_from_the_environment_are_used_and_never_echoed(monkeypatch):
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "chosen-by-the-owner-123")
    output = seed()
    assert User.objects.get(role="ADMIN").check_password("chosen-by-the-owner-123")
    assert "chosen-by-the-owner-123" not in output


def test_production_never_generates_passwords_into_logs(settings, monkeypatch):
    settings.IS_PROD = True
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "chosen-by-the-owner-123")
    output = seed()
    assert list(User.objects.values_list("role", flat=True)) == ["ADMIN"], "only users whose password was supplied"
    assert "password:" not in output and "skipped" in output.lower()
    assert not DeviceKey.objects.exists(), "no key is minted into a production log"


def test_a_weak_environment_password_is_refused(monkeypatch):
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "short")
    with pytest.raises(Exception, match="at least 12"):
        seed()
    assert User.objects.count() == 0


def test_the_seeded_junction_is_a_normal_one(client):
    seed()
    j = Junction.objects.get(code="A")
    assert j.controller_mode == "AUTO"
    assert JunctionState.objects.get(pk=j.pk).mode == "AUTOMATIC"
