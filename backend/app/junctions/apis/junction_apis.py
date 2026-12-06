import re

from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import serializers

from app.junctions import selectors, services
from app.junctions.domain.types import AuditEvent, Mode
from app.junctions.models import JunctionStatus
from app.shared.apis import BaseApi
from app.shared.docs import errors, ok
from app.shared.exceptions import ValidationFailed
from app.shared.listing import parse_query, sort_choices
from app.shared.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.shared.permissions import correlation_of, principal_of
from app.shared.serializers import AwareDateTimeField, StrictInputSerializer, StrictIntegerField

from .serializers_out import STATUSES, HistoryOut, JunctionListItem, SnapshotOut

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
    presence_max_seconds = StrictIntegerField(
        min_value=0,
        max_value=86400,
        required=False,
        help_text="A vehicle reported present for longer than this while the junction runs AUTOMATIC is treated as a sensor "
        "ghost and dropped from the queue. 0 never expires; otherwise 60-86400 (default 1800). Operators can pause the "
        "sweep during an incident with `PUT /api/junctions/{id}/queue-hold`.",
    )

    def validate_presence_max_seconds(self, value):
        if 0 < value < 60:
            raise serializers.ValidationError("Use 0 (never) or at least 60 seconds.")
        return value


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

    class ListQueryInput(StrictInputSerializer):
        search = serializers.CharField(required=False, max_length=80)
        mode = serializers.ChoiceField(choices=[m.value for m in Mode], required=False)
        controller_status = serializers.ChoiceField(choices=["ONLINE", "OFFLINE", "UNKNOWN"], required=False)
        status = serializers.ChoiceField(choices=STATUSES, required=False)
        sort = serializers.ChoiceField(choices=sort_choices(*selectors.JUNCTION_SORTS), required=False)
        limit = serializers.IntegerField(min_value=1, max_value=100, required=False, default=100)

    @extend_schema(
        tags=["Junctions"],
        operation_id="junctions_list",
        summary="List junctions",
        description="Up to 100 junctions with their mode and controller status. VIEWER or above. Search by code or name, filter by "
        "mode or controller status, sort by code, name, mode or last change (prefix `-` for descending; default `code`).",
        parameters=[
            OpenApiParameter("search", str, description="Case-insensitive substring of the code or name."),
            OpenApiParameter("mode", str, enum=[m.value for m in Mode]),
            OpenApiParameter("controller_status", str, enum=["ONLINE", "OFFLINE", "UNKNOWN"]),
            OpenApiParameter("status", str, enum=JunctionStatus.values, description="ACTIVE or OUT_OF_SERVICE."),
            OpenApiParameter("sort", str, enum=sort_choices(*selectors.JUNCTION_SORTS)),
            OpenApiParameter("limit", int, description="1-100, default 100."),
        ],
        responses={200: ok(JunctionListItem, "JunctionListEnvelope", many=True), **errors(400, 401, 403, 429)},
    )
    def get(self, request):
        return self.respond(selectors.junction_list(**parse_query(self.ListQueryInput, request)))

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
            correlation_id=correlation_of(request),
        )
        return self.respond(snapshot, message="Junction created.", status_code=201)


