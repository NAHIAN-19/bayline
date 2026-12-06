from __future__ import annotations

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
