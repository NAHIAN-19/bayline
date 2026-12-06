"""The single response envelope (mirrors clubverse's APIResponse).

Success: {"success": true, "message": "...", "data": {...}}
Error:   {"success": false, "message": "...", "error": {"code": "...", "fields": {...}, "extra": {...}}}
"""

from __future__ import annotations

from typing import Any

from rest_framework import status
from rest_framework.response import Response


class APIResponse(Response):
    def __init__(
        self,
        *,
        success: bool = True,
        message: str = "OK",
        data: Any = None,
        error: dict | None = None,
        status_code: int = status.HTTP_200_OK,
        headers: dict | None = None,
    ):
        if status_code >= 400:
            success = False
        payload: dict[str, Any] = {"success": success, "message": message}
        if success:
            if data is not None:
                payload["data"] = data
        elif error is not None:
            payload["error"] = error
        super().__init__(data=payload, status=status_code, headers=headers)


def error_response(
    *,
    code: str,
    message: str,
    status_code: int,
    fields: dict | None = None,
    extra: dict | None = None,
    headers: dict | None = None,
) -> APIResponse:
    error: dict[str, Any] = {"code": code}
    if fields:
        error["fields"] = fields
    if extra:
        error["extra"] = extra
    return APIResponse(success=False, message=message, error=error, status_code=status_code, headers=headers)
