"""A dedicated (non-pooled) PostgreSQL connection string built from Django's settings: for LISTEN and advisory locks, which
belong to ONE session for a long time and so must never share a pooled connection."""

from __future__ import annotations

from django.db import connection
from psycopg.conninfo import make_conninfo

# These sessions sit idle for hours. Without them a half-open TCP connection (a NAT or proxy that silently dropped it) would
# hang the ticker leader or the listener forever with no error, so neither would ever reconnect.
LIVENESS = {
    "connect_timeout": 10,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "tcp_user_timeout": 30000,  # ms
}


def raw_conninfo(db: dict | None = None) -> str:
    db = db if db is not None else connection.settings_dict
    ssl = {k: v for k, v in (db.get("OPTIONS") or {}).items() if k.startswith("ssl") or k == "channel_binding"}
    return make_conninfo(
        dbname=db["NAME"],
        user=db.get("USER") or None,
        password=db.get("PASSWORD") or None,
        host=db.get("HOST") or None,
        port=db.get("PORT") or None,
        **ssl,
        **LIVENESS,
    )
