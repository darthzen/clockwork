from pathlib import Path

import psycopg

from contextlib import contextmanager
from datetime import datetime

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from clockwork import clock
from clockwork import ids

TABLES = {
    "users", "projects", "project_permissions", "model_endpoints", "model_prices",
    "agents", "api_tokens", "tickets", "ticket_labels", "ticket_dependencies",
    "ticket_comments", "runs", "run_generations", "check_results", "verdicts",
    "ticket_events",
}


def _adapt(value):
    """psycopg needs dict and list wrapped to store them in a jsonb column."""
    return Jsonb(value) if isinstance(value, (dict, list)) else value


DIMENSION_SQL = {
    "model": "COALESCE(r.model_used, 'unknown')",
    "parameters": "r.parameters_hash",
    "agent": "r.agent_id",
    "project": "t.project_id",
    "ticket_type": "t.type",
    "endpoint": "r.endpoint_id",
    "endpoint_kind": "e.kind",
    "tier": "r.tier::text",
    "day": "to_char(r.finished_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')",
}

_REPORT_BODY = """\
       count(*) AS runs,
       count(*) FILTER (WHERE r.state = 'completed') AS runs_completed,
       count(*) FILTER (WHERE r.state = 'failed') AS runs_failed,
       count(*) FILTER (WHERE r.state = 'released') AS runs_released,
       count(*) FILTER (WHERE r.state = 'abandoned') AS runs_abandoned,
       count(*) FILTER (WHERE r.result = 'passed') AS runs_passed,
       count(*) FILTER (WHERE r.result = 'rejected') AS runs_rejected,
       count(c.id) AS checks_recorded,
       count(c.id) FILTER (WHERE c.passed) AS checks_passed,
       count(v.id) AS verdicts_recorded,
       count(v.id) FILTER (WHERE v.passed) AS verdicts_passed,
       avg(v.score) AS verdict_score_avg,
       COALESCE(sum(r.cost_usd), 0) AS cost_usd,
       COALESCE(sum(r.tokens_input), 0) AS tokens_input,
       COALESCE(sum(r.tokens_output), 0) AS tokens_output,
       COALESCE(sum(r.tokens_cache_read), 0) AS tokens_cache_read,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY r.latency_ms) AS latency_p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY r.latency_ms) AS latency_p95_ms,
       count(*) FILTER (WHERE r.mismatch) AS mismatch_count,
       count(*) FILTER (WHERE r.verification_state = 'verified') AS runs_verified,
       count(*) FILTER (WHERE r.verification_state IN ('pending','failed')) AS runs_unverified
FROM runs r
JOIN tickets t ON t.id = r.ticket_id
JOIN projects p ON p.id = t.project_id
JOIN model_endpoints e ON e.id = r.endpoint_id
LEFT JOIN check_results c ON c.run_id = r.id
LEFT JOIN verdicts v ON v.run_id = r.id
WHERE r.state <> 'running'
  AND r.finished_at >= %(date_from)s AND r.finished_at < %(date_to)s
  AND (%(project_ids)s::text[] IS NULL OR t.project_id = ANY(%(project_ids)s::text[]))
  AND (%(agent_id)s::text IS NULL OR r.agent_id = %(agent_id)s)
  AND (%(endpoint_id)s::text IS NULL OR r.endpoint_id = %(endpoint_id)s)
  AND (%(model)s::text IS NULL OR r.model_used = %(model)s)
  AND (%(ticket_type)s::text IS NULL OR t.type = %(ticket_type)s)
"""



