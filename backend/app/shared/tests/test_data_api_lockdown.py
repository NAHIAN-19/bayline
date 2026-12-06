"""Supabase serves every table in `public` over its REST "Data API" to anyone holding the project's public anon key, unless row
level security is on. Bayline reaches the database only through Django, so after every migrate those roles are shut out.
Here a stand-in role plays `anon`; on a plain Postgres (no such role) nothing at all happens."""

import pytest
from django.db import connection

from app.shared.dataapi import lock_down_data_api

pytestmark = pytest.mark.django_db

ROLE = "bl_anon_standin"


def scalar(sql, *params):
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def rls(table):
    return scalar("select relrowsecurity from pg_class where oid = %s::regclass", f"public.{table}")


def can_read(table):
    return scalar("select has_table_privilege(%s, %s, 'SELECT')", ROLE, f"public.{table}")


@pytest.fixture
def standin():
    """What Supabase gives every new table by default: the public roles may do everything to it."""
    with connection.cursor() as cur:
        cur.execute(f"CREATE ROLE {ROLE} NOLOGIN")
        cur.execute(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {ROLE}")
        cur.execute(f"GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {ROLE}")
    yield ROLE  # the test transaction rolls the role back


def test_without_the_public_roles_nothing_changes():
    assert lock_down_data_api(connection, roles=("bl_no_such_role",)) == []
    assert rls("accounts_user") is False


def test_the_tables_are_closed_to_the_public_roles(standin):
    assert can_read("accounts_user") is True  # the Supabase default this guards against
    locked = lock_down_data_api(connection, roles=(standin,))
    assert "accounts_user" in locked and "audit_auditlog" in locked and "junctions_junction" in locked
    assert rls("accounts_user") is True
    assert can_read("accounts_user") is False and can_read("audit_auditlog") is False
    assert scalar("select has_table_privilege(%s, 'public.accounts_user', 'INSERT')", standin) is False


def test_the_owner_still_reads_everything(standin):
    lock_down_data_api(connection, roles=(standin,))
    assert scalar("select count(*) from accounts_user") == 0  # Django's own role is not affected


def test_sequences_are_closed_too(standin):
    lock_down_data_api(connection, roles=(standin,))
    assert scalar("select has_sequence_privilege(%s, 'public.accounts_user_id_seq', 'USAGE')", standin) is False


def test_running_it_twice_is_harmless(standin):
    first = lock_down_data_api(connection, roles=(standin,))
    assert lock_down_data_api(connection, roles=(standin,)) == first


def test_every_migrate_runs_it(standin, settings):
    """The hook is wired to the migrate command, so a table added by a later migration is locked on the next deploy without
    anyone having to remember."""
    from django.core.management.sql import emit_post_migrate_signal

    settings.DATA_API_ROLES = (standin,)
    emit_post_migrate_signal(0, False, "default")
    assert rls("accounts_user") is True and can_read("accounts_user") is False
