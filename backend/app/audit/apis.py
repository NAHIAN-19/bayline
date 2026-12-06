from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers

from app.shared.apis import BaseApi
from app.shared.docs import errors, ok
from app.shared.listing import ListQuery
from app.shared.serializers import AwareDateTimeField

from . import selectors
from .models import AdminAction, AdminTarget


class ActorOut(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField()


class AdminAuditItem(serializers.Serializer):
    id = serializers.IntegerField()
    occurred_at = serializers.DateTimeField()
    action = serializers.ChoiceField(choices=AdminAction.choices)
    target_type = serializers.ChoiceField(choices=AdminTarget.choices)
    target_id = serializers.CharField()
    target_label = serializers.CharField(help_text="The email, device name or junction code at the time of the change.")
    detail = serializers.DictField(
        help_text="What changed, as `{field: {from, to}}` under `changes`. Passwords and keys are never recorded; "
        "a password reset appears as the word `reset`."
    )
    correlation_id = serializers.UUIDField(
        allow_null=True, help_text="The X-Request-ID of the request, to find it in the logs."
    )
    actor = ActorOut(allow_null=True, help_text="Null when the system did it.")


class AdminAuditPage(serializers.Serializer):
    items = AdminAuditItem(many=True)
    total = serializers.IntegerField()
    limit = serializers.IntegerField()
    offset = serializers.IntegerField()


class AdminAuditApi(BaseApi):
    required_role = "ADMIN"
    throttle_scope = "admin_read"

    class Query(ListQuery):
        action = serializers.ChoiceField(choices=AdminAction.choices, required=False)
        target_type = serializers.ChoiceField(choices=AdminTarget.choices, required=False)
        actor_id = serializers.IntegerField(required=False, min_value=1)
        sort = serializers.ChoiceField(choices=["newest", "oldest"], required=False, default="newest")
        since = AwareDateTimeField(required=False)
        until = AwareDateTimeField(required=False)

        def validate(self, attrs):
            if attrs.get("since") and attrs.get("until") and attrs["since"] > attrs["until"]:
                raise serializers.ValidationError({"from": ["`from` must not be after `to`."]})
            return attrs

    @extend_schema(
        tags=["Administration"],
        operation_id="admin_audit_list",
        summary="Who changed what (administrative audit log)",
        description="ADMIN only. Every change to accounts, device keys and junctions, newest first: who did it, to what, "
        "and the old and new values. Append-only. Search matches the target (email, device name, junction code), the "
        "actor's email or the action. Junction signal history is separate: `GET /api/junctions/{id}/history`.",
        parameters=[
            OpenApiParameter(
                "search", str, description="Case-insensitive substring of the target, actor email or action."
            ),
            OpenApiParameter("action", str, enum=AdminAction.values),
            OpenApiParameter("target_type", str, enum=AdminTarget.values),
            OpenApiParameter("actor_id", int, description="The administrator or operator who acted."),
            OpenApiParameter("sort", str, enum=["newest", "oldest"], description="Default `newest`."),
            OpenApiParameter("from", str, description="ISO-8601 with offset. Inclusive."),
            OpenApiParameter("to", str, description="ISO-8601 with offset. Inclusive."),
            OpenApiParameter("limit", int, description="1-100, default 50."),
            OpenApiParameter("offset", int, description="Rows to skip, default 0."),
        ],
        responses={200: ok(AdminAuditPage, "AdminAuditEnvelope"), **errors(400, 401, 403, 429)},
    )
    def get(self, request):
        aliases = {"from": "since", "to": "until"}
        raw = {}
        for key, values in request.query_params.lists():
            mapped = aliases.get(key, key if key not in aliases.values() else "?" + key)
            raw[mapped] = values[-1]
        query = self.Query(data=raw)
        query.is_valid(raise_exception=True)
        q = dict(query.validated_data)
        q["oldest_first"] = q.pop("sort") == "oldest"
        return self.respond(selectors.admin_audit_list(**q))
