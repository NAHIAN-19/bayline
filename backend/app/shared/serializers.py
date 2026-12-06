from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from rest_framework import serializers

MAX_UNKNOWN_REPORTED = 10


class StrictInputSerializer(serializers.Serializer):
    """Rejects unknown keys (blocks mass-assignment smuggling) and non-object bodies. Base for every input serializer."""

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            raise serializers.ValidationError({"non_field_errors": ["Expected a JSON object."]})
        unknown = sorted(set(data) - set(self.fields))
        if unknown:
            raise serializers.ValidationError({str(k)[:40]: ["Unknown field."] for k in unknown[:MAX_UNKNOWN_REPORTED]})
        return super().to_internal_value(data)


class StrictIntegerField(serializers.IntegerField):
    """A JSON number only. DRF's IntegerField also accepts "1", 1.0 and True-ish text; a device contract should not."""

    def to_internal_value(self, data):
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return super().to_internal_value(data)


class AwareDateTimeField(serializers.Field):
    """ISO-8601 with an explicit offset. A naive timestamp is rejected: guessing a timezone corrupts ordering."""

    default_error_messages = {
        "invalid": "Use ISO-8601 with a timezone, e.g. 2026-12-07T04:15:30Z.",
        "naive": "A timezone offset is required.",
    }

    def to_internal_value(self, value):
        if not isinstance(value, str) or len(value) > 40:
            self.fail("invalid")
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            self.fail("invalid")
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            self.fail("naive")
        return parsed

    def to_representation(self, value):
        return value.isoformat()
