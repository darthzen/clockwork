"""WP-02: AC-03 (ready case) and AC-04 (migrations)."""

from clockwork import runtime
from clockwork.config import Settings
from clockwork.main import create_app
from clockwork.store.postgres import TABLES


def test_ac_03_readyz_ready(client):
    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json() == {"status": "ready"}


def test_ac_04_migrate_creates_sixteen_tables(store):
    with store.pool.connection() as conn:
        tables = {row["table_name"] for row in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'").fetchall()}
    assert tables == TABLES | {"schema_migrations"}
    assert len(TABLES) == 16


def test_ac_04_second_migrate_changes_nothing(store):
    with store.pool.connection() as conn:
        before = {row["table_name"]: row["table_schema"] for row in conn.execute(
            "SELECT table_name, table_schema FROM information_schema.tables "
            "WHERE table_schema = 'public'").fetchall()}
        before["rows"] = conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version").fetchall()
    store.migrate()
    with store.pool.connection() as conn:
        after = {row["table_name"]: row["table_schema"] for row in conn.execute(
            "SELECT table_name, table_schema FROM information_schema.tables "
            "WHERE table_schema = 'public'").fetchall()}
        after["rows"] = conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version").fetchall()
    assert before == after
    assert [r["version"] for r in after["rows"]] == [1, 2, 3, 4]
