"""Output serializers. They DOCUMENT the response shape for OpenAPI; hot reads return plain dicts from selectors (docs/08)."""

from rest_framework import serializers

from app.junctions.models import JunctionStatus

MODES = ["AUTOMATIC", "MANUAL", "EMERGENCY", "DEGRADED", "FAIL_SAFE"]
SIGNALS_HELP = "Direction -> RED | YELLOW | GREEN."


STATUSES = JunctionStatus.choices
STATUS_HELP = (
    "ACTIVE, or OUT_OF_SERVICE: a person took the junction out (accident, roadworks). It is held at all red (mode "
    "FAIL_SAFE) and handled by hand until someone puts it back."
)


class JunctionListItem(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=STATUSES, help_text=STATUS_HELP)
    mode = serializers.ChoiceField(choices=MODES)
    controller_status = serializers.ChoiceField(choices=["ONLINE", "OFFLINE", "UNKNOWN"])
    updated_at = serializers.DateTimeField()


class PhaseGroupOut(serializers.Serializer):
    name = serializers.CharField(help_text="Group name, e.g. NS.")
    directions = serializers.ListField(
        child=serializers.CharField(), help_text="Directions that may be GREEN together."
    )


class TimingsOut(serializers.Serializer):
    yellow_seconds = serializers.IntegerField(help_text="Minimum 5 (safety invariant).")
    all_red_seconds = serializers.IntegerField(help_text="Minimum 2 (safety invariant).")
    min_green_seconds = serializers.IntegerField()
    max_green_seconds = serializers.IntegerField()
    ack_timeout_seconds = serializers.IntegerField(
        help_text="How long to wait for the controller to confirm a command."
    )
    recall_seconds = serializers.IntegerField(
        help_text="Sensor-failure fallback: rotate after this long with nothing detected elsewhere. 0 = off."
    )
    presence_max_seconds = serializers.IntegerField(
        help_text="A vehicle present longer than this while AUTOMATIC is a sensor ghost and is dropped. 0 = never."
    )


class ConfigOut(serializers.Serializer):
    phase_groups = PhaseGroupOut(many=True)
    timings = TimingsOut()
    controller_mode = serializers.ChoiceField(
        choices=["AUTO", "MANUAL"],
        help_text="AUTO: simulated controller acks by itself. MANUAL: acks come from POST /api/controller/ack.",
    )


class ManualOut(serializers.Serializer):
    group = serializers.CharField(allow_null=True)
    expires_at = serializers.DateTimeField(allow_null=True)


class EmergencyOut(serializers.Serializer):
    group = serializers.CharField(allow_null=True)


class PendingCommandOut(serializers.Serializer):
    command_id = serializers.IntegerField()
    issued_at = serializers.DateTimeField()
    ack_deadline = serializers.DateTimeField()


class AlertOut(serializers.Serializer):
    code = serializers.ChoiceField(
        choices=["FAIL_SAFE", "DEGRADED", "CONTROLLER_OFFLINE", "ACK_OVERDUE", "DESIRED_ACTUAL_MISMATCH", "QUEUE_HOLD"],
        help_text="DESIRED_ACTUAL_MISMATCH: the controller confirmed something other than what was commanded. ACK_OVERDUE: a command is past its deadline. QUEUE_HOLD: an operator paused ghost-vehicle expiry (`since` is when it ends).",
    )
    since = serializers.DateTimeField()