def cost_report_sql(dimensions: list[str]) -> tuple[str, str]:
    """9.5 lines 127-130: the rows and totals statements for the given dimensions."""
    names = ["g" + str(i) for i in range(1, len(dimensions) + 1)]
    group = ", ".join(names)
    select = "SELECT " + DIMENSION_SQL[dimensions[0]] + " AS g1,"
    for i, dim in enumerate(dimensions[1:], 2):
        select += "\n" + " " * 7 + DIMENSION_SQL[dim] + " AS g" + str(i) + ","
    rows = select + "\n" + _REPORT_BODY.rstrip("\n")
    rows += "\nGROUP BY " + group + "\nORDER BY cost_usd DESC, " + group + "\nLIMIT 1001;"
    _body = _REPORT_BODY.rstrip("\n")
    _first, _rest = _body.split("\n", 1)
    totals = "SELECT " + _first.lstrip() + "\n" + _rest
    totals += "\nORDER BY cost_usd DESC\nLIMIT 1001;"
    return rows, totals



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

    def next_ticket_number(self, project_id: str) -> int:
        row = self.conn.execute(
            """UPDATE projects
SET next_ticket_number = next_ticket_number + 1
WHERE id = %(project_id)s
RETURNING next_ticket_number - 1 AS number;""",
            {"project_id": project_id}).fetchone()
        return int(row["number"])

    def unmet_dependencies(self, ticket_id: str) -> list[dict]:
        return self.conn.execute(
            """SELECT dt.*
FROM ticket_dependencies d
JOIN tickets dt ON dt.id = d.depends_on_ticket_id
WHERE d.ticket_id = %(ticket_id)s AND dt.status <> 'done'
ORDER BY dt.id;""",
            {"ticket_id": ticket_id}).fetchall()

    def dependency_edges(self, project_id: str,
                         excluding_ticket_id: str | None) -> list[tuple[str, str]]:
        rows = self.conn.execute(
            """SELECT d.ticket_id AS ticket_id, d.depends_on_ticket_id
FROM ticket_dependencies d
JOIN tickets t ON t.id = d.ticket_id
WHERE t.project_id = %(project_id)s
  AND d.ticket_id <> %(excluding)s
ORDER BY d.ticket_id, d.depends_on_ticket_id;""",
            {"project_id": project_id, "excluding": excluding_ticket_id}).fetchall()
        return [(r["ticket_id"], r["depends_on_ticket_id"]) for r in rows]

    def replace_labels(self, ticket_id: str, labels: list[str]) -> None:
        self.delete("ticket_labels", {"ticket_id": ticket_id})
        for label in labels:
            self.insert("ticket_labels", {"ticket_id": ticket_id, "label": label})

    def replace_dependencies(self, ticket_id: str, ticket_ids: list[str]) -> None:
        self.delete("ticket_dependencies", {"ticket_id": ticket_id})
        for other in ticket_ids:
            self.insert("ticket_dependencies",
                        {"ticket_id": ticket_id,
                         "depends_on_ticket_id": other})

    def ticket_extras(self, ticket_ids: list[str]) -> dict:
        out = {t: {"labels": [], "depends_on": [], "ready": True} for t in ticket_ids}
        if not ticket_ids:
            return out
        rows = self.conn.execute(
            "SELECT ticket_id, label FROM ticket_labels"
            " WHERE ticket_id = ANY(%s) ORDER BY label", (ticket_ids,)).fetchall()
        for r in rows:
            out[r["ticket_id"]]["labels"].append(r["label"])
        rows = self.conn.execute(
            "SELECT ticket_id, depends_on_ticket_id FROM ticket_dependencies"
            " WHERE ticket_id = ANY(%s) ORDER BY depends_on_ticket_id",
            (ticket_ids,)).fetchall()
        for r in rows:
            out[r["ticket_id"]]["depends_on"].append(r["depends_on_ticket_id"])
        rows = self.conn.execute(
            """SELECT t.id
FROM tickets t
WHERE t.id = ANY(%(ticket_ids)s)
  AND (t.status <> 'open' OR EXISTS (
        SELECT 1
        FROM ticket_dependencies d
        JOIN tickets dt ON dt.id = d.depends_on_ticket_id
        WHERE d.ticket_id = t.id AND dt.status <> 'done'));""",
            {"ticket_ids": ticket_ids}).fetchall()
        for r in rows:
            out[r["id"]]["ready"] = False
        return out

    def find_tickets(self, filters: dict, limit: int | None = None,
                     before: str | None = None) -> list[dict]:
        parts: list[str] = []
        params: list = []
        if filters.get("project_ids") is not None:
            parts.append("t.project_id = ANY(%s)")
            params.append(filters["project_ids"])
        if filters.get("project_id") is not None:
            parts.append("t.project_id = %s")
            params.append(filters["project_id"])
        if filters.get("statuses") is not None:
            parts.append("t.status = ANY(%s)")
            params.append(filters["statuses"])
        for key in ("type", "priority", "assignee_agent_id", "parent_id"):
            if filters.get(key) is not None:
                parts.append("t.{} = %s".format(key))
                params.append(filters[key])
        if filters.get("label") is not None:
            parts.append(
                "EXISTS (SELECT 1 FROM ticket_labels l"
                " WHERE l.ticket_id = t.id AND l.label = %s)")
            params.append(filters["label"])
        if filters.get("ready") is True:
            parts.append(
                "t.status = 'open' AND NOT EXISTS ("
                "SELECT 1 FROM ticket_dependencies d"
                " JOIN tickets dt ON dt.id = d.depends_on_ticket_id"
                " WHERE d.ticket_id = t.id AND dt.status <> 'done')")
        if filters.get("ready") is False:
            parts.append(
                "(t.status <> 'open' OR EXISTS ("
                "SELECT 1 FROM ticket_dependencies d"
                " JOIN tickets dt ON dt.id = d.depends_on_ticket_id"
                " WHERE d.ticket_id = t.id AND dt.status <> 'done'))")
        if before is not None:
            parts.append("t.id < %s")
            params.append(before)
        query = ("SELECT t.* FROM tickets t"
                 + (" WHERE " + " AND ".join(parts) if parts else "")
                 + " ORDER BY t.id DESC"
                 + (" LIMIT %s" if limit is not None else ""))
        if limit is not None:
            params.append(limit)
        return self.conn.execute(query, params).fetchall()

    def add_generations(self, run_id: str, generation_ids: list[str]) -> int:
        total = 0
        for generation_id in generation_ids:
            cur = self.conn.execute("""-- add_generations
INSERT INTO run_generations
    (id, run_id, provider_generation_id, state, attempts, next_attempt_at,
     created_by, created_at, updated_by, updated_at)
VALUES (%(id)s, %(run_id)s, %(generation_id)s, 'pending', 0, %(now)s,
        %(actor)s, %(now)s, %(actor)s, %(now)s)
ON CONFLICT (run_id, provider_generation_id) DO NOTHING;""",
                {"id": ids.new_id(), "run_id": run_id,
                 "generation_id": generation_id,
                 "now": self.now, "actor": self.actor})
            total += cur.rowcount
        return total

    def select_next_ticket(self, agent: dict, project_id: str | None,
                           ticket_type: str | None,
                           min_tier_at_least: int | None) -> dict | None:
        return self.conn.execute(
            """SELECT t.*
FROM tickets t
JOIN projects p ON p.id = t.project_id
WHERE t.status = 'open'
  AND p.status = 'active'
  AND t.min_tier <= %(agent_tier)s
  AND (t.assignee_agent_id IS NULL OR t.assignee_agent_id = %(agent_id)s)
  AND (%(project_id)s::text IS NULL OR t.project_id = %(project_id)s)
  AND (%(ticket_type)s::text IS NULL OR t.type = %(ticket_type)s)
  AND (%(min_tier_at_least)s::integer IS NULL OR t.min_tier >= %(min_tier_at_least)s)
  AND NOT EXISTS (
        SELECT 1
        FROM ticket_dependencies d
        JOIN tickets dt ON dt.id = d.depends_on_ticket_id
        WHERE d.ticket_id = t.id AND dt.status <> 'done')
ORDER BY CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                         WHEN 'medium' THEN 2 ELSE 3 END,
         t.id
LIMIT 1
FOR UPDATE OF t SKIP LOCKED;""",
            {"agent_tier": agent["tier"], "agent_id": agent["id"],
             "project_id": project_id, "ticket_type": ticket_type,
             "min_tier_at_least": min_tier_at_least}).fetchone()

    def find_runs(self, filters: dict, limit: int | None = None,
                  before: str | None = None) -> list[dict]:
        parts: list[str] = []
        params: list = []
        if filters.get("project_ids") is not None:
            parts.append("t.project_id = ANY(%s)")
            params.append(filters["project_ids"])
        if filters.get("project_id") is not None:
            parts.append("t.project_id = %s")
            params.append(filters["project_id"])
        for key in ("ticket_id", "agent_id", "state", "verification_state"):
            if filters.get(key) is not None:
                parts.append("r.{} = %s".format(key))
                params.append(filters[key])
        if "mismatch" in filters and filters["mismatch"] is not None:
            parts.append("r.mismatch = %s")
            params.append(filters["mismatch"])
        if filters.get("awaiting") == "check":
            parts.append("""r.state = 'completed' AND r.result IS NULL AND r.machine_check_command IS NOT NULL
AND t.status = 'in_review' AND t.claimant_run_id = r.id
AND NOT EXISTS (SELECT 1 FROM check_results c WHERE c.run_id = r.id)""")
        elif filters.get("awaiting") == "verdict":
            parts.append("""r.state = 'completed' AND r.result IS NULL AND r.requires_verdict
AND t.status = 'in_review' AND t.claimant_run_id = r.id
AND NOT EXISTS (SELECT 1 FROM verdicts v WHERE v.run_id = r.id)
AND (r.machine_check_command IS NULL
     OR EXISTS (SELECT 1 FROM check_results c WHERE c.run_id = r.id AND c.passed))""")
        if before is not None:
            parts.append("r.id < %s")
            params.append(before)
        query = ("SELECT r.* FROM runs r JOIN tickets t ON t.id = r.ticket_id"
                 + (" WHERE " + " AND ".join(parts) if parts else "")
                 + " ORDER BY r.id DESC"
                 + (" LIMIT %s" if limit is not None else ""))
        if limit is not None:
            params.append(limit)
        return self.conn.execute(query, params).fetchall()

    def run_extras(self, run_ids: list[str]) -> dict:
        if not run_ids:
            return {}
        checks = self.conn.execute(
            "SELECT * FROM check_results WHERE run_id = ANY(%s)",
            [run_ids]).fetchall()
        verdicts = self.conn.execute(
            "SELECT * FROM verdicts WHERE run_id = ANY(%s)",
            [run_ids]).fetchall()
        check_map = {r["run_id"]: r for r in checks}
        verdict_map = {r["run_id"]: r for r in verdicts}
        return {rid: {"check_result": check_map.get(rid),
                      "verdict": verdict_map.get(rid)}
                for rid in run_ids}

    def next_higher_tier(self, min_tier: int) -> int | None:
        row = self.conn.execute(
            "SELECT min(tier) FROM agents WHERE role = 'worker' AND is_active AND tier > %s",
            (min_tier,)).fetchone()
        return row["min"] if row else None

    def stale_running_run_ids(self, cutoff: datetime) -> list[str]:
        rows = self.conn.execute(
            "SELECT id FROM runs WHERE state = 'running' AND last_heartbeat_at < %s ORDER BY id",
            (cutoff,)).fetchall()
        return [r["id"] for r in rows]

    def lease_pending_generation(self) -> dict | None:
        return self.conn.execute(
            """-- lease_pending_generation
SELECT *
FROM run_generations
WHERE state = 'pending' AND next_attempt_at <= %(now)s
ORDER BY next_attempt_at, id
LIMIT 1
FOR UPDATE SKIP LOCKED;""",
            {"now": self.now}).fetchone()

    def requeue_failed_generations(self, run_id: str) -> int:
        result = self.conn.execute(
            "UPDATE run_generations SET state = 'pending', attempts = 0, next_attempt_at = %(now)s, updated_by = %(actor)s, updated_at = %(now)s WHERE run_id = %(run_id)s AND state = 'failed'",
            {"run_id": run_id, "now": self.now, "actor": self.actor})
        return result.rowcount



    def cost_report(self, dimensions: list[str], filters: dict) -> tuple[list[dict], dict]:
        """10.3: the rows and totals statements of 9.5 with the given filters."""
        rows_sql, totals_sql = cost_report_sql(dimensions)
        rows = self.conn.execute(rows_sql, filters).fetchall()
        totals = self.conn.execute(totals_sql, filters).fetchone()
        return rows, totals

    def parameters_by_hash(self, hashes: list[str]) -> dict:
        """9.3 line 88: one parameters object per distinct hash."""
        if not hashes:
            return {}
        rows = self.conn.execute(
            """SELECT DISTINCT ON (parameters_hash) parameters_hash, parameters
FROM runs WHERE parameters_hash = ANY(%(hashes)s) ORDER BY parameters_hash, id DESC""",
            {"hashes": hashes}).fetchall()
        return {r["parameters_hash"]: r["parameters"] for r in rows}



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
