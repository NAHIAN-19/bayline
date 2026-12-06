"""PostgreSQL only (ADR-003: SQLite ignores row locks). DATABASE_URL is required; the app refuses to start without it."""

import environ

env = environ.Env()

DATABASES = {"default": env.db("DATABASE_URL")}
_db = DATABASES["default"]
_db["ATOMIC_REQUESTS"] = False  # services own transaction scope (docs/03)
_db["OPTIONS"] = {
    # psycopg 3 pool; do not combine with CONN_MAX_AGE. Direct (non-pgbouncer) connection string required.
    "pool": {"min_size": 1, "max_size": env.int("DB_POOL_MAX", default=8)},
    "options": "-c statement_timeout=5000 -c lock_timeout=2000",
}
