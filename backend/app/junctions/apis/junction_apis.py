import re

from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import serializers

from app.junctions import selectors, services
from app.junctions.domain.types import AuditEvent, Mode
from app.shared.apis import BaseApi
from app.shared.docs import errors, ok
from app.shared.exceptions import ValidationFailed
from app.shared.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.shared.permissions import principal_of
from app.shared.serializers import AwareDateTimeField, StrictInputSerializer, StrictIntegerField

from .serializers_out import HistoryOut, JunctionListItem, SnapshotOut

DIRECTION_RE = re.compile(r"[A-Z][A-Z0-9_]{0,7}")


class PhaseGroupInput(StrictInputSerializer):
    name = serializers.CharField(
        max_length=8, trim_whitespace=False, help_text="e.g. NS. Uppercase letters, digits, underscore; 1-8 characters."
    )
    directions = serializers.ListField(
        child=serializers.CharField(max_length=8, trim_whitespace=False),
        min_length=1,
        max_length=8,
        help_text="Unique across the whole junction.",
    )


class TimingsInput(StrictInputSerializer):
    yellow_seconds = StrictIntegerField(
        min_value=5, max_value=60, required=False, help_text="Minimum 5: mandatory clearance."
    )
    all_red_seconds = StrictIntegerField(
        min_value=2, max_value=60, required=False, help_text="Minimum 2: mandatory clearance."
    )
    min_green_seconds = StrictIntegerField(min_value=1, max_value=600, required=False)
    max_green_seconds = StrictIntegerField(
        min_value=2, max_value=3600, required=False, help_text="Must be greater than min_green_seconds."
    )
    ack_timeout_seconds = StrictIntegerField(min_value=1, max_value=60, required=False)
    recall_seconds = StrictIntegerField(
        min_value=0, max_value=3600, required=False, help_text="0 disables the sensor-failure fallback rotation."
    )


class JunctionsApi(BaseApi):
    """GET list (VIEWER) / POST create (ADMIN) share one path, so role and throttle depend on the method."""

    def initial(self, request, *args, **kwargs):
        if request.method == "POST":
            self.required_role, self.throttle_scope = "ADMIN", "junction_create"
        else:
            self.required_role, self.throttle_scope = "VIEWER", "read"
        super().initial(request, *args, **kwargs)

    class CreateInput(StrictInputSerializer):
        code = serializers.RegexField(
            r"\A[A-Z0-9]{1,8}\Z",
            trim_whitespace=False,
            help_text="Unique short code, e.g. B. Uppercase letters and digits, 1-8 characters.",
        )
        name = serializers.CharField(min_length=1, max_length=80)
        phase_groups = PhaseGroupInput(
            many=True,
            min_length=2,
            max_length=8,
            help_text="2-8 groups. Directions in one group may be GREEN together; different groups conflict.",
        )
        timings = TimingsInput(required=False)
        controller_mode = serializers.ChoiceField(
            choices=["AUTO", "MANUAL"],
            required=False,
            help_text="AUTO: the simulated controller acknowledges by itself.",
        )

    @extend_schema(
        tags=["Junctions"],
        operation_id="junctions_list",
        summary="List junctions",
        description="Up to 100 junctions with their mode and controller status. VIEWER or above.",
        responses={200: ok(JunctionListItem, "JunctionListEnvelope", many=True), **errors(401, 403, 429)},
    )
    def get(self, request):
        return self.respond(selectors.junction_list())

    @extend_schema(
        tags=["Junctions"],
        operation_id="junctions_create",
        summary="Create and configure a junction",
        description="ADMIN only. Topology is data: any 2-8 phase groups with 1-8 directions each. Directions must be unique across "
        "groups; `yellow_seconds >= 5` and `all_red_seconds >= 2` (the mandatory clearance cannot be configured away, and the database "
        "enforces it too). The new junction starts ALL_RED and the scheduler picks the first GREEN once the clearance has elapsed.",
        request=CreateInput,
        responses={201: ok(SnapshotOut, "JunctionCreatedEnvelope"), **errors(400, 401, 403, 429)},
        examples=[
            OpenApiExample(
                "Junction B",
                value={
                    "code": "B",
                    "name": "Junction B",
                    "phase_groups": [
                        {"name": "NS", "directions": ["N", "S"]},
                        {"name": "EW", "directions": ["E", "W"]},
                    ],
                    "timings": {"yellow_seconds": 5, "all_red_seconds": 2},
                    "controller_mode": "AUTO",
                },
                request_only=True,
            )
        ],
    )
    def post(self, request):
        data = self.CreateInput(data=request.data)
        data.is_valid(raise_exception=True)
        snapshot = services.junction_create(
            actor=principal_of(request),
            payload=data.validated_data,
            correlation_id=getattr(request._request, "request_id", None),
        )
        return self.respond(snapshot, message="Junction created.", status_code=201)


