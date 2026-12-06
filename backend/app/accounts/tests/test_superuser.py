"""`manage.py createsuperuser` makes an ADMIN: the first person who can create everyone else."""

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from app.accounts.models import User
from app.audit.models import AdminAuditEntry

pytestmark = pytest.mark.django_db

PW = "correct horse battery staple"


def test_the_manager_creates_an_admin():
    user = User.objects.create_superuser(email="  Root@Example.com ", password=PW)
    assert user.role == "ADMIN" and user.is_active and user.email == "root@example.com"
    assert user.check_password(PW) and user.password != PW


def test_createsuperuser_command_works_without_prompts(monkeypatch):
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PW)
    call_command("createsuperuser", interactive=False, email="root@example.com", verbosity=0)
    assert User.objects.get(email="root@example.com").role == "ADMIN"


def test_the_new_admin_can_sign_in(client):
    User.objects.create_superuser(email="root@example.com", password=PW)
    r = client.post("/api/auth/login", {"email": "root@example.com", "password": PW}, format="json")
    assert r.status_code == 200 and r.json()["data"]["user"]["role"] == "ADMIN"


def test_a_duplicate_email_is_refused_ignoring_case(monkeypatch):
    User.objects.create_superuser(email="root@example.com", password=PW)
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PW)
    with pytest.raises(CommandError):
        call_command("createsuperuser", interactive=False, email="ROOT@example.com", verbosity=0)
    assert User.objects.count() == 1


def test_it_is_recorded_as_done_by_the_system():
    user = User.objects.create_superuser(email="root@example.com", password=PW)
    entry = AdminAuditEntry.objects.get(action="USER_CREATED")
    assert (
        entry.actor is None
        and entry.target_label == user.email
        and entry.detail == {"role": "ADMIN", "via": "createsuperuser"}
    )
