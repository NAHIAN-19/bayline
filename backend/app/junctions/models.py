"""Junction configuration, the lock-target state row, the controller outbox and operator commands (docs/05)."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from app.shared.models import BaseModel

from .domain.types import CommandStatus, CommandType, ControllerStatus, Mode, Phase


class ControllerMode(models.TextChoices):
    AUTO = "AUTO"  # the simulated controller acknowledges by itself after ack_latency_ms
    MANUAL = "MANUAL"  # waits for POST /api/controller/ack (simulation panel)


class JunctionStatus(models.TextChoices):
    ACTIVE = "ACTIVE"
    OUT_OF_SERVICE = "OUT_OF_SERVICE"  # a person took it out (accident, roadworks): all red, handled by hand
    RETIRED = "RETIRED"  # deleted by an admin: nothing operates it any more, its history stays readable, its code stays reserved


class Junction(BaseModel):
    """Identity and configuration. Changes rarely; never the lock target."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=8, unique=True)
    name = models.CharField(max_length=80)
    phase_groups = models.JSONField()  # ordered [{"name": "NS", "directions": ["N", "S"]}, ...] (ADR-011)
    yellow_seconds = models.PositiveSmallIntegerField(default=5)
    all_red_seconds = models.PositiveSmallIntegerField(default=2)
    min_green_seconds = models.PositiveSmallIntegerField(default=5)
    max_green_seconds = models.PositiveSmallIntegerField(default=30)
    ack_timeout_seconds = models.PositiveSmallIntegerField(default=3)
    starvation_threshold_seconds = models.PositiveSmallIntegerField(default=30)
    max_wait_seconds = models.PositiveSmallIntegerField(default=60)
    manual_ttl_default_seconds = models.PositiveSmallIntegerField(default=60)
    emergency_timeout_seconds = models.PositiveSmallIntegerField(default=120)
    max_degraded_retries = models.PositiveSmallIntegerField(default=2)
    degraded_cooldown_seconds = models.PositiveSmallIntegerField(default=10)
    recall_seconds = models.PositiveSmallIntegerField(default=120)  # sensor-failure fallback rotation, 0 = off
    # A vehicle "present" longer than this, while the junction runs AUTOMATIC, is a sensor ghost (ADR-017). 0 = never expire.
    presence_max_seconds = models.PositiveIntegerField(default=1800)
    ack_latency_ms = models.PositiveSmallIntegerField(default=300)  # simulated AUTO controller only
    controller_mode = models.CharField(max_length=8, choices=ControllerMode.choices, default=ControllerMode.AUTO)
    status = models.CharField(max_length=16, choices=JunctionStatus.choices, default=JunctionStatus.ACTIVE)
    status_reason = models.CharField(
        max_length=200, null=True, blank=True
    )  # why it is out of service; null when ACTIVE
    status_changed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(code__regex=r"^[A-Z0-9]{1,8}$"), name="junction_code_format"),
            models.CheckConstraint(condition=Q(status__in=JunctionStatus.values), name="junction_status_valid"),
            models.CheckConstraint(
                condition=(Q(status="ACTIVE") & Q(status_reason__isnull=True))
                | (Q(status__in=["OUT_OF_SERVICE", "RETIRED"]) & Q(status_reason__isnull=False)),
                name="junction_status_reason_matches",
            ),
            models.CheckConstraint(
                condition=Q(yellow_seconds__gte=5, yellow_seconds__lte=60), name="junction_yellow_min5"
            ),
            models.CheckConstraint(
                condition=Q(all_red_seconds__gte=2, all_red_seconds__lte=60), name="junction_all_red_min2"
            ),
            models.CheckConstraint(condition=Q(min_green_seconds__gte=1), name="junction_min_green_pos"),
            models.CheckConstraint(
                condition=Q(max_green_seconds__gt=F("min_green_seconds")), name="junction_max_green_gt_min"
            ),
            models.CheckConstraint(
                condition=Q(ack_timeout_seconds__gte=1, ack_timeout_seconds__lte=60), name="junction_ack_timeout_range"
            ),
            models.CheckConstraint(condition=Q(max_wait_seconds__gte=1), name="junction_max_wait_pos"),
            models.CheckConstraint(condition=Q(recall_seconds__lte=3600), name="junction_recall_range"),
            models.CheckConstraint(
                condition=Q(presence_max_seconds=0) | Q(presence_max_seconds__gte=60, presence_max_seconds__lte=86400),
                name="junction_presence_range",
            ),
            models.CheckConstraint(condition=Q(max_degraded_retries__lte=10), name="junction_retries_range"),
            models.CheckConstraint(
                condition=Q(controller_mode__in=ControllerMode.values), name="junction_controller_mode_valid"
            ),
        ]

    def __str__(self) -> str:
        return self.code