class JunctionDetailApi(BaseApi):
    required_role = "VIEWER"
    throttle_scope = "read"

    @extend_schema(
        tags=["Junctions"],
        operation_id="junctions_snapshot",
        summary="Live snapshot of one junction",
        description="Everything the console draws: configuration, **desired vs actual signals**, mode, controller status, queues, "
        "pending command and derived alerts. The same object is pushed over the WebSocket after every change.\n\n"
        "If a deadline is overdue (the background ticker stalled), the server advances it before answering, so a stall "
        "self-corrects. `server_time` + `next_wakeup_at` give a countdown immune to client clock skew.",
        responses={200: ok(SnapshotOut, "SnapshotEnvelope"), **errors(401, 403, 404, 429)},
    )
    def get(self, request, junction_id):
        return self.respond(services.junction_snapshot(junction_id=junction_id))


class HistoryQuery(StrictInputSerializer):
    event_type = serializers.ListField(
        child=serializers.ChoiceField(choices=[e.value for e in AuditEvent]), required=False, max_length=30
    )
    direction = serializers.CharField(required=False, max_length=8, trim_whitespace=False)
    mode = serializers.ChoiceField(choices=[m.value for m in Mode], required=False)
    since = AwareDateTimeField(required=False)
    until = AwareDateTimeField(required=False)
    cursor = serializers.IntegerField(required=False, min_value=1, max_value=2**62)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=MAX_LIMIT, default=DEFAULT_LIMIT)

    def validate_direction(self, value):
        if not DIRECTION_RE.fullmatch(value):
            raise serializers.ValidationError("Not a valid direction.")
        return value

    def validate(self, attrs):
        if attrs.get("since") and attrs.get("until") and attrs["since"] > attrs["until"]:
            raise serializers.ValidationError({"since": ["`from` must not be after `to`."]})
        return attrs


QUERY_ALIASES = {"from": "since", "to": "until"}


class JunctionHistoryApi(BaseApi):
    required_role = "VIEWER"
    throttle_scope = "read"

    @extend_schema(
        tags=["Audit"],
        summary="Immutable audit log of one junction",
        description="Every decision, command, controller ack, mode change and telemetry event, newest first. Entries can never be "
        "changed or deleted (enforced in the model and by a database trigger). Filters combine with AND; `event_type` may be "
        "repeated. Keyset pagination: pass `next_cursor` back as `cursor`. Unknown filter values return 400.",
        parameters=[
            OpenApiParameter(
                "event_type",
                {"type": "array", "items": {"type": "string", "enum": [e.value for e in AuditEvent]}},
                explode=True,
                description="Repeatable, e.g. `?event_type=PHASE_CHANGED&event_type=MODE_CHANGED`.",
            ),
            OpenApiParameter("direction", str, description="e.g. N."),
            OpenApiParameter("mode", str, enum=[m.value for m in Mode], description="The mode AFTER the event."),
            OpenApiParameter("from", str, description="ISO-8601 with offset. Inclusive."),
            OpenApiParameter("to", str, description="ISO-8601 with offset. Inclusive."),
            OpenApiParameter("cursor", int, description="`next_cursor` from the previous page."),
            OpenApiParameter("limit", int, description=f"1-{MAX_LIMIT}, default {DEFAULT_LIMIT}."),
        ],
        responses={200: ok(HistoryOut, "HistoryEnvelope"), **errors(400, 401, 403, 404, 429)},
    )
    def get(self, request, junction_id):
        raw = {}
        for key, values in request.query_params.lists():
            mapped = QUERY_ALIASES.get(key, key if key not in QUERY_ALIASES.values() else "?" + key)
            raw[mapped] = values if mapped == "event_type" else values[-1]
        query = HistoryQuery(data=raw)
        query.is_valid(raise_exception=True)
        q = query.validated_data
        page = selectors.audit_log_list(
            junction_id,
            event_types=q.get("event_type"),
            direction=q.get("direction"),
            mode=q.get("mode"),
            since=q.get("since"),
            until=q.get("until"),
            cursor=q.get("cursor"),
            limit=q["limit"],
        )
        return self.respond(page)


__all__ = ["ValidationFailed"]
