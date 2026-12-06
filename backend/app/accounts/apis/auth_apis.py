from django.conf import settings
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import serializers

from app.accounts import selectors, services
from app.accounts.cookies import REFRESH_COOKIE, clear_refresh_cookie, set_refresh_cookie
from app.accounts.models import Role
from app.shared.apis import BaseApi, PublicApi
from app.shared.docs import errors, ok
from app.shared.exceptions import Unauthenticated
from app.shared.permissions import principal_of
from app.shared.serializers import StrictInputSerializer
from app.shared.throttles import LoginThrottle

TAG = "Auth"
BODY_DELIVERY_HEADER = OpenApiParameter(
    "X-Token-Delivery",
    str,
    OpenApiParameter.HEADER,
    required=False,
    enum=["body"],
    description="Browsers omit this: the refresh token then travels only in an HttpOnly cookie and page scripts never see it. "
    "Non-browser clients (Postman, scripts) send `body` to receive the refresh token in the JSON response and to send it "
    "back in the request body.",
)
CSRF_HEADER = OpenApiParameter(
    "X-Requested-With",
    str,
    OpenApiParameter.HEADER,
    required=False,
    description="Required (any value) when the refresh token comes from the cookie. A custom header cannot be sent cross-site "
    "without a CORS preflight, which closes the CSRF door on cookie-authenticated calls.",
)


class UserOutput(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=Role.choices)


class TokenOutput(serializers.Serializer):
    access = serializers.CharField(
        help_text="JWT, 10 minutes. Send as `Authorization: Bearer <access>`. Tied to a server-side session: ends at "
        "sign-out, deactivation or a role change."
    )
    expires_in = serializers.IntegerField(help_text="Access token lifetime in seconds.")
    refresh = serializers.CharField(required=False, help_text="Only present when `X-Token-Delivery: body` was sent.")
    user = UserOutput()


def _token_payload(issued: services.IssuedTokens, *, body: bool) -> dict:
    data = {
        "access": issued.access,
        "expires_in": issued.expires_in,
        "user": {"id": issued.user.pk, "email": issued.user.email, "role": issued.user.role},
    }
    if body:
        data["refresh"] = issued.refresh
    return data


def _require_our_console(request) -> None:
    """The refresh cookie is for our own console only. Browsers always send `Origin` on a POST and a page cannot forge it, so a
    page on any other origin (a compromised sibling subdomain included: siblings are same-site, which SameSite does not
    stop) is refused even if the browser attaches the cookie."""
    if request.headers.get("Origin") not in settings.CORS_ALLOWED_ORIGINS:
        raise Unauthenticated("This origin may not use the session cookie.", code="SESSION_EXPIRED")


def _wants_body(request) -> bool:
    return request.headers.get("X-Token-Delivery") == "body"


def _finish(api, request, issued, message):
    body = _wants_body(request)
    response = api.respond(_token_payload(issued, body=body), message=message)
    if not body:
        set_refresh_cookie(response, issued.refresh)
    return response


class LoginApi(PublicApi):
    throttle_scope = "login"
    throttle_classes = [LoginThrottle]

    class InputSerializer(StrictInputSerializer):
        email = serializers.EmailField(max_length=254)
        password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)

    @extend_schema(
        tags=[TAG],
        summary="Sign in",
        description="Exchanges email and password for a 10-minute access token. The refresh token is set as an HttpOnly, "
        "SameSite=Strict cookie scoped to `/api/auth` (browsers) or returned in the body when `X-Token-Delivery: body` "
        "is sent (Postman, scripts).\n\nEvery failure returns the same `INVALID_CREDENTIALS` response, and the work done "
        "is the same whether or not the email exists. Limit: 5 attempts per minute per IP and email.",
        parameters=[BODY_DELIVERY_HEADER],
        request=InputSerializer,
        responses={200: ok(TokenOutput, "LoginEnvelope"), **errors(400, 401, 429)},
        examples=[
            OpenApiExample(
                "Request",
                value={"email": "operator@example.com", "password": "correct horse battery"},
                request_only=True,
            )
        ],
    )
    def post(self, request):
        data = self.InputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        issued = services.tokens_login(**data.validated_data, user_agent=request.headers.get("User-Agent", ""))
        return _finish(self, request, issued, "Signed in.")


