"""PostgreSQL only (ADR-003: SQLite ignores row locks). DATABASE_URL is required; the app refuses to start without it."""

import environ
import psycopg

env = environ.Env()


LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "[::1]"}


class TimeoutConnection(psycopg.Connection):
    """Every pooled connection starts with the statement and lock timeouts set, as SQL. Not as a startup option (`-c ...`):
    connection poolers, Supabase's included, refuse startup parameters they do not know and would refuse every connection.
    (Django's pool already owns the `configure` hook, hence a connection class.)"""

    @classmethod
    def connect(cls, *args, **kwargs):
        conn = super().connect(*args, **kwargs)
        try:
            conn.execute("SET statement_timeout = 5000; SET lock_timeout = 2000")
            if not conn.autocommit:
                conn.commit()
        except Exception:
            conn.close()
            raise
        return conn


def database_config(url: str, *, pool_max: int, require_ssl: bool = False) -> dict:
    """Django's settings dict for `url`. Options in the URL (`?sslmode=require`, which hosted databases need) are kept and our
    own are added on top; replacing the dict would silently drop them. `require_ssl` (production) makes a database on another
    machine encrypted by default; a stricter mode in the URL (`verify-full`) is never weakened."""
    config = env.db_url_config(url)
    config["ATOMIC_REQUESTS"] = False  # services own transaction scope (docs/03)
    options = dict(config.get("OPTIONS") or {})
    if require_ssl and config.get("HOST", "") not in LOCAL_HOSTS:
        options.setdefault("sslmode", "require")
    config["OPTIONS"] = {
        **options,
        # psycopg 3 pool; do not combine with CONN_MAX_AGE. A session-mode pooler or a direct connection is needed (the
        # listener and the leader lock hold session state): never a transaction-mode pooler.
        "pool": {"min_size": 1, "max_size": pool_max, "connection_class": TimeoutConnection},
    }
    return config


DATABASES = {
    "default": database_config(
        env("DATABASE_URL"),
        pool_max=env.int("DB_POOL_MAX", default=8),
        require_ssl=env("DJANGO_ENV", default="dev") == "prod",
    )
}
