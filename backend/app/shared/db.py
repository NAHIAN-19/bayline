"""A dedicated (non-pooled) PostgreSQL connection string built from Django's settings: for LISTEN and advisory locks, which
belong to ONE session for a long time and so must never share a pooled connection."""

from __future__ import annotations

from django.db import connection
from psycopg.conninfo import make_conninfo


def raw_conninfo() -> str:
    db = connection.settings_dict
    return make_conninfo(
        dbname=db["NAME"],
        user=db.get("USER") or None,
        password=db.get("PASSWORD") or None,
        host=db.get("HOST") or None,
        port=db.get("PORT") or None,
    )
