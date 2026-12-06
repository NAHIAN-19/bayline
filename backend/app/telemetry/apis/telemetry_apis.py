from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import serializers

from app.junctions.domain.types import EventKind, VehicleType
from app.shared import validators
from app.shared.apis import BaseApi
from app.shared.docs import errors, ok
from app.shared.permissions import principal_of
from app.shared.serializers import AwareDateTimeField, StrictInputSerializer, StrictIntegerField
from app.telemetry import services

EXAMPLE = {
    "event_id": "7f1c9a52-3b0e-4c1d-9a55-0f2d6a1e8b11",
    "junction_id": "0b9f7c1e-0f5a-4c53-8a2e-3a6c1d9f1a10",
    "direction": "N",
    "vehicle_id": "TRUCK-17",
    "vehicle_type": "TRUCK",
    "event_type": "VEHICLE_ARRIVED",
    "sequence_no": 42,
    "timestamp": "2026-12-07T04:15:30Z",
}


class TelemetryEventApi(BaseApi):
    required_role = "OPERATOR"
    device_scope = "TELEMETRY"
    throttle_scope = "telemetry"

    class InputSerializer(StrictInputSerializer):
        event_id = serializers.CharField(
            max_length=64,
            trim_whitespace=False,
            validators=[validators.ascii_id],
            help_text="Globally unique. A repeat is a duplicate.",
        )
        junction_id = serializers.UUIDField()
        direction = serializers.CharField(
            max_length=8, trim_whitespace=False, help_text="Must exist in the junction's configuration."
        )
        vehicle_id = serializers.CharField(max_length=64, trim_whitespace=False, validators=[validators.ascii_id])
        vehicle_type = serializers.ChoiceField(
            choices=[v.value for v in VehicleType],
            help_text="Priority: EMERGENCY > TRUCK > FORKLIFT > EMPLOYEE_VEHICLE.",
        )
        event_type = serializers.ChoiceField(choices=[e.value for e in EventKind])
        sequence_no = StrictIntegerField(
            min_value=0,
            max_value=2**53 - 1,
            help_text="Monotonic PER VEHICLE. An event older than the last one seen for that vehicle is ignored.",
        )
        timestamp = AwareDateTimeField(
            help_text="Device clock, ISO-8601 with offset, within [-24 h, +60 s] of server time. Wait time is measured with server receive time, never this value."
        )

        def validate_timestamp(self, value):
            validators.within_window(value)
            return value

    class OutputSerializer(serializers.Serializer):
        event_id = serializers.CharField()
        outcome = serializers.ChoiceField(
            choices=["APPLIED", "IGNORED_STALE", "IGNORED_REDUNDANT", "IGNORED_INCONSISTENT"],
            help_text="APPLIED changed the queue. IGNORED_STALE: older than the vehicle's last sequence. IGNORED_REDUNDANT: arrival "
            "while already present / clear while absent. IGNORED_INCONSISTENT: cleared from a different direction than it arrived.",
        )
        duplicate = serializers.BooleanField(
            help_text="True when this event_id was already processed: the stored outcome is returned."
        )
        queue_counts = serializers.DictField(
            child=serializers.IntegerField(), help_text="Vehicles queued per direction (never negative)."
        )
        mode = serializers.CharField()
        version = serializers.IntegerField(help_text="Junction state version after this event.")

    @extend_schema(
        tags=["Telemetry"],
        summary="Report a vehicle arrival or clearance",
        description="Idempotent and out-of-order safe. `201` the first time an `event_id` is seen (even if the event was ignored as "
        "stale or redundant); `200` with `duplicate: true` for a repeat. An EMERGENCY arrival triggers a safe, immediate "
        "transition to its direction (YELLOW -> ALL_RED -> GREEN; the clearance is never skipped).\n\n"
        "Runs under the junction's row lock, so events arriving milliseconds apart are applied one after another. If the lock "
        "cannot be taken within 2 s the call returns `503 JUNCTION_BUSY` and nothing changes: retry the same `event_id`.\n\n"
        "Accepts an OPERATOR (or ADMIN) bearer token, or a device key with scope `TELEMETRY`.",
        request=InputSerializer,
        responses={
            201: ok(OutputSerializer, "TelemetryCreatedEnvelope"),
            200: ok(OutputSerializer, "TelemetryDuplicateEnvelope"),
            **errors(400, 401, 403, 404, 409, 429, 503),
        },
        examples=[OpenApiExample("Truck arrives from the north", value=EXAMPLE, request_only=True)],
    )
    def post(self, request):
        data = self.InputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        result = services.telemetry_event_ingest(
            actor=principal_of(request),
            payload=data.validated_data,
            correlation_id=getattr(request._request, "request_id", None),
        )
        body = {k: getattr(result, k) for k in ("event_id", "outcome", "duplicate", "queue_counts", "mode", "version")}
        return self.respond(
            body,
            message="Duplicate event; stored outcome returned." if result.duplicate else "Event recorded.",
            status_code=200 if result.duplicate else 201,
        )