class RefreshApi(PublicApi):
    throttle_scope = "refresh"

    class InputSerializer(StrictInputSerializer):
        refresh = serializers.CharField(max_length=2048, required=False)

    @extend_schema(
        tags=[TAG],
        summary="Rotate the refresh token and get a new access token",
        description="Browsers send nothing in the body: the HttpOnly cookie is used (and `X-Requested-With` is required). "
        'Scripts send `{"refresh": "..."}` with `X-Token-Delivery: body`.\n\nRefresh tokens are single-use: the presented '
        "token is blacklisted and a new one is issued. Presenting an old one again returns `SESSION_EXPIRED`. The account "
        "is re-checked in the database here, so a deactivated user is locked out within the access-token lifetime.",
        parameters=[BODY_DELIVERY_HEADER, CSRF_HEADER],
        request=InputSerializer,
        responses={200: ok(TokenOutput, "RefreshEnvelope"), **errors(400, 401, 429)},
    )
    def post(self, request):
        data = self.InputSerializer(data=request.data or {})
        data.is_valid(raise_exception=True)
        token = data.validated_data.get("refresh")
        if token is None:
            if not request.headers.get("X-Requested-With"):
                raise Unauthenticated("Missing X-Requested-With header.", code="SESSION_EXPIRED")
            _require_our_console(request)
            token = request.COOKIES.get(REFRESH_COOKIE, "")
        issued = services.tokens_refresh(refresh_token=token)
        return _finish(self, request, issued, "Session refreshed.")


class LogoutApi(PublicApi):
    throttle_scope = "auth"

    class InputSerializer(StrictInputSerializer):
        refresh = serializers.CharField(max_length=2048, required=False)
        everywhere = serializers.BooleanField(
            required=False,
            default=False,
            help_text="Also sign out every other device: rotates the account's `token_version`, so every token it ever "
            "issued is refused from now on.",
        )

    @extend_schema(
        tags=[TAG],
        summary="Sign out (this device, or everywhere)",
        description="Ends this sign-in: its session is deleted (the access token stops working at once) and the refresh token "
        "(from the body, or the cookie) is blacklisted. With `everywhere: true` every device of this account is signed out. "
        "A plain sign-out always succeeds (an already-revoked or expired token is the outcome the caller wanted); `everywhere: true` "
        "needs a usable refresh token to know whose account it is and answers 401 `SESSION_EXPIRED` without one.",
        parameters=[CSRF_HEADER],
        request=InputSerializer,
        responses={200: ok(None, "LogoutEnvelope"), **errors(400, 401, 429)},
    )
    def post(self, request):
        data = self.InputSerializer(data=request.data or {})
        data.is_valid(raise_exception=True)
        if not data.validated_data.get("refresh") and request.COOKIES.get(REFRESH_COOKIE):
            _require_our_console(request)  # the cookie is doing the work: only our console may use it
        services.tokens_revoke(
            refresh_token=data.validated_data.get("refresh") or request.COOKIES.get(REFRESH_COOKIE),
            everywhere=data.validated_data["everywhere"],
        )
        response = self.respond(message="Signed out.")
        clear_refresh_cookie(response)
        return response


