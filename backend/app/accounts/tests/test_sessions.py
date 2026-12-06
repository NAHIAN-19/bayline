"""Revocation is immediate: the access token is checked against its session and the account on every request (ADR-007)."""

import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from app.accounts.models import User, UserSession
from app.accounts.services import _issue

pytestmark = pytest.mark.django_db

PASSWORD = "correct horse battery staple"
BODY = {"HTTP_X_TOKEN_DELIVERY": "body"}


def login(client, email="operator@example.com", password=PASSWORD):
    return client.post("/api/auth/login", {"email": email, "password": password}, format="json", **BODY)


def auth(tokens):
    return {"HTTP_AUTHORIZATION": f"Bearer {tokens['access']}"}


def me(client, tokens):
    """Status of an authenticated call that does NO user lookup of its own, so only the authentication layer can refuse it."""
    return client.get("/api/junctions", **auth(tokens)).status_code


@pytest.fixture
def signed_in(client, make_user):
    make_user("OPERATOR")
    return login(client).json()["data"]


def test_logout_ends_the_access_token_at_once(client, signed_in):
    assert me(client, signed_in) == 200
    client.post("/api/auth/logout", {"refresh": signed_in["refresh"]}, format="json")
    assert me(client, signed_in) == 401, "the 10-minute access token must not outlive the sign-out"


def test_deactivating_a_user_ends_their_token_at_once(client, signed_in):
    User.objects.update(is_active=False)
    assert me(client, signed_in) == 401


def test_a_role_change_applies_on_the_next_request(client, signed_in):
    assert (
        client.post(
            f"/api/junctions/{uuid.uuid4()}/commands", {"type": "RETURN_TO_AUTOMATIC"}, format="json", **auth(signed_in)
        ).status_code
        == 404
    )  # an operator gets past the permission check
    User.objects.update(role="VIEWER")
    assert (
        client.post(
            f"/api/junctions/{uuid.uuid4()}/commands", {"type": "RETURN_TO_AUTOMATIC"}, format="json", **auth(signed_in)
        ).status_code
        == 403
    ), "the demotion must not wait for the token to expire"


def test_rotating_token_version_kills_every_token(client, signed_in):
    User.objects.update(token_version=uuid.uuid4())
    assert me(client, signed_in) == 401
    assert client.post("/api/auth/refresh", {"refresh": signed_in["refresh"]}, format="json").status_code == 401


def test_a_deleted_session_kills_both_tokens(client, signed_in):
    UserSession.objects.all().delete()
    assert me(client, signed_in) == 401
    assert client.post("/api/auth/refresh", {"refresh": signed_in["refresh"]}, format="json").status_code == 401


def test_a_deactivated_user_cannot_refresh(client, signed_in):
    User.objects.update(is_active=False)
    assert client.post("/api/auth/refresh", {"refresh": signed_in["refresh"]}, format="json").status_code == 401


def test_a_token_for_a_session_of_another_user_is_refused(client, make_user, signed_in):
    other = make_user("VIEWER", email="viewer@example.com")
    tokens = _issue(other)
    # Same signature, but the session id belongs to somebody else: the lookup is by (session, user, version) together.
    mine = UserSession.objects.exclude(user=other).get()
    import jwt
    from django.conf import settings

    claims = jwt.decode(tokens.access, options={"verify_signature": False})
    claims["sid"] = str(mine.pk)
    forged = jwt.encode(claims, settings.SIMPLE_JWT["SIGNING_KEY"], algorithm="HS256")
    assert client.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {forged}").status_code == 401


def test_authentication_costs_exactly_one_query(client, signed_in):
    me(client, signed_in)  # warm up
    with CaptureQueriesContext(connection) as ctx:
        client.get("/api/junctions", **auth(signed_in))
    sql = [q["sql"] for q in ctx.captured_queries if "accounts_usersession" in q["sql"]]
    assert len(sql) == 1


# ---------------------------------------------------------------------------------------- sessions list/revoke
def test_sessions_list_marks_the_current_one(client, make_user, signed_in):
    login(client)  # a second device
    r = client.get("/api/auth/sessions", **auth(signed_in))
    items = r.json()["data"]
    assert len(items) == 2 and sum(i["current"] for i in items) == 1


