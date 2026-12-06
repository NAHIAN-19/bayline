"""ADMIN-only management of people and machine credentials. Roles: VIEWER < OPERATOR < ADMIN."""

from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import serializers

from app.accounts import selectors, services
from app.accounts.models import DeviceScope, Role
from app.shared.apis import BaseApi
from app.shared.docs import errors, ok
from app.shared.listing import ListQuery, parse_query, sort_choices
from app.shared.permissions import correlation_of, principal_of
from app.shared.serializers import StrictInputSerializer

TAG = "Administration"
PAGE_PARAMS = [
    OpenApiParameter("search", str, description="Case-insensitive substring match."),
    OpenApiParameter("limit", int, description="1-100, default 50."),
    OpenApiParameter("offset", int, description="Rows to skip, default 0."),
]


class UserItem(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=Role.choices)
    is_active = serializers.BooleanField()
    created_at = serializers.DateTimeField()
    active_sessions = serializers.IntegerField(required=False, help_text="Signed-in devices right now (list only).")


class UserPage(serializers.Serializer):
    items = UserItem(many=True)
    total = serializers.IntegerField(help_text="Rows matching the filters, before paging.")
    limit = serializers.IntegerField()
    offset = serializers.IntegerField()


def _user_dict(u) -> dict:
    return {"id": u.pk, "email": u.email, "role": u.role, "is_active": u.is_active, "created_at": u.created_at}


class UsersApi(BaseApi):
    """GET list / POST create share one path: both ADMIN, different throttles."""

    required_role = "ADMIN"

    def initial(self, request, *args, **kwargs):
        self.throttle_scope = "admin_write" if request.method == "POST" else "admin_read"
        super().initial(request, *args, **kwargs)

    class Query(ListQuery):
        role = serializers.ChoiceField(choices=Role.choices, required=False)
        is_active = serializers.BooleanField(required=False)
        sort = serializers.ChoiceField(choices=sort_choices("email", "created_at", "role"), required=False)

    class CreateInput(StrictInputSerializer):
        email = serializers.EmailField(max_length=254)
        password = serializers.CharField(
            max_length=128,
            trim_whitespace=False,
            write_only=True,
            help_text="At least 12 characters, not a common password.",
        )
        role = serializers.ChoiceField(choices=Role.choices, default=Role.VIEWER)

    @extend_schema(
        tags=[TAG],
        operation_id="users_list",
        summary="List users",
        description="ADMIN only. Search by email, filter by role and active status, sort by email, creation time or role "
        "(prefix `-` for descending). Offset pages with a `total`.",
        parameters=[
            *PAGE_PARAMS,
            OpenApiParameter("role", str, enum=Role.values),
            OpenApiParameter("is_active", bool),
            OpenApiParameter(
                "sort", str, enum=sort_choices("email", "created_at", "role"), description="Default `email`."
            ),
        ],
        responses={200: ok(UserPage, "UserListEnvelope"), **errors(400, 401, 403, 429)},
    )
    def get(self, request):
        return self.respond(selectors.user_list(**parse_query(self.Query, request)))

    @extend_schema(
        tags=[TAG],
        operation_id="users_create",
        summary="Create a user",
        description="ADMIN only. Creates an account with the given role. The email is unique ignoring case.",
        request=CreateInput,
        responses={201: ok(UserItem, "UserCreatedEnvelope"), **errors(400, 401, 403, 429)},
        examples=[
            OpenApiExample(
                "New operator",
                value={"email": "shift.lead@example.com", "password": "a long passphrase 42", "role": "OPERATOR"},
                request_only=True,
            )
        ],
    )
    def post(self, request):
        data = self.CreateInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = services.user_create(
            actor=principal_of(request), correlation_id=correlation_of(request), **data.validated_data
        )
        return self.respond(_user_dict(user), message="User created.", status_code=201)


