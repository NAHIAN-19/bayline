import time

import jwt
import pytest
from django.conf import settings
from django.core import signing

from app.accounts.models import DeviceKey, DeviceScope, User, UserSession
from app.accounts.services import _issue, device_key_create, ws_ticket_issue, ws_ticket_verify
from app.shared.permissions import Principal

pytestmark = pytest.mark.django_db
PASSWORD = "correct horse battery staple"
BROWSER = {"HTTP_ORIGIN": settings.CORS_ALLOWED_ORIGINS[0], "HTTP_X_REQUESTED_WITH": "bayline-console"}
BODY = {"HTTP_X_TOKEN_DELIVERY": "body"}


def login(client, email="operator@example.com", password=PASSWORD, **extra):
    return client.post("/api/auth/login", {"email": email, "password": password}, format="json", **extra)


def forge(claims=None, key=None, algorithm="HS256", **overrides):
    now = int(time.time())
    payload = {
        "token_type": "access",
        "exp": now + 300,
        "iat": now,
        "jti": "x",
        "user_id": 1,
        "role": "ADMIN",
        "iss": "bayline",
        "aud": "bayline-api",
        **(claims or {}),
        **overrides,
    }
    return jwt.encode(payload, key or settings.SIMPLE_JWT["SIGNING_KEY"], algorithm=algorithm)


# ---------------------------------------------------------------------------------------------- login
def test_login_sets_an_httponly_strict_cookie_and_keeps_the_refresh_token_out_of_the_body(client, make_user):
    make_user("OPERATOR")
    r = login(client)
    assert r.status_code == 200 and r.json()["success"] is True
    data = r.json()["data"]
    assert "refresh" not in data and data["user"]["role"] == "OPERATOR" and data["expires_in"] == 600
    cookie = r.cookies["bayline_refresh"]
    assert cookie["httponly"] and cookie["samesite"] == "Strict" and cookie["path"] == "/api/auth"


def test_login_can_deliver_the_refresh_token_in_the_body_for_scripts(client, make_user):
    make_user("OPERATOR")
    r = login(client, **BODY)
    assert r.json()["data"]["refresh"] and "bayline_refresh" not in r.cookies


def test_every_login_failure_looks_identical(client, make_user):
    make_user("OPERATOR")
    inactive = make_user("VIEWER", email="off@example.com")
    User.objects.filter(pk=inactive.pk).update(is_active=False)
    answers = [
        login(client, password="wrong password here"),
        login(client, email="nobody@example.com"),
        login(client, email="off@example.com"),
    ]
    assert {a.status_code for a in answers} == {401}
    assert len({a.content for a in answers}) == 1
    assert answers[0].json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_login_is_case_insensitive_on_email(client, make_user):
    make_user("OPERATOR")
    assert login(client, email="OPERATOR@Example.com").status_code == 200


def test_login_rejects_unknown_fields_and_bad_shapes(client):
    assert (
        client.post("/api/auth/login", {"email": "a@b.co", "password": "x", "role": "ADMIN"}, format="json").status_code
        == 400
    )
    assert client.post("/api/auth/login", ["a"], format="json").status_code == 400
    assert client.post("/api/auth/login", {"email": "not-an-email", "password": "x"}, format="json").status_code == 400
    assert client.post("/api/auth/login", "{broken", content_type="application/json").status_code == 400


def test_login_is_throttled_per_ip_and_email(client, make_user):
    make_user("OPERATOR")
    codes = [login(client, password="wrong password here").status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]
    r = login(client, password="wrong password here")
    assert r["Retry-After"] and r.json()["error"]["code"] == "RATE_LIMITED"
    assert login(client, email="someone-else@example.com").status_code == 401  # a different account is not locked out


# --------------------------------------------------------------------------------------------- refresh
def test_refresh_rotates_and_the_old_token_cannot_be_reused(client, make_user):
    make_user("OPERATOR")
    first = login(client, **BODY).json()["data"]["refresh"]
    r = client.post("/api/auth/refresh", {"refresh": first}, format="json", **BODY)
    assert r.status_code == 200
    second = r.json()["data"]["refresh"]
    assert second != first
    reuse = client.post("/api/auth/refresh", {"refresh": first}, format="json")
    assert reuse.status_code == 401 and reuse.json()["error"]["code"] == "SESSION_EXPIRED"
    # Straight after the rotation this is two tabs racing, not theft: the legitimate new token still works.
    assert client.post("/api/auth/refresh", {"refresh": second}, format="json").status_code == 200


def test_reusing_an_old_refresh_token_later_signs_the_whole_sign_in_out(client, make_user):
    """A copied refresh token used after the real one has moved on: the thief and the owner both lose the session."""
    from datetime import timedelta

    from django.utils import timezone
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken

    make_user("OPERATOR")
    first = login(client, **BODY).json()["data"]["refresh"]
    second = client.post("/api/auth/refresh", {"refresh": first}, format="json", **BODY).json()["data"]["refresh"]
    BlacklistedToken.objects.update(blacklisted_at=timezone.now() - timedelta(minutes=5))
    assert client.post("/api/auth/refresh", {"refresh": first}, format="json").status_code == 401
    assert client.post("/api/auth/refresh", {"refresh": second}, format="json").status_code == 401, (
        "reuse detected: the session is gone"
    )


