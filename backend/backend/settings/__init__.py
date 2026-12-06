"""Selects the settings module from DJANGO_ENV (dev|prod). Default is dev; prod must be explicit."""

import os

_env = os.environ.get("DJANGO_ENV", "dev")
if _env == "prod":
    from .prod import *  # noqa: F401,F403
elif _env == "dev":
    from .dev import *  # noqa: F401,F403
else:
    raise RuntimeError(f"DJANGO_ENV must be 'dev' or 'prod', got {_env!r}")
