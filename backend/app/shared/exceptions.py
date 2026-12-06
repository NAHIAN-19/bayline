"""Application errors. Services and domain mappers raise these; the handler turns them into the envelope."""

from __future__ import annotations


class ApplicationError(Exception):
    code = "INTERNAL_ERROR"
    http_status = 500
    default_message = "Something went wrong."

    def __init__(self, message: str | None = None, *, code: str | None = None, extra: dict | None = None, headers=None):
        super().__init__(message or self.default_message)
        self.message = message or self.default_message
        if code:
            self.code = code
        self.extra = extra or {}
        self.headers = headers or {}


class ValidationFailed(ApplicationError):
    code, http_status, default_message = "VALIDATION_ERROR", 400, "The request is not valid."

    def __init__(self, message: str | None = None, *, fields: dict | None = None, **kw):
        super().__init__(message, **kw)
        self.fields = fields or {}


class Unauthenticated(ApplicationError):
    code, http_status, default_message = "UNAUTHENTICATED", 401, "Authentication is required or has expired."


class Forbidden(ApplicationError):
    code, http_status, default_message = "FORBIDDEN", 403, "You do not have permission to do this."


class NotFound(ApplicationError):
    code, http_status, default_message = "NOT_FOUND", 404, "The requested resource was not found."


class Conflict(ApplicationError):
    """409 with a stable `code` the client can switch on (TRANSITION_IN_PROGRESS, COMMAND_NOT_ALLOWED, ...)."""

    code, http_status, default_message = "CONFLICT", 409, "The request conflicts with the current state."


class ServiceBusy(ApplicationError):
    code, http_status, default_message = "JUNCTION_BUSY", 503, "The junction is busy. Retry shortly."

    def __init__(self, message: str | None = None, *, retry_after: int = 1, **kw):
        super().__init__(message, headers={"Retry-After": str(retry_after)}, **kw)