def test_revoking_another_device_leaves_this_one(client, signed_in):
    second = login(client).json()["data"]
    items = client.get("/api/auth/sessions", **auth(signed_in)).json()["data"]
    other = next(i for i in items if not i["current"])
    assert client.delete(f"/api/auth/sessions/{other['id']}", **auth(signed_in)).status_code == 200
    assert me(client, signed_in) == 200 and me(client, second) == 401


def test_cannot_revoke_someone_elses_session(client, make_user, signed_in):
    other = make_user("VIEWER", email="viewer@example.com")
    _issue(other)
    theirs = UserSession.objects.get(user=other)
    assert client.delete(f"/api/auth/sessions/{theirs.pk}", **auth(signed_in)).status_code == 404
    assert UserSession.objects.filter(pk=theirs.pk).exists()


def test_sign_out_everywhere(client, signed_in):
    second = login(client).json()["data"]
    client.post("/api/auth/logout", {"refresh": signed_in["refresh"], "everywhere": True}, format="json")
    assert me(client, signed_in) == 401 and me(client, second) == 401
    assert not UserSession.objects.exists()


# ---------------------------------------------------------------------------------------------- password
def test_password_change_ends_every_session_and_the_new_password_works(client, signed_in):
    other_device = login(client).json()["data"]
    r = client.post(
        "/api/auth/password",
        {"current_password": PASSWORD, "new_password": "an even better passphrase 42"},
        format="json",
        **auth(signed_in),
    )
    assert r.status_code == 200, r.content
    assert me(client, signed_in) == 401 and me(client, other_device) == 401
    assert login(client).status_code == 401
    assert login(client, password="an even better passphrase 42").status_code == 200


def test_password_change_needs_the_current_password(client, signed_in):
    r = client.post(
        "/api/auth/password",
        {"current_password": "not my password", "new_password": "an even better passphrase 42"},
        format="json",
        **auth(signed_in),
    )
    assert r.status_code == 401 and me(client, signed_in) == 200


@pytest.mark.parametrize("weak", ["short", "password1234", "x" * 129])
def test_password_change_rejects_weak_passwords(client, signed_in, weak):
    r = client.post(
        "/api/auth/password", {"current_password": PASSWORD, "new_password": weak}, format="json", **auth(signed_in)
    )
    assert r.status_code == 400 and me(client, signed_in) == 200


def test_password_change_is_for_users_not_devices(client, device_headers):
    r = client.post(
        "/api/auth/password",
        {"current_password": "x", "new_password": "y"},
        format="json",
        **device_headers("TELEMETRY"),
    )
    assert r.status_code in (401, 403)


@pytest.mark.django_db(transaction=True)
def test_one_refresh_token_cannot_be_spent_twice_at_the_same_moment(make_user, monkeypatch):
    """Both callers pass the 'is it already used?' check before either spends the token; exactly one may win."""
    import threading

    from django.db import connections

    from app.accounts import services
    from app.shared.exceptions import Unauthenticated

    issued = _issue(make_user("VIEWER"))
    barrier = threading.Barrier(2, timeout=10)
    real = services._refresh_claims

    def after_both_have_checked(refresh_token):
        claims = real(refresh_token)
        barrier.wait()
        return claims

    monkeypatch.setattr(services, "_refresh_claims", after_both_have_checked)
    outcomes: list = []

    def call():
        try:
            outcomes.append(services.tokens_refresh(refresh_token=issued.refresh))
        except Unauthenticated as exc:
            outcomes.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=call) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    won = [o for o in outcomes if isinstance(o, services.IssuedTokens)]
    lost = [o for o in outcomes if isinstance(o, Unauthenticated)]
    assert (len(won), len(lost)) == (1, 1), outcomes
    assert UserSession.objects.count() == 1, (
        "losing a race is not theft: the sign-in itself must survive (grace window)"
    )


def test_sign_out_everywhere_without_a_usable_refresh_token_says_so_instead_of_pretending(client, signed_in):
    """A security action must not report success when nothing happened (the cookie may have expired while the access token lives)."""
    for body in ({"everywhere": True}, {"refresh": "garbage", "everywhere": True}):
        r = client.post("/api/auth/logout", body, format="json")
        assert r.status_code == 401, body
    assert me(client, signed_in) == 200 and UserSession.objects.count() == 1, "nothing was signed out"


def test_a_plain_logout_without_a_token_stays_quiet(client):
    assert client.post("/api/auth/logout", {}, format="json").status_code == 200
