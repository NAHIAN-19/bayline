from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Now

from app.junctions.models import Junction
from app.shared.models import ImmutableModel


class ActorType(models.TextChoices):
    SYSTEM = "SYSTEM"
    OPERATOR = "OPERATOR"
    DEVICE = "DEVICE"


class AuditLog(ImmutableModel):
    """Append-only history. The app never updates or deletes rows, and a Postgres trigger refuses it too (ADR-012)."""

    id = models.BigAutoField(primary_key=True)
    junction = models.ForeignKey(Junction, on_delete=models.PROTECT, related_name="audit_entries")
    occurred_at = models.DateTimeField(db_default=Now())
    event_type = models.CharField(max_length=40)
    direction = models.CharField(max_length=8, null=True, blank=True)
    mode = models.CharField(max_length=12, null=True, blank=True)  # the mode AFTER the event
    actor_type = models.CharField(max_length=8, choices=ActorType.choices)
    actor_id = models.CharField(max_length=64, null=True, blank=True)
    correlation_id = models.UUIDField(null=True, blank=True)
    dedupe_key = models.CharField(max_length=64, null=True, blank=True)
    state_version = models.BigIntegerField()
    payload = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["dedupe_key"], condition=Q(dedupe_key__isnull=False), name="audit_unique_dedupe_key"
            ),
            models.CheckConstraint(condition=Q(actor_type__in=ActorType.values), name="audit_actor_type_valid"),
        ]
        indexes = [
            models.Index(fields=["junction", "-id"], name="audit_junction_idx"),
            models.Index(fields=["junction", "event_type", "-id"], name="audit_type_idx"),
            models.Index(
                fields=["junction", "direction", "-id"],
                name="audit_direction_idx",
                condition=Q(direction__isnull=False),
            ),
            models.Index(fields=["junction", "mode", "-id"], name="audit_mode_idx", condition=Q(mode__isnull=False)),
        ]


class AdminAction(models.TextChoices):
    USER_CREATED = "USER_CREATED"
    USER_UPDATED = "USER_UPDATED"
    USER_SIGNED_OUT = "USER_SIGNED_OUT"
    DEVICE_CREATED = "DEVICE_CREATED"
    DEVICE_UPDATED = "DEVICE_UPDATED"
    DEVICE_KEY_ROTATED = "DEVICE_KEY_ROTATED"
    JUNCTION_CREATED = "JUNCTION_CREATED"
    JUNCTION_UPDATED = "JUNCTION_UPDATED"
    JUNCTION_STATUS_CHANGED = "JUNCTION_STATUS_CHANGED"
    JUNCTION_RETIRED = "JUNCTION_RETIRED"


class AdminTarget(models.TextChoices):
    USER = "USER"
    DEVICE = "DEVICE"
    JUNCTION = "JUNCTION"


class AdminAuditEntry(ImmutableModel):
    """Who changed accounts, device keys or junctions, and what they changed. Append-only, like the junction log, and
    written in the same transaction as the change it describes. `detail` never holds a password or a key."""

    id = models.BigAutoField(primary_key=True)
    occurred_at = models.DateTimeField(db_default=Now())
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )  # null: done by the system (for example the first administrator created from the environment)
    action = models.CharField(max_length=32, choices=AdminAction.choices)
    target_type = models.CharField(max_length=8, choices=AdminTarget.choices)
    target_id = models.CharField(max_length=64)
    target_label = models.CharField(max_length=120)  # the email, device name or junction code at that moment
    detail = models.JSONField(default=dict)
    correlation_id = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(action__in=AdminAction.values), name="adminaudit_action_valid"),
            models.CheckConstraint(condition=Q(target_type__in=AdminTarget.values), name="adminaudit_target_valid"),
        ]
        indexes = [
            models.Index(fields=["action", "-id"], name="adminaudit_action_idx"),
            models.Index(fields=["target_type", "-id"], name="adminaudit_target_idx"),
            models.Index(fields=["actor", "-id"], name="adminaudit_actor_idx"),
        ]
