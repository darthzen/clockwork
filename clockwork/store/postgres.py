from pathlib import Path

import psycopg

from contextlib import contextmanager
from datetime import datetime

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from clockwork import clock

TABLES = {
    "users", "projects", "project_permissions", "model_endpoints", "model_prices",
    "agents", "api_tokens", "tickets", "ticket_labels", "ticket_dependencies",
    "ticket_comments", "runs", "run_generations", "check_results", "verdicts",
    "ticket_events",
}


def _adapt(value):
    """psycopg needs dict and list wrapped to store them in a jsonb column."""
    return Jsonb(value) if isinstance(value, (dict, list)) else value


class PostgresTx:
    def __init__(self, conn, actor: str, now: datetime):
        self.conn = conn
        self.actor = actor
        self.now = now

    def _table(self, table: str) -> sql.Identifier:
        if table not in TABLES:
            raise ValueError(f"unknown table: {table}")
        return sql.Identifier(table)

    def _where(self, key: dict | None):
        parts, params = [], []
        for column, value in (key or {}).items():
            if value is None:
                parts.append(sql.SQL("{} IS NULL").format(sql.Identifier(column)))
            else:
                parts.append(sql.SQL("{} = %s").format(sql.Identifier(column)))
                params.append(_adapt(value))
        clause = sql.SQL(" AND ").join(parts) if parts else sql.SQL("TRUE")
        return clause, params

    def insert(self, table: str, values: dict) -> dict:
        row = {**values, "created_by": self.actor, "created_at": self.now,
               "updated_by": self.actor, "updated_at": self.now}
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
            self._table(table),
            sql.SQL(", ").join(sql.Identifier(c) for c in row),
            sql.SQL(", ").join(sql.Placeholder() * len(row)))
        return self.conn.execute(query, [_adapt(v) for v in row.values()]).fetchone()

    def update(self, table: str, key: dict, values: dict) -> dict:
        row = {**values, "updated_by": self.actor, "updated_at": self.now}
        where, where_params = self._where(key)
        query = sql.SQL("UPDATE {} SET {} WHERE {} RETURNING *").format(
            self._table(table),
            sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(c)) for c in row),
            where)
        result = self.conn.execute(
            query, [_adapt(v) for v in row.values()] + where_params).fetchone()
        if result is None:
            raise LookupError(f"no row in {table} for {key}")
        return result

    def delete(self, table: str, key: dict) -> int:
        where, params = self._where(key)
        query = sql.SQL("DELETE FROM {} WHERE {}").format(self._table(table), where)
        return self.conn.execute(query, params).rowcount

    def get(self, table: str, key: dict, for_update: bool = False) -> dict | None:
        where, params = self._where(key)
        query = sql.SQL("SELECT * FROM {} WHERE {}{}").format(
            self._table(table), where, sql.SQL(" FOR UPDATE" if for_update else ""))
        return self.conn.execute(query, params).fetchone()

    def find(self, table: str, where: dict | None = None, *, order_by: str = "id",
             descending: bool = True, limit: int | None = None, before=None) -> list[dict]:
        clause, params = self._where(where)
        if before is not None:
            comparison = " < %s" if descending else " > %s"
            clause = clause + sql.SQL(" AND ") + sql.Identifier(order_by) + sql.SQL(comparison)
            params.append(before)
        query = sql.SQL("SELECT * FROM {} WHERE {} ORDER BY {} {}").format(
            self._table(table), clause, sql.Identifier(order_by),
            sql.SQL("DESC" if descending else "ASC"))
        if limit is not None:
            query = query + sql.SQL(" LIMIT %s")
            params.append(limit)
        return self.conn.execute(query, params).fetchall()

    def append_event(self, ticket: dict, kind: str, *, run_id: str | None = None,
                     detail: dict | None = None) -> dict:
        self.conn.execute("SELECT pg_advisory_xact_lock(7001)")  # 3.12
        return self.insert("ticket_events", {
            "project_id": ticket["project_id"], "ticket_id": ticket["id"],
            "run_id": run_id, "kind": kind, "detail": detail or {}})

    def max_event_seq(self) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(max(seq), 0) AS m FROM ticket_events").fetchone()
        return int(row["m"])

    def events_after(self, after: int, project_ids: list | None = None,
                     limit: int | None = None) -> list[dict]:
        query = ("SELECT * FROM ticket_events WHERE seq > %s"
                 + (" AND project_id = ANY(%s)" if project_ids is not None else "")
                 + " ORDER BY seq" + (" LIMIT %s" if limit is not None else ""))
        params: list = [after]
        if project_ids is not None:
            params.append(project_ids)
        if limit is not None:
            params.append(limit)
        return self.conn.execute(query, params).fetchall()

    def count_active_owners(self) -> int:
        row = self.conn.execute(
            "SELECT count(*) FROM users WHERE role = 'owner' AND is_active").fetchone()
        return int(row["count"])

    def visible_project_ids(self, user: dict) -> list[str]:
        rows = self.conn.execute(
            """SELECT p.id
FROM projects p
LEFT JOIN project_permissions g ON g.project_id = p.id AND g.user_id = %(user_id)s
WHERE %(global_role)s = 'owner' OR COALESCE(g.role, %(global_role)s) <> 'none'
ORDER BY p.id;""",
            {"user_id": user["id"], "global_role": user["role"]}).fetchall()
        return [r["id"] for r in rows]

class PostgresStore:
    def __init__(self, database_url: str, min_size: int = 2, max_size: int = 10):
        self.pool = ConnectionPool(database_url, min_size=min_size, max_size=max_size,
                                   kwargs={"row_factory": dict_row}, open=True)

    @contextmanager
    def transaction(self, actor: str):
        with self.pool.connection() as conn:  # commit on success, rollback on exception
            yield PostgresTx(conn, actor, clock.now())

    def close(self) -> None:
        self.pool.close()

    def migrate(self) -> None:
        folder = Path(__file__).parent / "migrations"
        with self.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(7000)")   # one replica migrates at a time
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                         "version integer PRIMARY KEY, applied_at timestamptz NOT NULL)")
            applied = {row["version"] for row in
                       conn.execute("SELECT version FROM schema_migrations").fetchall()}
            for path in sorted(folder.glob("*.sql")):
                version = int(path.name.split("_")[0])
                if version not in applied:
                    conn.execute(path.read_text())
                    conn.execute("INSERT INTO schema_migrations (version, applied_at) "
                                 "VALUES (%s, now())", [version])

    def ping(self) -> bool:
        """10.4: SELECT 1; True when the database answers, False otherwise.

        A 1s connect timeout keeps /readyz answering 503 in about a second.
        """
        try:
            with self.pool.connection(timeout=1) as conn:
                conn.execute("SELECT 1")
            return True
        except psycopg.Error:
            return False
