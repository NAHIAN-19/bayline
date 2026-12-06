"""Uniform input validation: ASCII-only fullmatch, bounded sizes, aware-datetime windows (docs/07)."""

from __future__ import annotations

import re
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def ascii_id(value: str) -> None:
    """event_id / vehicle_id / idempotency keys. Length first, then fullmatch (never `$`: it allows a trailing newline)."""
    if not isinstance(value, str) or not 1 <= len(value) <= 64 or not _ID.fullmatch(value):
        raise ValidationError("Use 1-64 characters from A-Z a-z 0-9 _ -.")


def within_window(value, *, past: timedelta = timedelta(hours=24), future: timedelta = timedelta(seconds=60)) -> None:
    now = timezone.now()
    if not now - past <= value <= now + future:
        raise ValidationError("Timestamp is outside the accepted window (24 h in the past, 60 s in the future).")
