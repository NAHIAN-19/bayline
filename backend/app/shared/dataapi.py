"""Keep Supabase's REST "Data API" away from our tables.

Supabase exposes every table in the `public` schema to the roles `anon` (the project's public key) and `authenticated`, and a
freshly created table is granted to them. Bayline reaches Postgres only through Django, as the table owner, so those roles never
need anything: row level security goes on and their privileges are taken away. The owner is not affected by either. On a plain
Postgres the roles do not exist and this does nothing.
"""

from __future__ import annotations


def lock_down_data_api(connection, *, roles: tuple[str, ...]) -> list[str]:
    """Idempotent. Returns the tables it locked (empty when none of `roles` exists)."""
    quote = connection.ops.quote_name
    with connection.cursor() as cur:
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", [list(roles)])
        present = [r[0] for r in cur.fetchall()]
        if not present:
            return []
        who = ", ".join(quote(r) for r in present)
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user ORDER BY 1"
        )
        tables = [r[0] for r in cur.fetchall()]
        for table in tables:
            cur.execute(f"ALTER TABLE public.{quote(table)} ENABLE ROW LEVEL SECURITY")
            cur.execute(f"REVOKE ALL ON TABLE public.{quote(table)} FROM {who}")
        cur.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {who}")
        # Tables this role creates later start closed as well (the next migrate then only has to turn RLS on).
        cur.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {who}")
        cur.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {who}")
    return tables