class UserDetailApi(BaseApi):
    required_role = "ADMIN"
    throttle_scope = "admin_write"

    class UpdateInput(StrictInputSerializer):
        role = serializers.ChoiceField(choices=Role.choices, required=False)
        is_active = serializers.BooleanField(required=False)
        password = serializers.CharField(
            max_length=128, trim_whitespace=False, write_only=True, required=False, help_text="Reset to this password."
        )

        def validate(self, attrs):
            if not attrs:
                raise serializers.ValidationError("Send at least one field to change.")
            return attrs

    @extend_schema(
        tags=[TAG],
        operation_id="users_update",
        summary="Change a user's role, status or password",
        description="ADMIN only. A change to the role, the active flag or the password signs that user out of every device at once "
        "(their `token_version` rotates). You cannot change **your own** role or status (`409 CANNOT_MODIFY_SELF`), so the last "
        "administrator cannot lock themselves out. Users are deactivated, never deleted: the audit trail keeps pointing at them.",
        request=UpdateInput,
        responses={200: ok(UserItem, "UserUpdatedEnvelope"), **errors(400, 401, 403, 404, 409, 429)},
    )
    def patch(self, request, user_id):
        data = self.UpdateInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = services.user_update(
            actor=principal_of(request),
            user_id=user_id,
            role=v.get("role"),
            is_active=v.get("is_active"),
            password=v.get("password"),
            correlation_id=correlation_of(request),
        )
        return self.respond(_user_dict(user), message="User updated.")


class UserSignOutApi(BaseApi):
    required_role = "ADMIN"
    throttle_scope = "admin_write"

    class OutputSerializer(serializers.Serializer):
        sessions_ended = serializers.IntegerField(help_text="Devices that were signed in and are now signed out.")

    @extend_schema(
        tags=[TAG],
        operation_id="users_sign_out",
        summary="Sign a user out of every device",
        description="ADMIN only. Ends every sign-in of that person at once: their access tokens stop working on the very next "
        "request and their open live streams close. The account stays active, so they can sign in again (to lock them out "
        "as well, deactivate the account). Not for your own account (`409 CANNOT_MODIFY_SELF`). Recorded in the audit log.",
        request=None,
        responses={200: ok(OutputSerializer, "UserSignedOutEnvelope"), **errors(401, 403, 404, 409, 429)},
    )
    def post(self, request, user_id):
        ended = services.user_sign_out(
            actor=principal_of(request), user_id=user_id, correlation_id=correlation_of(request)
        )
        return self.respond({"sessions_ended": ended}, message="User signed out.")