def test_cookie_refresh_requires_the_csrf_header_and_rotates_the_cookie(client, make_user):
    make_user("OPERATOR")
    login(client)
    assert client.post("/api/auth/refresh", {}, format="json").status_code == 401  # no X-Requested-With
    r = client.post("/api/auth/refresh", {}, format="json", **BROWSER)
    assert r.status_code == 200 and "refresh" not in r.json()["data"] and "bayline_refresh" in r.cookies


# ------------------------------------------------------------------------------ the cookie is only for our own console
FOREIGN = {"HTTP_ORIGIN": "https://evil.example", "HTTP_X_REQUESTED_WITH": "bayline-console"}


@pytest.mark.parametrize(
    "extra", [FOREIGN, {"HTTP_X_REQUESTED_WITH": "bayline-console"}], ids=["foreign-origin", "no-origin"]
)
def test_the_refresh_cookie_is_refused_to_any_page_that_is_not_our_console(client, make_user, extra):
    """The cookie is SameSite=Strict and the call needs a custom header; the Origin allow-list is the third lock, the one that
    still holds if a sibling subdomain is ever compromised (siblings are same-site, so SameSite alone does not stop them)."""
    make_user("OPERATOR")
    login(client)
    r = client.post("/api/auth/refresh", {}, format="json", **extra)
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_EXPIRED"


def test_a_refresh_token_sent_in_the_body_needs_no_origin(client, make_user):
    """Scripts and Postman have no Origin and no cookie: the token in the body is the credential (X-Token-Delivery: body)."""
    make_user("OPERATOR")
    token = login(client, **BODY).json()["data"]["refresh"]
    assert client.post("/api/auth/refresh", {"refresh": token}, format="json", **BODY).status_code == 200


def test_signing_out_with_the_cookie_is_refused_to_a_foreign_page(client, make_user):
    make_user("OPERATOR")
    login(client)
    assert client.post("/api/auth/logout", {}, format="json", **FOREIGN).status_code == 401
    assert client.post("/api/auth/refresh", {}, format="json", **BROWSER).status_code == 200, "the sign-in is untouched"
    assert client.post("/api/auth/logout", {}, format="json", **BROWSER).status_code == 200


def test_refresh_fails_for_a_deactivated_user(client, make_user):
    user = make_user("OPERATOR")
    token = login(client, **BODY).json()["data"]["refresh"]
    User.objects.filter(pk=user.pk).update(is_active=False)
    assert client.post("/api/auth/refresh", {"refresh": token}, format="json").status_code == 401


def test_an_access_token_is_not_accepted_as_a_refresh_token(client, make_user):
    make_user("OPERATOR")
    access = login(client).json()["data"]["access"]
    assert client.post("/api/auth/refresh", {"refresh": access}, format="json").status_code == 401


def test_logout_revokes_the_refresh_token_and_clears_the_cookie(client, make_user):
    make_user("OPERATOR")
    token = login(client, **BODY).json()["data"]["refresh"]
    r = client.post("/api/auth/logout", {"refresh": token}, format="json")
    assert r.status_code == 200 and r.cookies["bayline_refresh"]["max-age"] == 0
    assert client.post("/api/auth/refresh", {"refresh": token}, format="json").status_code == 401
    assert client.post("/api/auth/logout", {"refresh": "garbage"}, format="json").status_code == 200  # idempotent


# ----------------------------------------------------------------------------------- JWT verification
def test_valid_access_token_reaches_a_protected_endpoint(client, make_user):
    user = make_user("VIEWER")
    me = client.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {_issue(user).access}")
    assert me.status_code == 200 and me.json()["data"]["role"] == "VIEWER" and me.json()["data"]["email"] == user.email


def test_access_token_claims_carry_no_personal_data(make_user):
    user = make_user("VIEWER")
    claims = jwt.decode(_issue(user).access, options={"verify_signature": False})
    assert set(claims) == {"token_type", "exp", "iat", "jti", "user_id", "sid", "tv", "iss", "aud"}


