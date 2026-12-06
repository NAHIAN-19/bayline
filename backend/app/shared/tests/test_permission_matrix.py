"""Who may call what: every route x every kind of caller, against a table written by hand from the role policy (docs/07).

The table is deliberately NOT read from the views' own `required_role`, otherwise the test could only ever agree with the code.
`test_every_route_has_a_decision` fails when an endpoint is added (or removed) without deciding who may use it.

Callers: anonymous, VIEWER, OPERATOR, ADMIN, a TELEMETRY device, a CONTROLLER device, and four kinds of dead sign-in (account
deactivated, session revoked, signed out everywhere, demoted since the token was issued).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from django.conf import settings
from django.urls import URLResolver, get_resolver

from app.accounts.models import User, UserSession
from app.accounts.services import _issue, user_sign_out_everywhere
from app.shared.permissions import ROLE_RANK
from app.shared.throttles import ScopedThrottle

pytestmark = pytest.mark.django_db

PUBLIC = "public"


@dataclass(frozen=True)
class Rule:
    min_role: str | None = None  # a signed-in user needs at least this role (None = public)
    devices: frozenset[str] = frozenset()  # machine scopes admitted (a device is never admitted by role)


def users(role: str) -> Rule:
    return Rule(min_role=role)


def users_or(role: str, *scopes: str) -> Rule:
    return Rule(min_role=role, devices=frozenset(scopes))


OPEN = Rule()  # nobody needs credentials

# (METHOD, route exactly as the URL resolver spells it) -> who may call
POLICY: dict[tuple[str, str], Rule] = {
    # --- open to anyone
    ("POST", "api/auth/login"): OPEN,
    ("POST", "api/auth/refresh"): OPEN,
    ("POST", "api/auth/logout"): OPEN,
    ("GET", "api/health"): OPEN,
    ("GET", "api/docs/"): OPEN,
    ("GET", "api/schema/"): OPEN,
    # --- any signed-in person (VIEWER and up): their own account, and reading the plant
    ("GET", "api/auth/me"): users("VIEWER"),
    ("POST", "api/auth/password"): users("VIEWER"),
    ("GET", "api/auth/sessions"): users("VIEWER"),
    ("DELETE", "api/auth/sessions/<uuid:session_id>"): users("VIEWER"),
    ("POST", "api/auth/ws-ticket"): users("VIEWER"),
    ("GET", "api/junctions"): users("VIEWER"),
    ("GET", "api/junctions/<uuid:junction_id>"): users("VIEWER"),
    ("GET", "api/junctions/<uuid:junction_id>/history"): users("VIEWER"),
    # --- operating the plant (OPERATOR and up); two machine scopes, each for exactly one endpoint
    ("POST", "api/junctions/<uuid:junction_id>/commands"): users("OPERATOR"),
    ("PUT", "api/junctions/<uuid:junction_id>/queue-hold"): users("OPERATOR"),
    ("DELETE", "api/junctions/<uuid:junction_id>/queue-hold"): users("OPERATOR"),
    ("PUT", "api/junctions/<uuid:junction_id>/status"): users("OPERATOR"),
    ("POST", "api/telemetry/events"): users_or("OPERATOR", "TELEMETRY"),
    ("POST", "api/controller/ack"): users_or("OPERATOR", "CONTROLLER"),
    # --- administration (ADMIN only)
    ("POST", "api/junctions"): users("ADMIN"),
    ("PATCH", "api/junctions/<uuid:junction_id>"): users("ADMIN"),
    ("DELETE", "api/junctions/<uuid:junction_id>"): users("ADMIN"),
    ("GET", "api/users"): users("ADMIN"),
    ("POST", "api/users"): users("ADMIN"),
    ("PATCH", "api/users/<int:user_id>"): users("ADMIN"),
    ("POST", "api/users/<int:user_id>/sign-out"): users("ADMIN"),
    ("GET", "api/audit-log"): users("ADMIN"),
    ("GET", "api/devices"): users("ADMIN"),
    ("POST", "api/devices"): users("ADMIN"),
    ("PATCH", "api/devices/<int:device_id>"): users("ADMIN"),
    ("POST", "api/devices/<int:device_id>/rotate-key"): users("ADMIN"),
}


# ----------------------------------------------------------------------------------------------- the real routes
def _walk(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _walk(p.url_patterns, prefix + str(p.pattern))
        else:
            yield prefix + str(p.pattern), p.callback


def _real_routes() -> set[tuple[str, str]]:
    found = set()
    for route, callback in _walk(get_resolver().url_patterns):
        if not route.startswith("api/"):
            continue
        cls = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
        methods = {m.upper() for m in cls.http_method_names if m != "options" and hasattr(cls, m)}
        found |= {(m, route) for m in methods}
    return found


def _url(route: str) -> str:
    url = "/" + route
    url = url.replace("<uuid:junction_id>", str(uuid.uuid4())).replace("<uuid:session_id>", str(uuid.uuid4()))
    return url.replace("<int:user_id>", "999999").replace("<int:device_id>", "999999")


def test_every_route_has_a_decision():
    real = _real_routes()
    assert real - POLICY.keys() == set(), "an endpoint exists with no entry in POLICY: decide who may call it"
    assert POLICY.keys() - real == set(), "POLICY lists an endpoint that no longer exists"


# --------------------------------------------------------------------------------------------------- the callers
@pytest.fixture(autouse=True)
def no_rate_limits(monkeypatch):
    """This file is about permissions; a bucket running dry would turn a 200 into a 429 and hide the answer."""
    monkeypatch.setattr(ScopedThrottle, "BUCKETS", {scope: (10**6, 10**6) for scope in settings.THROTTLE_BUCKETS})


def _user(role: str) -> User:
    return User.objects.create_user(
        email=f"{role.lower()}-{uuid.uuid4().hex[:8]}@example.com", password="correct horse battery staple", role=role
    )


def _bearer(user: User) -> dict:
    return {"HTTP_AUTHORIZATION": f"Bearer {_issue(user).access}"}


def _caller_anonymous(device_headers):
    return {}


def _caller_user(role):
    def build(device_headers):
        return _bearer(_user(role))

    return build


def _caller_device(scope):
    def build(device_headers):
        return device_headers(scope)

    return build


def _dead_deactivated(device_headers):
    user = _user("ADMIN")
    headers = _bearer(user)
    User.objects.filter(pk=user.pk).update(is_active=False)
    return headers


def _dead_revoked_session(device_headers):
    user = _user("ADMIN")
    headers = _bearer(user)
    UserSession.objects.filter(user=user).delete()
    return headers


def _dead_signed_out_everywhere(device_headers):
    user = _user("ADMIN")
    headers = _bearer(user)
    user_sign_out_everywhere(user_id=user.pk)
    return headers


def _dead_token_version_rotated_only(device_headers):
    """The kill switch on its own: the session row still exists, only the version moved (so only that check can refuse it)."""
    user = _user("ADMIN")
    headers = _bearer(user)
    User.objects.filter(pk=user.pk).update(token_version=uuid.uuid4())
    return headers


def _demoted(device_headers):
    user = _user("ADMIN")
    headers = _bearer(user)
    User.objects.filter(pk=user.pk).update(role="VIEWER")
    return headers


# name -> (builder, what the server should treat the caller as: ("user", role) | ("device", scope) | "none")
CALLERS = {
    "anonymous": (_caller_anonymous, "none"),
    "viewer": (_caller_user("VIEWER"), ("user", "VIEWER")),
    "operator": (_caller_user("OPERATOR"), ("user", "OPERATOR")),
    "admin": (_caller_user("ADMIN"), ("user", "ADMIN")),
    "telemetry-device": (_caller_device("TELEMETRY"), ("device", "TELEMETRY")),
    "controller-device": (_caller_device("CONTROLLER"), ("device", "CONTROLLER")),
    "deactivated-admin": (_dead_deactivated, "none"),
    "revoked-session-admin": (_dead_revoked_session, "none"),
    "signed-out-everywhere-admin": (_dead_signed_out_everywhere, "none"),
    "token-version-rotated-admin": (_dead_token_version_rotated_only, "none"),
    "admin-demoted-to-viewer": (_demoted, ("user", "VIEWER")),  # the role is read from the database, not the token
}


def _allowed(rule: Rule, who) -> bool:
    if rule == OPEN:
        return True
    if who == "none":
        return False
    kind, value = who
    if kind == "user":
        return ROLE_RANK[value] >= ROLE_RANK[rule.min_role]
    return value in rule.devices


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize(("method", "route"), sorted(POLICY))
def test_permission_matrix(client, device_headers, caller, method, route):
    build, who = CALLERS[caller]
    headers = build(device_headers)
    rule = POLICY[(method, route)]
    response = client.generic(method, _url(route), data=b"{}", content_type="application/json", **headers)
    status = response.status_code
    assert status < 500, f"{caller} {method} /{route} crashed ({status})"
    if rule == OPEN:
        assert status != 403, f"{caller} was refused on the open endpoint {method} /{route}"
    elif _allowed(rule, who):
        assert status not in (401, 403), f"{caller} should be let in to {method} /{route} but got {status}"
    elif who == "none":
        assert status == 401, f"{caller} must be asked to sign in for {method} /{route}, got {status}"
    else:
        assert status == 403, f"{caller} must be forbidden from {method} /{route}, got {status}"
