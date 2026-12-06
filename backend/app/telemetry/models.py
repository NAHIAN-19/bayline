from __future__ import annotations

from django.db import models
from django.db.models import Q

from app.junctions.domain.types import VehicleType
from app.junctions.models import Junction


class VehicleTrack(models.Model):
    """Per (junction, vehicle) presence. Queue counts are DERIVED from present tracks: single source of truth, never negative."""

    id = models.BigAutoField(primary_key=True)
    junction = models.ForeignKey(Junction, on_delete=models.CASCADE, related_name="vehicle_tracks")
    vehicle_id = models.CharField(max_length=64)
    direction = models.CharField(max_length=8)
    vehicle_type = models.CharField(max_length=16)
    present = models.BooleanField()
    last_seq = models.BigIntegerField()
    arrived_at = models.DateTimeField(null=True, blank=True)  # server received_at of the current presence
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["junction", "vehicle_id"], name="vtrack_unique_vehicle"),
            models.CheckConstraint(
                condition=Q(vehicle_type__in=[v.value for v in VehicleType]), name="vtrack_type_valid"
            ),
            models.CheckConstraint(condition=Q(last_seq__gte=0), name="vtrack_seq_nonneg"),
            models.CheckConstraint(
                condition=~Q(present=True) | Q(arrived_at__isnull=False), name="vtrack_present_has_arrival"
            ),
        ]
        indexes = [
            models.Index(fields=["junction", "direction"], name="vtrack_present_idx", condition=Q(present=True)),
            models.Index(fields=["arrived_at"], name="vtrack_stale_idx", condition=Q(present=True)),
        ]