# ------------------------------------------------------------------------------------------------- devices
class DeviceItem(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    scope = serializers.ChoiceField(choices=DeviceScope.values)
    key_prefix = serializers.CharField(
        help_text="First 8 characters after `bl_`: identifies the key. The secret is never shown again."
    )
    is_active = serializers.BooleanField()
    created_at = serializers.DateTimeField()


class DeviceCreated(DeviceItem):
    key = serializers.CharField(help_text="The full key. Shown ONCE, here. Send as `Authorization: Device <key>`.")


class DevicePage(serializers.Serializer):
    items = DeviceItem(many=True)
    total = serializers.IntegerField()
    limit = serializers.IntegerField()
    offset = serializers.IntegerField()


def _device_dict(d) -> dict:
    return {
        "id": d.pk,
        "name": d.name,
        "scope": d.scope,
        "key_prefix": d.key_prefix,
        "is_active": d.is_active,
        "created_at": d.created_at,
    }


class DevicesApi(BaseApi):
    required_role = "ADMIN"

    def initial(self, request, *args, **kwargs):
        self.throttle_scope = "admin_write" if request.method == "POST" else "admin_read"
        super().initial(request, *args, **kwargs)

    class Query(ListQuery):
        scope = serializers.ChoiceField(choices=DeviceScope.values, required=False)
        is_active = serializers.BooleanField(required=False)
        sort = serializers.ChoiceField(choices=sort_choices("name", "created_at", "scope"), required=False)

    class CreateInput(StrictInputSerializer):
        name = serializers.CharField(min_length=1, max_length=80)
        scope = serializers.ChoiceField(choices=DeviceScope.values)

    @extend_schema(
        tags=[TAG],
        operation_id="devices_list",
        summary="List device keys",
        description="ADMIN only. Machine credentials (sensors and controllers). Search by name or key prefix, filter by scope "
        "and active status, sort by name, creation time or scope. Secrets are never returned.",
        parameters=[
            *PAGE_PARAMS,
            OpenApiParameter("scope", str, enum=DeviceScope.values),
            OpenApiParameter("is_active", bool),
            OpenApiParameter(
                "sort", str, enum=sort_choices("name", "created_at", "scope"), description="Default `name`."
            ),
        ],
        responses={200: ok(DevicePage, "DeviceListEnvelope"), **errors(400, 401, 403, 429)},
    )
    def get(self, request):
        return self.respond(selectors.device_list(**parse_query(self.Query, request)))

    @extend_schema(
        tags=[TAG],
        operation_id="devices_create",
        summary="Create a device key",
        description="ADMIN only. Scope TELEMETRY may post sensor events; CONTROLLER may post acknowledgements. The key is returned "
        "once, in this response, and only its hash is stored.",
        request=CreateInput,
        responses={201: ok(DeviceCreated, "DeviceCreatedEnvelope"), **errors(400, 401, 403, 429)},
    )
    def post(self, request):
        data = self.CreateInput(data=request.data)
        data.is_valid(raise_exception=True)
        device, key = services.device_create(
            actor=principal_of(request), correlation_id=correlation_of(request), **data.validated_data
        )
        return self.respond({**_device_dict(device), "key": key}, message="Device key created.", status_code=201)


class DeviceDetailApi(BaseApi):
    required_role = "ADMIN"
    throttle_scope = "admin_write"

    class UpdateInput(StrictInputSerializer):
        name = serializers.CharField(min_length=1, max_length=80, required=False)
        is_active = serializers.BooleanField(
            required=False, help_text="false revokes the key at once (it can be re-enabled)."
        )

        def validate(self, attrs):
            if not attrs:
                raise serializers.ValidationError("Send at least one field to change.")
            return attrs

    @extend_schema(
        tags=[TAG],
        operation_id="devices_update",
        summary="Rename or revoke a device key",
        description="ADMIN only. `is_active: false` revokes the key: the next request with it gets 401. To rotate a key, create a "
        "new one, switch the device over, then revoke the old one.",
        request=UpdateInput,
        responses={200: ok(DeviceItem, "DeviceUpdatedEnvelope"), **errors(400, 401, 403, 404, 429)},
    )
    def patch(self, request, device_id):
        data = self.UpdateInput(data=request.data)
        data.is_valid(raise_exception=True)
        device = services.device_update(
            actor=principal_of(request),
            device_id=device_id,
            correlation_id=correlation_of(request),
            **{k: data.validated_data.get(k) for k in ("name", "is_active")},
        )
        return self.respond(_device_dict(device), message="Device key updated.")


class DeviceRotateKeyApi(BaseApi):
    required_role = "ADMIN"
    throttle_scope = "admin_write"

    @extend_schema(
        tags=[TAG],
        operation_id="devices_rotate_key",
        summary="Replace a device's key",
        description="ADMIN only. Use it when a key leaked or someone who knew it left. The old key stops working at once and "
        "the new one is returned ONCE, in this response (only its hash is stored). The device keeps its name, scope and history; "
        "a revoked device stays revoked. Put the new key on the device straight away: until then it gets 401. Recorded in "
        "the audit log (never the key).",
        request=None,
        responses={200: ok(DeviceCreated, "DeviceKeyRotatedEnvelope"), **errors(401, 403, 404, 429)},
    )
    def post(self, request, device_id):
        device, key = services.device_key_rotate(
            actor=principal_of(request), device_id=device_id, correlation_id=correlation_of(request)
        )
        return self.respond({**_device_dict(device), "key": key}, message="Device key replaced.")
