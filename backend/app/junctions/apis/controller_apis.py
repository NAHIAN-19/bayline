from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import serializers

from app.junctions import services
from app.junctions.domain.types import AckResult, Signal
from app.shared.apis import BaseApi
from app.shared.docs import errors, ok
from app.shared.permissions import principal_of
from app.shared.serializers import StrictInputSerializer, StrictIntegerField

from .serializers_out import AckResultOut


class ControllerAckApi(BaseApi):
    required_role = "OPERATOR"
    device_scope = "CONTROLLER"
    throttle_scope = "ack"

    class InputSerializer(StrictInputSerializer):
        junction_id = serializers.UUIDField()
        command_id = StrictIntegerField(min_value=1, max_value=2**62)
        result = serializers.ChoiceField(choices=[r.value for r in AckResult])
        reported_signals = serializers.DictField(
            child=serializers.ChoiceField(choices=[s.value for s in Signal]),
            required=False,
            help_text="What the controller says it is actually showing. Omit to report exactly what was commanded; send a different "
            "value to simulate a divergence. Conflicting greens here put the junction straight into FAIL_SAFE.",
        )

        def validate_reported_signals(self, value):
            if len(value) > 64:
                raise serializers.ValidationError("At most 64 directions.")
            return value

    @extend_schema(
        tags=["Controller"],
        summary="Simulate the controller's answer to a command",
        description="The controller's response is the **actual** state. Sending a command is not executing it: until an ACK arrives "
        "`desired_signals` and `actual_signals` differ, and phase timers have not started.\n\n"
        "* `ACK`: confirms. If `reported_signals` differs from what was commanded the junction goes DEGRADED (conflicting greens: FAIL_SAFE).\n"
        "* `NACK`: the controller refused -> DEGRADED (desired goes to the safe ALL_RED, re-sent up to twice, then FAIL_SAFE).\n"
        "* `OFFLINE`: the controller is unreachable -> FAIL_SAFE (all red).\n"
        "* **Delayed ACK**: send an ACK after the command's deadline. It is recorded as `late`; it only counts if it still matches the "
        "current desired state.\n"
        "* A repeat for an already-resolved command is a harmless no-op (`outcome: NOOP`).\n\n"
        "`command_id` must belong to `junction_id`, otherwise `404`. Accepts an OPERATOR bearer token or a device key with scope `CONTROLLER`.",
        request=InputSerializer,
        responses={200: ok(AckResultOut, "AckEnvelope"), **errors(400, 401, 403, 404, 429, 503)},
        examples=[
            OpenApiExample(
                "Healthy ACK",
                value={"junction_id": "0b9f7c1e-0f5a-4c53-8a2e-3a6c1d9f1a10", "command_id": 12, "result": "ACK"},
                request_only=True,
            ),
            OpenApiExample(
                "Divergent ACK",
                value={
                    "junction_id": "0b9f7c1e-0f5a-4c53-8a2e-3a6c1d9f1a10",
                    "command_id": 12,
                    "result": "ACK",
                    "reported_signals": {"N": "RED", "S": "RED", "E": "GREEN", "W": "GREEN"},
                },
                request_only=True,
            ),
        ],
    )
    def post(self, request):
        data = self.InputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        body = services.controller_ack_apply(
            actor=principal_of(request),
            junction_id=v["junction_id"],
            command_id=v["command_id"],
            result=v["result"],
            reported_signals=v.get("reported_signals"),
            correlation_id=getattr(request._request, "request_id", None),
        )
        return self.respond(
            body, message="Late acknowledgement recorded." if body["late"] else "Acknowledgement applied."
        )
