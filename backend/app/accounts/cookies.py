"""The refresh token cookie: HttpOnly so page scripts can never read it, SameSite=Strict, scoped to the auth endpoints."""

from __future__ import annotations

from django.conf import settings

REFRESH_COOKIE = "bayline_refresh"
COOKIE_PATH = "/api/auth"


def set_refresh_cookie(response, refresh: str) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        refresh,
        max_age=int(settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds()),
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite="Strict",
        path=COOKIE_PATH,
    )


def clear_refresh_cookie(response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH, samesite="Strict")
