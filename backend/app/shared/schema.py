"""OpenAPI schema generation tweaks: unique component names for the nested `InputSerializer` / `OutputSerializer` classes."""

from drf_spectacular.extensions import OpenApiSerializerFieldExtension
from drf_spectacular.openapi import AutoSchema


class BaylineAutoSchema(AutoSchema):
    def get_serializer_name(self, serializer, direction):
        cls = type(serializer)
        outer, _, inner = cls.__qualname__.rpartition(".")
        if outer and "<locals>" not in outer:
            return outer.rpartition(".")[2].removesuffix("Api") + inner
        return super().get_serializer_name(serializer, direction)


class AwareDateTimeFieldExtension(OpenApiSerializerFieldExtension):
    target_class = "app.shared.serializers.AwareDateTimeField"

    def map_serializer_field(self, auto_schema, direction):
        return {
            "type": "string",
            "format": "date-time",
            "description": "ISO-8601 with a timezone offset (naive timestamps are rejected).",
        }
