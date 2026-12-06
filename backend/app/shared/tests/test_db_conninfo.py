"""DATABASE_URL options (sslmode above all) must survive into both the pooled Django connections and the dedicated LISTEN /
advisory-lock connection, and the dedicated one must notice a dead network instead of hanging forever."""

from psycopg.conninfo import conninfo_to_dict

from app.shared.db import raw_conninfo
from backend.settings.database import database_config


def test_sslmode_from_the_url_reaches_the_pooled_connections():
    config = database_config("postgres://u:p@db.example.com:5432/bayline?sslmode=require", pool_max=4)
    assert config["OPTIONS"]["sslmode"] == "require"
    assert config["OPTIONS"]["pool"] == {"min_size": 1, "max_size": 4}  # our own options are still there
    assert "statement_timeout=5000" in config["OPTIONS"]["options"]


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