class JunctionDetailApi(BaseApi):
    """GET (VIEWER) / PATCH and DELETE (ADMIN) share one path, so role and throttle depend on the method."""

    def initial(self, request, *args, **kwargs):
        if request.method in ("PATCH", "DELETE"):
            self.required_role, self.throttle_scope = "ADMIN", "junction_create"
        else:
            self.required_role, self.throttle_scope = "VIEWER", "read"
        super().initial(request, *args, **kwargs)

    class UpdateInput(StrictInputSerializer):
        name = serializers.CharField(min_length=1, max_length=80, required=False)
        timings = TimingsInput(required=False)
        controller_mode = serializers.ChoiceField(choices=["AUTO", "MANUAL"], required=False)

        def validate(self, attrs):
            if not attrs:
                raise serializers.ValidationError("Send at least one field to change.")
            return attrs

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

    @extend_schema(
        tags=["Junctions"],
        operation_id="junctions_update",
        summary="Tune a junction",
        description="ADMIN only. Change the name, timings or controller mode. Only the fields you send change, and nothing happens "
        "(no audit entry, no push) if the values are the same. The phase groups and directions cannot be edited: re-wiring a "
        "live junction is a new junction. The clearance minimums (`yellow_seconds >= 5`, `all_red_seconds >= 2`) apply here too. "
        "Every change is audited as `JUNCTION_UPDATED` with the old and new values.",
        request=UpdateInput,
        responses={200: ok(SnapshotOut, "JunctionUpdatedEnvelope"), **errors(400, 401, 403, 404, 429, 503)},
    )
    def patch(self, request, junction_id):
        data = self.UpdateInput(data=request.data)
        data.is_valid(raise_exception=True)
        snapshot = services.junction_update(
            actor=principal_of(request),
            junction_id=junction_id,
            payload=data.validated_data,
            correlation_id=correlation_of(request),
        )
        return self.respond(snapshot, message="Junction updated.")

    @extend_schema(
        tags=["Junctions"],
        operation_id="junctions_retire",
        summary="Retire (delete) a junction",
        description="ADMIN only. The junction must be `OUT_OF_SERVICE` first (`409 JUNCTION_NOT_OUT_OF_SERVICE` otherwise), so "
        "one that is still running cannot vanish. Its audit history is immutable, so it is retired, not erased: status "
        "`RETIRED`, no commands, telemetry or edits any more (404), hidden from the list unless `?status=RETIRED`, its "
        "snapshot and history stay readable, and its code stays reserved. It cannot be undone through the API.",
        request=None,
        responses={200: ok(SnapshotOut, "JunctionRetiredEnvelope"), **errors(401, 403, 404, 409, 429, 503)},
    )
    def delete(self, request, junction_id):
        snapshot = services.junction_retire(
            actor=principal_of(request), junction_id=junction_id, correlation_id=correlation_of(request)
        )
        return self.respond(snapshot, message="Junction retired.")


class JunctionQueueHoldApi(BaseApi):
    """PUT starts a hold, DELETE ends it. OPERATOR, because the operator on shift is who sees the accident."""

    required_role = "OPERATOR"
    throttle_scope = "command"

    class HoldInput(StrictInputSerializer):
        ttl_seconds = StrictIntegerField(
            min_value=60, max_value=14400, required=False, default=1800, help_text="60-14400 s (default 1800)."
        )

    @extend_schema(
        tags=["Commands"],
        operation_id="junctions_queue_hold_set",
        summary="Pause ghost-vehicle expiry (incident hold)",
        description="Use when vehicles are really stuck (accident, roadworks) and you want their queue kept. While the hold "
        "lasts, vehicles that have been present for a long time are not written off as sensor ghosts. It ends by itself after "
        "`ttl_seconds`, or sooner with DELETE; after it ends everyone gets a fresh expiry window. It never changes a signal. "
        "Audited as `QUEUE_HOLD_SET`.",
        request=HoldInput,
        responses={200: ok(SnapshotOut, "QueueHoldSetEnvelope"), **errors(400, 401, 403, 404, 429, 503)},
    )
    def put(self, request, junction_id):
        data = self.HoldInput(data=request.data or {})
        data.is_valid(raise_exception=True)
        snapshot = services.junction_queue_hold_set(
            actor=principal_of(request),
            junction_id=junction_id,
            ttl_seconds=data.validated_data["ttl_seconds"],
            correlation_id=correlation_of(request),
        )
        return self.respond(snapshot, message="Queue hold started.")

    @extend_schema(
        tags=["Commands"],
        operation_id="junctions_queue_hold_release",
        summary="End an incident hold",
        description="Ends the hold now (a no-op if none is active). Vehicles get a fresh expiry window. Audited as "
        "`QUEUE_HOLD_RELEASED`.",
        request=None,
        responses={200: ok(SnapshotOut, "QueueHoldReleasedEnvelope"), **errors(401, 403, 404, 429, 503)},
    )
    def delete(self, request, junction_id):
        snapshot = services.junction_queue_hold_release(
            actor=principal_of(request),
            junction_id=junction_id,
            correlation_id=correlation_of(request),
        )
        return self.respond(snapshot, message="Queue hold ended.")


