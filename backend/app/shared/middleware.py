"""Request id, security headers and a hard body-size cap. No business logic, no DB writes."""

from __future__ import annotations

import contextvars
import re
import uuid

from django.conf import settings
from django.http import JsonResponse

_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)


class RequestIdMiddleware:
    """Correlation id for logs, the audit trail and the client (`X-Request-ID`). A caller-supplied id is kept only if it is safe."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        supplied = request.headers.get("X-Request-ID", "")
        request.request_id = supplied if _REQUEST_ID.fullmatch(supplied) else str(uuid.uuid4())
        token = request_id_var.set(request.request_id)
        try:
            response = self.get_response(request)
        finally:
            request_id_var.reset(token)
        response["X-Request-ID"] = request.request_id
        return response


class BodyLimitMiddleware:
    """Rejects oversized bodies before parsing (16 KB). Chunked bodies without a length are refused too."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("POST", "PUT", "PATCH"):
            length = request.META.get("CONTENT_LENGTH")
            if length in (None, "") and request.META.get("HTTP_TRANSFER_ENCODING"):
                return self._reject(411, "LENGTH_REQUIRED", "Send a Content-Length header.")
            try:
                too_big = int(length or 0) > settings.DATA_UPLOAD_MAX_MEMORY_SIZE
            except ValueError:
                return self._reject(400, "VALIDATION_ERROR", "Invalid Content-Length.")
            if too_big:
                return self._reject(413, "PAYLOAD_TOO_LARGE", "The request body is too large (16 KB maximum).")
        return self.get_response(request)

    @staticmethod
    def _reject(status, code, message):
        return JsonResponse({"success": False, "message": message, "error": {"code": code}}, status=status)


class SecurityHeadersMiddleware:
    """API responses are data, never pages: lock them down. The Swagger UI path gets a relaxed policy."""

    DOCS_PREFIX = "/api/docs"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("X-Content-Type-Options", "nosniff")
        response.setdefault("X-Frame-Options", "DENY")
        response.setdefault("Referrer-Policy", "no-referrer")
        response.setdefault("Cross-Origin-Resource-Policy", "same-site")
        if not request.path.startswith(self.DOCS_PREFIX):
            response.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            response.setdefault("Cache-Control", "no-store")
        return response
