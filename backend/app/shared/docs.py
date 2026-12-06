"""OpenAPI helpers: every endpoint documents the same envelope and the same error shapes."""

from __future__ import annotations

from drf_spectacular.utils import OpenApiExample, inline_serializer
from rest_framework import serializers

_ERRORS = {
    400: ("VALIDATION_ERROR", "Malformed, unknown or out-of-range input. `error.fields` lists each problem."),
    401: ("UNAUTHENTICATED", "Missing, invalid or expired credentials."),
    403: ("FORBIDDEN", "Your role or device scope is too low for this endpoint."),
    404: ("NOT_FOUND", "The junction or command does not exist."),
    409: ("CONFLICT", "Not allowed in the current state. `error.code` says why (see the list in the API overview)."),
    429: ("RATE_LIMITED", "Throttled. Wait for `Retry-After` seconds."),
    503: (
        "JUNCTION_BUSY",
        "The junction lock timed out or the database is unreachable. Nothing was changed. Retry after `Retry-After`.",
    ),
}


def ok(serializer=None, name: str = "Envelope", many: bool = False):
    fields = {"success": serializers.BooleanField(default=True), "message": serializers.CharField()}
    if serializer is not None:
        fields["data"] = (
            serializer(many=True)
            if many and isinstance(serializer, type)
            else (serializer if not isinstance(serializer, type) else serializer())
        )
    return inline_serializer(name=name, fields=fields)


class ErrorBody(serializers.Serializer):
    code = serializers.CharField(help_text="Stable machine-readable code. Switch on this, never on `message`.")
    fields = serializers.DictField(required=False, help_text="Field name -> list of problems (validation errors only).")
    extra = serializers.DictField(required=False, help_text="Extra context, e.g. current mode/phase/version on a 409.")


class ErrorEnvelope(serializers.Serializer):
    success = serializers.BooleanField(default=False)
    message = serializers.CharField(help_text="Human-readable, safe to show to an operator.")
    error = ErrorBody()


def errors(*statuses: int) -> dict:
    return {s: ErrorEnvelope for s in statuses}


def error_example(status: int, code: str, message: str, extra: dict | None = None) -> OpenApiExample:
    error = {"code": code, **({"extra": extra} if extra else {})}
    return OpenApiExample(
        f"{status} {code}",
        value={"success": False, "message": message, "error": error},
        response_only=True,
        status_codes=[str(status)],
    )


ERROR_DESCRIPTIONS = {status: desc for status, (_, desc) in _ERRORS.items()}
