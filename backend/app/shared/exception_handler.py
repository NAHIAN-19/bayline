"""Maps every exception to the envelope. Never leaks internals; unexpected errors are logged with the request id."""

from __future__ import annotations

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import InterfaceError, OperationalError
from django.http import Http404
from rest_framework import exceptions as drf
from rest_framework.views import exception_handler as drf_default_handler

from .exceptions import ApplicationError, ValidationFailed
from .responses import error_response

logger = logging.getLogger("bayline.errors")

_DRF_CODES = {
    drf.NotAuthenticated: ("UNAUTHENTICATED", "Authentication is required or has expired."),
    drf.AuthenticationFailed: ("UNAUTHENTICATED", "Authentication is required or has expired."),
    drf.PermissionDenied: ("FORBIDDEN", "You do not have permission to do this."),
    drf.NotFound: ("NOT_FOUND", "The requested resource was not found."),
    drf.MethodNotAllowed: ("METHOD_NOT_ALLOWED", "This method is not allowed on this endpoint."),
    drf.UnsupportedMediaType: ("UNSUPPORTED_MEDIA_TYPE", "Send the body as application/json."),
    drf.NotAcceptable: ("NOT_ACCEPTABLE", "Only application/json is available."),
    drf.Throttled: ("RATE_LIMITED", "Too many requests. Slow down and retry."),
}


def _flatten(detail) -> dict | list | str:
    if isinstance(detail, dict):
        return {str(k): _flatten(v) for k, v in detail.items()}
    if isinstance(detail, (list, tuple)):
        return [_flatten(v) for v in detail]
    return str(detail)


def _request_id(context) -> str | None:
    request = context.get("request") if context else None
    return getattr(getattr(request, "_request", request), "request_id", None)


def api_exception_handler(exc, context):
    if isinstance(exc, ApplicationError):
        fields = getattr(exc, "fields", None)
        return error_response(
            code=exc.code,
            message=exc.message,
            status_code=exc.http_status,
            fields=fields,
            extra=exc.extra,
            headers=exc.headers,
        )
    if isinstance(exc, DjangoValidationError):
        exc = drf.ValidationError(detail=exc.message_dict if hasattr(exc, "message_dict") else exc.messages)
    if isinstance(exc, Http404):
        exc = drf.NotFound()
    if isinstance(exc, RecursionError):  # absurdly nested JSON: a client error, never a crash
        return error_response(code="VALIDATION_ERROR", message="The JSON body is too deeply nested.", status_code=400)
    if isinstance(exc, drf.ParseError):
        return error_response(code="VALIDATION_ERROR", message="The body is not valid JSON.", status_code=400)
    if isinstance(exc, drf.ValidationError):
        fields = _flatten(exc.detail)
        return error_response(
            code="VALIDATION_ERROR",
            message="The request is not valid.",
            status_code=400,
            fields=fields if isinstance(fields, dict) else {"non_field_errors": fields},
        )
    # Only connectivity/timeouts are "retry shortly". IntegrityError/DataError/ProgrammingError are deterministic bugs: they
    # fall through to a 500 so a device never retries a doomed request forever.
    if isinstance(exc, (OperationalError, InterfaceError)):
        logger.error("database_unavailable", extra={"request_id": _request_id(context)}, exc_info=exc)
        return error_response(
            code="SERVICE_UNAVAILABLE",
            message="The service cannot reach its database right now. Nothing was changed. Retry shortly.",
            status_code=503,
            headers={"Retry-After": "2"},
        )
    response = drf_default_handler(exc, context)
    if response is not None and isinstance(exc, drf.APIException):
        code, message = next(
            ((c, m) for cls, (c, m) in _DRF_CODES.items() if isinstance(exc, cls)), ("ERROR", str(exc.detail))
        )
        headers = {
            k: v for k, v in response.headers.items() if k.lower() in {"retry-after", "www-authenticate", "allow"}
        }
        extra = {"retry_after_seconds": getattr(exc, "wait", None)} if isinstance(exc, drf.Throttled) else None
        return error_response(
            code=code, message=message, status_code=response.status_code, headers=headers, extra=extra
        )
    request_id = _request_id(context)
    logger.error("unhandled_exception", extra={"request_id": request_id}, exc_info=exc)
    return error_response(
        code="INTERNAL_ERROR",
        message="Unexpected server error. Quote the request id when reporting it.",
        status_code=500,
        extra={"request_id": request_id},
    )


__all__ = ["api_exception_handler", "ValidationFailed"]
