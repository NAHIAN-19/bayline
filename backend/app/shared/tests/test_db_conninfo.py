"""DATABASE_URL options (sslmode above all) must survive into both the pooled Django connections and the dedicated LISTEN /
advisory-lock connection, and the dedicated one must notice a dead network instead of hanging forever."""

import pytest
from psycopg.conninfo import conninfo_to_dict

from app.shared.db import raw_conninfo
from backend.settings.database import TimeoutConnection, database_config


def test_sslmode_from_the_url_reaches_the_pooled_connections():
    config = database_config("postgres://u:p@db.example.com:5432/bayline?sslmode=require", pool_max=4)
    assert config["OPTIONS"]["sslmode"] == "require"
    pool = config["OPTIONS"]["pool"]  # our own options are still there
    assert (pool["min_size"], pool["max_size"]) == (1, 4) and pool["connection_class"] is TimeoutConnection


def test_a_url_without_options_still_gets_the_pool_and_timeouts():
    config = database_config("postgres://u:p@localhost/bayline", pool_max=8)
    assert config["ATOMIC_REQUESTS"] is False
    assert config["OPTIONS"]["pool"]["max_size"] == 8 and "sslmode" not in config["OPTIONS"]


def test_the_dedicated_connection_inherits_sslmode():
    db = database_config("postgres://u:p@db.example.com/bayline?sslmode=require", pool_max=4)
    info = conninfo_to_dict(raw_conninfo(db))
    assert info["sslmode"] == "require" and info["host"] == "db.example.com"
    assert "pool" not in info and "options" not in info, (
        "pool and statement_timeout belong to the pooled connections only"
    )


def test_the_dedicated_connection_cannot_hang_on_a_dead_network():
    info = conninfo_to_dict(raw_conninfo())
    assert int(info["connect_timeout"]) <= 10
    assert info["keepalives"] == "1" and int(info["keepalives_idle"]) <= 60


# ------------------------------------------------------------------------------------------ encrypted, pooler-safe
def test_a_remote_database_is_encrypted_by_default_in_production():
    config = database_config("postgres://u:p@db.example.com/bayline", pool_max=4, require_ssl=True)
    assert config["OPTIONS"]["sslmode"] == "require"


def test_a_stricter_mode_in_the_url_is_never_weakened():
    config = database_config("postgres://u:p@db.example.com/bayline?sslmode=verify-full", pool_max=4, require_ssl=True)
    assert config["OPTIONS"]["sslmode"] == "verify-full"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_a_database_on_this_machine_is_not_forced_to_use_tls(host):
    config = database_config(f"postgres://u:p@{host}/bayline", pool_max=4, require_ssl=True)
    assert "sslmode" not in config["OPTIONS"]


def test_development_does_not_force_tls():
    assert "sslmode" not in database_config("postgres://u:p@db.example.com/bayline", pool_max=4)["OPTIONS"]


def test_timeouts_are_set_with_sql_not_as_a_startup_option():
    """Connection poolers (Supabase's included) reject startup parameters they do not know, which would refuse every connection."""
    options = database_config("postgres://u:p@localhost/bayline", pool_max=4)["OPTIONS"]
    assert "options" not in options and options["pool"]["connection_class"] is TimeoutConnection


@pytest.mark.parametrize("autocommit", [True, False])
def test_the_timeouts_really_apply_to_a_new_connection(autocommit):
    import psycopg

    with TimeoutConnection.connect(raw_conninfo(), autocommit=autocommit) as conn:
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE  # nothing left open for the pool
        assert conn.execute("SHOW statement_timeout").fetchone()[0] == "5s"
        assert conn.execute("SHOW lock_timeout").fetchone()[0] == "2s"