class JunctionStatusApi(BaseApi):
    """PUT sets the status. OPERATOR, because the person on shift is who sees the accident and who must act first."""

    required_role = "OPERATOR"
    throttle_scope = "command"

    class StatusInput(StrictInputSerializer):
        status = serializers.ChoiceField(choices=[JunctionStatus.ACTIVE.value, JunctionStatus.OUT_OF_SERVICE.value])
        reason = serializers.CharField(
            required=False,
            max_length=200,
            help_text="Required when taking a junction out of service (it goes in the audit log).",
        )

        def validate(self, attrs):
            if attrs["status"] == "OUT_OF_SERVICE" and not attrs.get("reason"):
                raise serializers.ValidationError({"reason": ["Say why the junction is being taken out of service."]})
            return attrs

    @extend_schema(
        tags=["Commands"],
        operation_id="junctions_status_set",
        summary="Take a junction out of service, or put it back",
        description="`OUT_OF_SERVICE` (needs a `reason`) drives the junction to the safe all red and holds it there: nothing "
        "progresses on its own, manual green and RETURN_TO_AUTOMATIC are refused (`JUNCTION_OUT_OF_SERVICE`), sensors keep "
        "reporting and the queues keep counting. Use it for an accident or roadworks, then direct traffic by hand.\n\n"
        "`ACTIVE` puts it back: the junction resumes AUTOMATIC if the controller confirms all red, otherwise it stays in "
        "FAIL_SAFE and an operator finishes with RETURN_TO_AUTOMATIC. Asking for the status it already has changes nothing. "
        "Audited as `JUNCTION_OUT_OF_SERVICE` / `JUNCTION_IN_SERVICE` with who and why.",
        request=StatusInput,
        responses={200: ok(SnapshotOut, "JunctionStatusEnvelope"), **errors(400, 401, 403, 404, 429, 503)},
    )
    def put(self, request, junction_id):
        data = self.StatusInput(data=request.data)
        data.is_valid(raise_exception=True)
        snapshot = services.junction_status_set(
            actor=principal_of(request),
            junction_id=junction_id,
            status=data.validated_data["status"],
            reason=data.validated_data.get("reason"),
            correlation_id=correlation_of(request),
        )
        message = (
            "Junction taken out of service." if snapshot["status"] == "OUT_OF_SERVICE" else "Junction is in service."
        )
        return self.respond(snapshot, message=message)


class HistoryQuery(StrictInputSerializer):
    event_type = serializers.ListField(
        child=serializers.ChoiceField(choices=[e.value for e in AuditEvent]), required=False, max_length=30
    )
    direction = serializers.CharField(required=False, max_length=8, trim_whitespace=False)
    mode = serializers.ChoiceField(choices=[m.value for m in Mode], required=False)
    actor_type = serializers.ChoiceField(choices=["SYSTEM", "OPERATOR", "DEVICE"], required=False)
    search = serializers.CharField(required=False, max_length=80)
    sort = serializers.ChoiceField(choices=["newest", "oldest"], required=False, default="newest")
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
            OpenApiParameter("actor_type", str, enum=["SYSTEM", "OPERATOR", "DEVICE"], description="Who caused it."),
            OpenApiParameter(
                "search",
                str,
                description="Case-insensitive substring over event type, direction, actor and the event details (e.g. a "
                "`vehicle_id` such as `TRUCK-7`). The only filter without an index: on a very large log combine it with `from`.",
            ),
            OpenApiParameter(
                "sort",
                str,
                enum=["newest", "oldest"],
                description="Log order. Default `newest`. Cursors work in both orders.",
            ),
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
            actor_type=q.get("actor_type"),
            search=q.get("search"),
            oldest_first=q["sort"] == "oldest",
            since=q.get("since"),
            until=q.get("until"),
            cursor=q.get("cursor"),
            limit=q["limit"],
        )
        return self.respond(page)


__all__ = ["ValidationFailed"]