class StateOut(serializers.Serializer):
    version = serializers.IntegerField(
        help_text="Increases on every change. Clients ignore a snapshot whose version is not newer than the one they hold."
    )
    mode = serializers.ChoiceField(choices=MODES)
    phase = serializers.ChoiceField(choices=["GREEN", "YELLOW", "ALL_RED"], help_text="The DESIRED phase.")
    active_group = serializers.CharField(allow_null=True)
    target_group = serializers.CharField(
        allow_null=True, help_text="Group that gets GREEN after the current clearance."
    )
    desired_signals = serializers.DictField(
        child=serializers.ChoiceField(choices=["RED", "YELLOW", "GREEN"]),
        help_text="What the engine wants. " + SIGNALS_HELP,
    )
    actual_signals = serializers.DictField(
        child=serializers.ChoiceField(choices=["RED", "YELLOW", "GREEN"]),
        help_text="What the controller last CONFIRMED. " + SIGNALS_HELP,
    )
    controller_status = serializers.ChoiceField(choices=["ONLINE", "OFFLINE", "UNKNOWN"])
    phase_started_at = serializers.DateTimeField(
        help_text="When the controller confirmed the current phase (timers start here)."
    )
    next_wakeup_at = serializers.DateTimeField(
        allow_null=True,
        help_text="Next deadline: phase end, ack deadline, manual/emergency expiry. Null when nothing is scheduled.",
    )
    manual = ManualOut()
    emergency = EmergencyOut()
    pending_command = PendingCommandOut(allow_null=True)
    degraded_reason = serializers.CharField(allow_null=True)
    queue_hold_until = serializers.DateTimeField(
        allow_null=True,
        help_text="While set and in the future, ghost-vehicle expiry is paused (operator incident hold).",
    )
    alerts = AlertOut(many=True)


class QueueOut(serializers.Serializer):
    count = serializers.IntegerField()
    weighted = serializers.IntegerField(
        help_text="Sum of vehicle priority weights (EMERGENCY 1000, TRUCK 5, FORKLIFT 3, EMPLOYEE_VEHICLE 1)."
    )
    oldest_wait_seconds = serializers.FloatField()


class SnapshotOut(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=STATUSES, help_text=STATUS_HELP)
    status_reason = serializers.CharField(allow_null=True, help_text="Why it is out of service; null while ACTIVE.")
    status_changed_at = serializers.DateTimeField(allow_null=True)
    config = ConfigOut()
    state = StateOut()
    queues = serializers.DictField(child=QueueOut(), help_text="Per direction.")
    server_time = serializers.DateTimeField(
        help_text="Use with next_wakeup_at for a countdown that is immune to client clock skew."
    )


class AuditItemOut(serializers.Serializer):
    id = serializers.IntegerField()
    occurred_at = serializers.DateTimeField()
    event_type = serializers.CharField()
    direction = serializers.CharField(allow_null=True)
    mode = serializers.CharField(allow_null=True, help_text="The mode AFTER the event.")
    actor_type = serializers.ChoiceField(choices=["SYSTEM", "OPERATOR", "DEVICE"])
    actor_id = serializers.CharField(allow_null=True)
    correlation_id = serializers.UUIDField(allow_null=True, help_text="The X-Request-ID of the request that caused it.")
    state_version = serializers.IntegerField()
    payload = serializers.DictField()


class HistoryOut(serializers.Serializer):
    items = AuditItemOut(many=True)
    next_cursor = serializers.IntegerField(
        allow_null=True, help_text="Pass as `cursor` to get the next (older) page. Null at the end."
    )


class CommandResultOut(serializers.Serializer):
    command_id = serializers.IntegerField()
    outcome = serializers.ChoiceField(choices=["ACCEPTED", "NOOP"])
    replayed = serializers.BooleanField(help_text="True when an Idempotency-Key replay returned the stored result.")
    state = serializers.DictField(help_text="{version, mode, phase} after the command.")


class AckResultOut(serializers.Serializer):
    command_id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=["PENDING", "ACKED", "NACKED", "TIMED_OUT", "SUPERSEDED"])
    outcome = serializers.CharField(
        help_text="CONFIRMED, DIVERGED, NACKED, OFFLINE_REPORTED, LATE_CONFIRMED, LATE_IGNORED or NOOP (duplicate)."
    )
    mode = serializers.CharField()
    version = serializers.IntegerField()
    late = serializers.BooleanField(help_text="True when the ACK arrived after the command's deadline.")
