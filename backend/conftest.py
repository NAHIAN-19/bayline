"""Shared fixtures for DB/API tests."""
import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from app.accounts.models import User
from app.accounts.services import _issue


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
