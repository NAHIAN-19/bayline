"""Base settings. One concern per sibling file (docs/03)."""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent
env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")  # no-op when the file is absent (prod uses real env vars)

SECRET_KEY = env("DJANGO_SECRET_KEY")  # required: the app refuses to start without it
JWT_SIGNING_KEY = env("JWT_SIGNING_KEY")  # separate from SECRET_KEY (docs/07)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
ROOT_URLCONF = "backend.urls"
ASGI_APPLICATION = "backend.asgi.application"
WSGI_APPLICATION = "backend.wsgi.application"

# No session/CSRF/auth/messages middleware: token auth only (ADR-015). Request-id and compression middleware arrive later.
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
]

PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]  # tuned subclass replaces this in M3

LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

from .app_vars import *  # noqa: E402,F401,F403
from .apps import *  # noqa: E402,F401,F403
from .database import *  # noqa: E402,F401,F403
from .logging import *  # noqa: E402,F401,F403
from .third_party import *  # noqa: E402,F401,F403
AUTH_USER_MODEL = "accounts.User"

# User.email uniqueness is enforced by a functional UNIQUE(lower(email)) constraint, which Django's check cannot see.
SILENCED_SYSTEM_CHECKS = ["auth.E003"]