class WsTicketApi(BaseApi):
    required_role = "VIEWER"
    throttle_scope = "auth"

    class OutputSerializer(serializers.Serializer):
        ticket = serializers.CharField()
        expires_in = serializers.IntegerField(help_text="Seconds the ticket stays valid (30).")

    @extend_schema(
        tags=[TAG],
        request=None,
        summary="Short-lived ticket to open the live WebSocket",
        description="Browsers cannot set headers on a WebSocket, so the console fetches a signed 30-second ticket here and "
        "connects to `/ws/junctions/{id}/?ticket=...`. The ticket is a signed token valid for 30 seconds (it may be reused inside that window) that carries the user and role; it is not a login token and grants read-only access to the live stream.",
        responses={200: ok(OutputSerializer, "WsTicketEnvelope"), **errors(401, 403, 429)},
    )
    def post(self, request):
        principal = principal_of(request)
        if principal.kind != "user":
            raise Unauthenticated("Tickets are for signed-in users.")
        return self.respond({"ticket": services.ws_ticket_issue(principal), "expires_in": services.WS_TICKET_MAX_AGE})


class MeApi(BaseApi):
    required_role = "VIEWER"
    throttle_scope = "read"

    @extend_schema(
        tags=[TAG],
        summary="Who am I",
        description="Returns the signed-in user (the role is the current one from the database). Tokens hold no email or "
        "other personal data, so this does one indexed lookup.",
        responses={200: ok(UserOutput, "MeEnvelope"), **errors(401, 429)},
    )
    def get(self, request):
        principal = principal_of(request)
        if principal.kind != "user":
            raise Unauthenticated("Not a user session.")
        user = selectors.user_get(principal.id)
        return self.respond({"id": user.pk, "email": user.email, "role": user.role})


class SessionOutput(serializers.Serializer):
    id = serializers.UUIDField()
    user_agent = serializers.CharField(help_text="The browser or script that signed in (truncated to 200 characters).")
    created_at = serializers.DateTimeField()
    last_seen_at = serializers.DateTimeField(help_text="Last token refresh.")
    current = serializers.BooleanField(help_text="True for the session making this request.")


class SessionsApi(BaseApi):
    required_role = "VIEWER"
    throttle_scope = "auth"

    @extend_schema(
        tags=[TAG],
        summary="My signed-in devices",
        description="Every active sign-in of the calling user, newest first (max 50).",
        responses={200: ok(SessionOutput, "SessionsEnvelope", many=True), **errors(401, 429)},
    )
    def get(self, request):
        principal = principal_of(request)
        if principal.kind != "user":
            raise Unauthenticated("Not a user session.")
        return self.respond(services.sessions_list(user_id=principal.id, current_session_id=principal.session_id))


class SessionDetailApi(BaseApi):
    required_role = "VIEWER"
    throttle_scope = "auth"

    @extend_schema(
        tags=[TAG],
        summary="Sign one device out",
        description="Deletes one of your own sessions: its access and refresh tokens stop working at once. Another user's "
        "session id returns 404.",
        request=None,
        responses={200: ok(None, "SessionRevokedEnvelope"), **errors(401, 404, 429)},
    )
    def delete(self, request, session_id):
        principal = principal_of(request)
        if principal.kind != "user":
            raise Unauthenticated("Not a user session.")
        services.session_revoke(user_id=principal.id, session_id=session_id)
        return self.respond(message="Session ended.")


class PasswordApi(BaseApi):
    required_role = "VIEWER"
    throttle_scope = "login"  # guessing the current password is a login attempt

    class InputSerializer(StrictInputSerializer):
        current_password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)
        new_password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)

    @extend_schema(
        tags=[TAG],
        summary="Change my password",
        description="Needs the current password. The new one must be at least 12 characters and not a common password. "
        "Every session of the account ends (all devices must sign in again), because `token_version` is rotated.",
        request=InputSerializer,
        responses={200: ok(None, "PasswordChangedEnvelope"), **errors(400, 401, 429)},
    )
    def post(self, request):
        principal = principal_of(request)
        if principal.kind != "user":
            raise Unauthenticated("Not a user session.")
        data = self.InputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.password_change(user_id=principal.id, **data.validated_data)
        response = self.respond(message="Password changed. Sign in again.")
        clear_refresh_cookie(response)
        return response
