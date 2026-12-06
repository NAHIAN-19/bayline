from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import serializers

from app.junctions import services
from app.junctions.domain.types import CommandType
from app.shared import validators
from app.shared.apis import BaseApi
from app.shared.docs import errors, ok
from app.shared.exceptions import ValidationFailed
from app.shared.permissions import principal_of
from app.shared.serializers import StrictInputSerializer, StrictIntegerField

from .serializers_out import CommandResultOut


class JunctionCommandApi(BaseApi):
    required_role = "OPERATOR"
    throttle_scope = "command"

    class InputSerializer(StrictInputSerializer):
        type = serializers.ChoiceField(choices=[c.value for c in CommandType])
        direction = serializers.CharField(
            max_length=8,
            required=False,
            trim_whitespace=False,
            help_text="Required for MANUAL_GREEN_REQUEST. Must exist in the junction.",
        )
        ttl_seconds = StrictIntegerField(
            min_value=10,
            max_value=600,
            required=False,
            help_text="Manual hold length, 10-600 s (default 60). It expires automatically.",
        )

        def validate(self, attrs):
            if attrs["type"] == CommandType.MANUAL_GREEN_REQUEST and "direction" not in attrs:
                raise serializers.ValidationError({"direction": ["Required for MANUAL_GREEN_REQUEST."]})
            if attrs["type"] == CommandType.RETURN_TO_AUTOMATIC and ({"direction", "ttl_seconds"} & set(attrs)):
                raise serializers.ValidationError({"type": ["RETURN_TO_AUTOMATIC takes no direction or ttl_seconds."]})
            return attrs

    @extend_schema(
        tags=["Commands"],
        summary="Submit an operator intent",
        description="Operators send **intents**, never signal states. The engine decides whether and how to honour them, always "
        "through YELLOW -> ALL_RED -> GREEN.\n\n"
        "**Arbitration policy**\n"
        "* Conflicting operator requests are serialized by the junction lock: the first one wins. While a clearance toward another "
        "group is under way, a conflicting request gets `409 TRANSITION_IN_PROGRESS`; the same group again is a `NOOP`.\n"
        "* An EMERGENCY arrival beats a manual hold (the override is audited). A manual request during an EMERGENCY, DEGRADED or "
        "FAIL_SAFE junction gets `409 COMMAND_NOT_ALLOWED`.\n"
        "* A manual hold expires after `ttl_seconds`; control returns to AUTOMATIC through the normal clearance, never an instant jump.\n"
        "* `RETURN_TO_AUTOMATIC` is immediate and leaves the phase alone. From FAIL_SAFE it is allowed only once the controller is "
        "ONLINE and reports ALL_RED.\n\n"
        "Send an `Idempotency-Key` header to make retries safe: replaying it returns the stored result with `replayed: true`. "
        "Reusing a key for a different request returns `409 IDEMPOTENCY_KEY_REUSED`.",
        parameters=[
            OpenApiParameter(
                "Idempotency-Key",
                str,
                OpenApiParameter.HEADER,
                required=False,
                description="1-64 characters of A-Z a-z 0-9 _ -. Unique per user.",
            )
        ],
        request=InputSerializer,
        responses={
            202: ok(CommandResultOut, "CommandAcceptedEnvelope"),
            200: ok(CommandResultOut, "CommandNoopEnvelope"),
            **errors(400, 401, 403, 404, 409, 429, 503),
        },
        examples=[
            OpenApiExample(
                "Hold East-West green for 60 s",
                value={"type": "MANUAL_GREEN_REQUEST", "direction": "E", "ttl_seconds": 60},
                request_only=True,
            ),
            OpenApiExample("Hand control back", value={"type": "RETURN_TO_AUTOMATIC"}, request_only=True),
        ],
    )
    def post(self, request, junction_id):
        data = self.InputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        key = request.headers.get("Idempotency-Key")
        if key is not None:
            try:
                validators.ascii_id(key)
            except Exception:  # noqa: BLE001 - DjangoValidationError -> field error
                raise ValidationFailed(
                    fields={"Idempotency-Key": ["Use 1-64 characters from A-Z a-z 0-9 _ -."]}
                ) from None
        v = data.validated_data
        body, status_code = services.junction_command_submit(
            actor=principal_of(request),
            junction_id=junction_id,
            command_type=CommandType(v["type"]),
            direction=v.get("direction"),
            ttl_seconds=v.get("ttl_seconds"),
            idempotency_key=key,
            correlation_id=getattr(request._request, "request_id", None),
        )
        return self.respond(
            body, message="Command accepted." if status_code == 202 else "No change needed.", status_code=status_code
        )
