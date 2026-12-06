"""Shared fixtures for DB/API tests."""

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from app.accounts.models import User
from app.accounts.services import _issue
from app.junctions.controller.registry import set_controller


@pytest.fixture(autouse=True)
def _clear_throttle_counters():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def make_user(db):
    def make(role="OPERATOR", email=None, password="correct horse battery staple"):
        email = email or f"{role.lower()}@example.com"
        return User.objects.create_user(email=email, password=password, role=role)

    return make


@pytest.fixture
def bearer(make_user):
    """headers for a user of the given role, e.g. bearer("ADMIN")."""

    def make(role="OPERATOR"):
        user = make_user(role=role, email=f"{role.lower()}-{User.objects.count()}@example.com")
        return {"HTTP_AUTHORIZATION": f"Bearer {_issue(user).access}"}

    return make


class FakeController:
    """Records dispatches instead of starting timer threads. Tests ack through the service or the API."""

    def __init__(self):
        self.sent = []

    def dispatch(self, command):
        self.sent.append(command)


@pytest.fixture(autouse=True)
def controller():
    fake = FakeController()
    previous = set_controller(fake)
    yield fake
    set_controller(previous)


@pytest.fixture
def device_headers(db):
    """headers for a machine caller with the given scope, e.g. device_headers("CONTROLLER")."""
    from app.accounts.services import device_key_create

    def make(scope):
        _, plaintext = device_key_create(name=f"test-{scope}", scope=scope)
        return {"HTTP_AUTHORIZATION": f"Device {plaintext}"}

    return make
