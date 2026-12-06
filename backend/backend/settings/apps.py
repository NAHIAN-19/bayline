"""INSTALLED_APPS. No admin, sessions, messages or staticfiles (ADR-015)."""

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "channels",
    "rest_framework",
    "corsheaders",
    "django_filters",
    "drf_spectacular",
    "rest_framework_simplejwt.token_blacklist",
    "app.shared",
    "app.accounts",
    "app.junctions",
    "app.telemetry",
    "app.audit",
]