class JunctionState(models.Model):
    """One row per junction. THE LOCK TARGET: every mutation does select_for_update on this row (ADR-003)."""

    junction = models.OneToOneField(Junction, primary_key=True, on_delete=models.CASCADE, related_name="state")
    mode = models.CharField(max_length=12, choices=[(m.value, m.value) for m in Mode], default=Mode.AUTOMATIC.value)
    phase = models.CharField(max_length=8, choices=[(p.value, p.value) for p in Phase], default=Phase.ALL_RED.value)
    active_group = models.CharField(max_length=8, null=True, blank=True)
    target_group = models.CharField(max_length=8, null=True, blank=True)
    desired_signals = models.JSONField()
    actual_signals = models.JSONField()
    controller_status = models.CharField(
        max_length=8, choices=[(c.value, c.value) for c in ControllerStatus], default=ControllerStatus.UNKNOWN.value
    )
    phase_started_at = models.DateTimeField()
    next_wakeup_at = models.DateTimeField(null=True, blank=True)
    manual_group = models.CharField(max_length=8, null=True, blank=True)
    manual_expires_at = models.DateTimeField(null=True, blank=True)
    emergency_group = models.CharField(max_length=8, null=True, blank=True)
    emergency_started_at = models.DateTimeField(null=True, blank=True)
    # The in-flight controller command lives here too, so the hot path needs no extra query (docs/08 budgets).
    pending_command_id = models.BigIntegerField(null=True, blank=True)
    pending_issued_at = models.DateTimeField(null=True, blank=True)
    pending_ack_deadline = models.DateTimeField(null=True, blank=True)
    timed_out_command = models.JSONField(
        null=True, blank=True
    )  # last command that missed its deadline (late-ACK matching)
    degraded_retries = models.PositiveSmallIntegerField(default=0)
    degraded_reason = models.CharField(max_length=32, null=True, blank=True)
    mode_since = models.DateTimeField(
        null=True, blank=True
    )  # when the current mode was entered (null only for rows from before this column)
    # Operator pause of the ghost sweep (ADR-017). Not part of the signal engine: it never touches signals, so the domain
    # state does not carry it and engine saves leave it alone.
    queue_hold_until = models.DateTimeField(null=True, blank=True)
    version = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["next_wakeup_at"], name="jstate_due_idx", condition=Q(next_wakeup_at__isnull=False)),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(mode__in=[m.value for m in Mode]), name="jstate_mode_valid"),
            models.CheckConstraint(condition=Q(phase__in=[p.value for p in Phase]), name="jstate_phase_valid"),
            models.CheckConstraint(
                condition=Q(phase="ALL_RED") | Q(active_group__isnull=False), name="jstate_active_group_unless_all_red"
            ),
            models.CheckConstraint(
                condition=~Q(mode="MANUAL") | Q(manual_group__isnull=False), name="jstate_manual_has_group"
            ),
            models.CheckConstraint(
                condition=~Q(mode="EMERGENCY") | Q(emergency_group__isnull=False), name="jstate_emergency_has_group"
            ),
            models.CheckConstraint(
                condition=Q(pending_command_id__isnull=True) | Q(pending_ack_deadline__isnull=False),
                name="jstate_pending_has_deadline",
            ),
            models.CheckConstraint(
                condition=Q(controller_status__in=[c.value for c in ControllerStatus]),
                name="jstate_controller_status_valid",
            ),
        ]


class ControllerCommand(models.Model):
    """Transactional outbox (ADR-005): written in the same transaction as the state change, dispatched after commit."""

    id = models.BigAutoField(primary_key=True)
    junction = models.ForeignKey(Junction, on_delete=models.CASCADE, related_name="controller_commands")
    kind = models.CharField(max_length=16, default="SET_SIGNALS")
    desired_signals = models.JSONField()
    desired_phase = models.CharField(max_length=8)
    desired_group = models.CharField(max_length=8, null=True, blank=True)
    status = models.CharField(max_length=10, default=CommandStatus.PENDING.value)
    issued_at = models.DateTimeField()
    ack_deadline = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    state_version = models.BigIntegerField()

    class Meta:
        indexes = [models.Index(fields=["junction", "-id"], name="ccmd_junction_id_idx")]
        constraints = [
            models.CheckConstraint(condition=Q(status__in=[s.value for s in CommandStatus]), name="ccmd_status_valid"),
            models.UniqueConstraint(
                fields=["junction"], condition=Q(status="PENDING"), name="ccmd_one_pending_per_junction"
            ),
        ]


class CommandOutcomeChoice(models.TextChoices):
    ACCEPTED = "ACCEPTED"
    NOOP = "NOOP"
    REJECTED = "REJECTED"


class OperatorCommand(models.Model):
    """What an operator asked for (an intent, never a signal) and what the engine decided."""

    id = models.BigAutoField(primary_key=True)
    junction = models.ForeignKey(Junction, on_delete=models.CASCADE, related_name="operator_commands")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    type = models.CharField(max_length=24)
    payload = models.JSONField(default=dict)
    idempotency_key = models.CharField(max_length=64, null=True, blank=True)
    outcome = models.CharField(max_length=8, choices=CommandOutcomeChoice.choices)
    reject_code = models.CharField(max_length=32, null=True, blank=True)
    response = models.JSONField(null=True, blank=True)  # stored so an Idempotency-Key replay returns the same answer
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(type__in=[t.value for t in CommandType]), name="opcmd_type_valid"),
            models.CheckConstraint(condition=Q(outcome__in=CommandOutcomeChoice.values), name="opcmd_outcome_valid"),
            models.UniqueConstraint(
                fields=["user", "idempotency_key"],
                condition=Q(idempotency_key__isnull=False),
                name="opcmd_unique_idempotency_key",
            ),
        ]