@pytest.mark.parametrize(
    "token_factory",
    [
        lambda u: forge(user_id=u.pk, exp=int(time.time()) - 5),  # expired
        lambda u: forge(user_id=u.pk, iss="someone-else"),  # wrong issuer
        lambda u: forge(user_id=u.pk, aud="other-api"),  # wrong audience
        lambda u: forge(user_id=u.pk, key="not-the-signing-key-not-the-signing-key"),  # wrong key
        lambda u: forge(user_id=u.pk, algorithm="HS512"),  # algorithm other than the pinned one
        lambda u: forge(user_id=u.pk, role="SUPERUSER"),  # unknown role
        lambda u: forge(user_id=u.pk, token_type="refresh"),  # refresh token used as access
        lambda u: jwt.encode(
            {
                "user_id": u.pk,
                "role": "ADMIN",
                "token_type": "access",
                "iss": "bayline",
                "aud": "bayline-api",
                "exp": int(time.time()) + 300,
                "jti": "x",
            },
            key=None,
            algorithm="none",
        ),  # alg=none
        lambda u: forge(user_id=u.pk)[:-4] + "AAAA",  # tampered signature
        lambda u: "not.a.jwt",
    ],
    ids=[
        "expired",
        "wrong-iss",
        "wrong-aud",
        "wrong-key",
        "wrong-alg",
        "unknown-role",
        "refresh-as-access",
        "alg-none",
        "tampered",
        "garbage",
    ],
)
def test_forged_or_invalid_tokens_are_rejected(client, make_user, token_factory):
    user = make_user("ADMIN")
    r = client.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {token_factory(user)}")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"


def test_tokens_are_signed_with_the_jwt_key_not_the_django_secret_key(client, make_user):
    user = make_user("ADMIN")
    assert settings.SIMPLE_JWT["SIGNING_KEY"] != settings.SECRET_KEY
    forged = forge(user_id=user.pk, key=settings.SECRET_KEY)
    assert client.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {forged}").status_code == 401


def test_missing_credentials_return_401_with_a_challenge(client):
    r = client.get("/api/auth/me")
    assert r.status_code == 401 and "Bearer" in r["WWW-Authenticate"]


# ------------------------------------------------------------------------------------------ ws ticket
def test_ws_ticket_round_trips_and_expires(client, make_user, monkeypatch):
    user = make_user("VIEWER")
    r = client.post("/api/auth/ws-ticket", {}, format="json", HTTP_AUTHORIZATION=f"Bearer {_issue(user).access}")
    assert r.status_code == 200 and r.json()["data"]["expires_in"] == 30
    ticket = r.json()["data"]["ticket"]
    session = UserSession.objects.get(user=user)  # the ticket names the sign-in it was issued to
    assert ws_ticket_verify(ticket) == Principal("user", user.pk, role="VIEWER", session_id=str(session.pk))
    real = time.time()
    monkeypatch.setattr(signing.time, "time", lambda: real + 31)
    assert ws_ticket_verify(ticket) is None


def test_ws_ticket_rejects_tampering_and_other_salts():
    assert ws_ticket_verify("garbage") is None
    ticket = ws_ticket_issue(Principal("user", 1, role="VIEWER"))
    assert ws_ticket_verify(ticket[:-2] + "xx") is None
    assert ws_ticket_verify(signing.dumps({"u": 1, "r": "ADMIN"}, salt="some-other-use")) is None
    assert ws_ticket_verify(signing.dumps({"u": 1, "r": "GOD", "s": "x"}, salt="ws-ticket")) is None
    assert ws_ticket_verify(signing.dumps({"u": 1, "r": "VIEWER"}, salt="ws-ticket")) is None  # no session named


# ------------------------------------------------------------------------------------------- devices
def test_device_key_is_stored_hashed_and_authenticates(client):
    device, plaintext = device_key_create(name="gate-sensor", scope=DeviceScope.TELEMETRY)
    assert plaintext not in DeviceKey.objects.get(pk=device.pk).key_hash and plaintext.startswith("bl_")
    from rest_framework.test import APIRequestFactory

    from app.accounts.authentication import DeviceKeyAuthentication

    request = APIRequestFactory().get("/", HTTP_AUTHORIZATION=f"Device {plaintext}")
    principal, _ = DeviceKeyAuthentication().authenticate(request)
    assert principal.principal == Principal("device", device.pk, scope="TELEMETRY")


@pytest.mark.parametrize(
    "mutate",
    [lambda k: k[:-3] + "xyz", lambda k: "bl_00000000_" + k.split("_", 2)[2], lambda k: "short", lambda k: "x" * 200],
)
def test_bad_device_keys_are_rejected(mutate):
    from rest_framework.exceptions import AuthenticationFailed
    from rest_framework.test import APIRequestFactory

    from app.accounts.authentication import DeviceKeyAuthentication

    _, plaintext = device_key_create(name="d", scope=DeviceScope.CONTROLLER)
    request = APIRequestFactory().get("/", HTTP_AUTHORIZATION=f"Device {mutate(plaintext)}")
    with pytest.raises(AuthenticationFailed):
        DeviceKeyAuthentication().authenticate(request)


def test_a_revoked_device_key_stops_working():
    from rest_framework.exceptions import AuthenticationFailed
    from rest_framework.test import APIRequestFactory

    from app.accounts.authentication import DeviceKeyAuthentication

    device, plaintext = device_key_create(name="d", scope=DeviceScope.CONTROLLER)
    DeviceKey.objects.filter(pk=device.pk).update(is_active=False)
    with pytest.raises(AuthenticationFailed):
        DeviceKeyAuthentication().authenticate(APIRequestFactory().get("/", HTTP_AUTHORIZATION=f"Device {plaintext}"))
