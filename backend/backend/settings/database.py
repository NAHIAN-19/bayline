"""PostgreSQL only (ADR-003: SQLite ignores row locks). DATABASE_URL is required; the app refuses to start without it."""

import environ

env = environ.Env()


def database_config(url: str, *, pool_max: int) -> dict:
    """Django's settings dict for `url`. Options in the URL (`?sslmode=require`, which hosted databases need) are kept and our
    own are added on top; replacing the dict would silently drop them."""
    config = env.db_url_config(url)
    config["ATOMIC_REQUESTS"] = False  # services own transaction scope (docs/03)
    config["OPTIONS"] = {
        **(config.get("OPTIONS") or {}),
        # psycopg 3 pool; do not combine with CONN_MAX_AGE. Direct (non-pgbouncer) connection string required.
        "pool": {"min_size": 1, "max_size": pool_max},
        "options": "-c statement_timeout=5000 -c lock_timeout=2000",
    }
    return config


DATABASES = {"default": database_config(env("DATABASE_URL"), pool_max=env.int("DB_POOL_MAX", default=8))}
