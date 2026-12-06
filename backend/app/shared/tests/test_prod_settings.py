"""The production settings module, loaded for real in a fresh interpreter (nothing here may depend on the dev defaults)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]
PROBE = """
import json
from django.conf import settings
print(json.dumps({
    "hosts": settings.ALLOWED_HOSTS,
    "cors": settings.CORS_ALLOWED_ORIGINS,
    "hsts": settings.SECURE_HSTS_SECONDS,
    "hsts_sub": settings.SECURE_HSTS_INCLUDE_SUBDOMAINS,
    "redirect": settings.SECURE_SSL_REDIRECT,
    "exempt": settings.SECURE_REDIRECT_EXEMPT,
    "proxy_ssl": settings.SECURE_PROXY_SSL_HEADER,
    "cookie_secure": settings.AUTH_COOKIE_SECURE,
    "is_prod": settings.IS_PROD,
    "debug": settings.DEBUG,
    "ssl": settings.DATABASES["default"]["OPTIONS"].get("sslmode"),
}))
"""


def prod(**extra):
    env = {
        **{k: v for k, v in os.environ.items() if k not in ("RENDER_EXTERNAL_HOSTNAME", "TRUSTED_PROXY_COUNT")},
        "DJANGO_ENV": "prod",
        "DJANGO_SETTINGS_MODULE": "backend.settings",
        "DJANGO_SECRET_KEY": "x" * 50,
        "JWT_SIGNING_KEY": "y" * 50,
        "DATABASE_URL": "postgres://u:p@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres",
        "ALLOWED_HOSTS": "bayline-api.norela.dev",
        "CORS_ALLOWED_ORIGINS": "https://bayline.norela.dev",
        **extra,
    }
    out = subprocess.run(
        [sys.executable, "-c", PROBE.replace("import json", "import django, json\ndjango.setup()", 1)],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr[-800:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def settings_in_prod():
    return prod()


def test_everything_is_https_and_remembered_by_browsers(settings_in_prod):
    s = settings_in_prod
    assert s["redirect"] is True and s["hsts"] >= 31536000 and s["hsts_sub"] is True
    assert s["proxy_ssl"] == ["HTTP_X_FORWARDED_PROTO", "https"]  # the platform's proxy ends TLS and says so
    assert s["cookie_secure"] is True and s["is_prod"] is True and s["debug"] is False


def test_the_database_connection_is_encrypted(settings_in_prod):
    assert settings_in_prod["ssl"] == "require"


def test_only_our_own_hosts_and_origins_are_accepted(settings_in_prod):
    assert settings_in_prod["hosts"] == ["bayline-api.norela.dev"]
    assert settings_in_prod["cors"] == ["https://bayline.norela.dev"]


def test_the_platform_hostname_is_accepted_too_when_render_provides_it():
    s = prod(RENDER_EXTERNAL_HOSTNAME="bayline-api-abcd.onrender.com")
    assert s["hosts"] == ["bayline-api.norela.dev", "bayline-api-abcd.onrender.com"]


def test_the_liveness_probe_is_not_bounced_to_https(settings_in_prod):
    """A health check or keep-alive ping that arrives without X-Forwarded-Proto must get a 200, not a redirect it may treat as down."""
    assert settings_in_prod["exempt"] == ["^api/health$"]


def test_a_missing_allowed_hosts_refuses_to_start():
    env = {**os.environ, "DJANGO_ENV": "prod"}
    env.pop("ALLOWED_HOSTS", None)
    out = subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        cwd=BACKEND,
        env={**env, "DJANGO_SETTINGS_MODULE": "backend.settings", "DATABASE_URL": "postgres://u:p@h/db"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode != 0 and "ALLOWED_HOSTS" in out.stderr
