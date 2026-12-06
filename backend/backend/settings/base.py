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
    "app.shared.middleware.RequestIdMiddleware",
    "django.middleware.gzip.GZipMiddleware",  # ADR-009 outcome: built-in gzip; the only zstd/br package is unmaintained
    "app.shared.middleware.SecurityHeadersMiddleware",
    "app.shared.middleware.BodyLimitMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
]
APPEND_SLASH = False  # a redirect on POST would silently drop the body

# Only the Swagger UI page uses a template.
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True, "OPTIONS": {}}]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

PASSWORD_HASHERS = ["app.shared.hashers.TunedArgon2PasswordHasher"]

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
IS_PROD = (
    False  # prod.py overrides; used where behaviour must differ (e.g. seed_demo never generates secrets into logs)
)
