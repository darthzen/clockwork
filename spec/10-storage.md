## 10. Storage Interface

All database access goes through one interface (D3). Nothing outside
`clockwork/store/` imports `psycopg` or contains SQL. v1 ships one
implementation, `PostgresStore`. A contract-test suite written against the
interface (10.5) is what any later driver must pass.

### 10.1 Shape

Two protocols, file `clockwork/store/base.py`:

- `Store`: owns the connection pool. `store.transaction(actor)` is a context manager that yields a `Tx`. It commits when the block ends normally and rolls back when the block raises.
- `Tx`: one database transaction. It exposes five generic operations (10.2) and the named queries (10.3). It carries `tx.actor`, the principal reference written to the audit columns (2.6), and `tx.now`, the time read once from `clockwork.clock.now()` when the transaction started. All timestamps written inside one transaction use `tx.now`.

Rows are plain `dict` objects keyed by column name. `jsonb` columns arrive
as Python `dict` or `list`, `timestamptz` columns as timezone-aware
`datetime`.

Rules for callers:

- One service function is one transaction, with two exceptions that the reference code shows: `sweep_once` (4.5) and `verify_once` (8.5).
- A transaction is short. No HTTP call and no sleep happens inside one.
- The isolation level is PostgreSQL's default, READ COMMITTED. Correctness comes from the row locks of 4.9, not from a stricter level.

### 10.2 Generic operations

Reference code, file `clockwork/store/postgres.py`. This code was run against
PostgreSQL with the pinned `psycopg` version.

```python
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
```

What the five operations guarantee:

| operation | behaviour |
|---|---|
| `insert(table, values)` | inserts one row, fills the four audit columns, returns the stored row |
| `update(table, key, values)` | updates the one row matching `key`, fills `updated_by` and `updated_at`, returns the stored row; raises `LookupError` when no row matches |
| `delete(table, key)` | deletes matching rows, returns how many |
| `get(table, key, for_update=False)` | returns the one row matching `key`, or `None`; `for_update=True` locks it until the transaction ends |
| `find(table, where, order_by, descending, limit, before)` | returns matching rows ordered by one column; `before` is the pagination cursor of 2.8 |

In `key` and `where`, every entry is an equality test and all entries must
hold; a value of `None` tests for NULL. Column names in these dictionaries
come from code, never from a request.

### 10.3 Named queries

Each is a method of `Tx`. Anything not listed here is done with the generic
operations.

| method | returns | definition |
|---|---|---|
| `next_ticket_number(project_id)` | `int` | reference SQL in 4.8 |
| `select_next_ticket(agent, project_id, ticket_type, min_tier_at_least)` | ticket row or `None`, locked | reference SQL in 4.6 |
| `next_higher_tier(min_tier)` | `int` or `None` | `SELECT min(tier) FROM agents WHERE role = 'worker' AND is_active AND tier > %s` |
| `unmet_dependencies(ticket_id)` | list of ticket rows | tickets that `ticket_id` depends on whose status is not `done` |
| `dependency_edges(project_id, excluding_ticket_id)` | list of `(ticket_id, depends_on_ticket_id)` | every dependency pair of the project except those whose `ticket_id` is the excluded one (4.6) |
| `replace_labels(ticket_id, labels)` | none | delete the ticket's labels, insert the new set |
| `replace_dependencies(ticket_id, ticket_ids)` | none | delete the ticket's dependencies, insert the new set |
| `ticket_extras(ticket_ids)` | dict: ticket id to `{"labels", "depends_on", "ready"}` | the added ticket fields of 5.2, for a batch |
| `find_tickets(filters, limit, before)` | list of ticket rows | the filters of 5.4 plus `project_ids` (visibility); order `id` descending |
| `run_extras(run_ids)` | dict: run id to `{"check_result", "verdict"}` | the added run fields of 5.2, for a batch |
| `find_runs(filters, limit, before)` | list of run rows | the filters of 5.5 plus `project_ids`; order `id` descending |
| `stale_running_run_ids(cutoff)` | list of run ids | `SELECT id FROM runs WHERE state = 'running' AND last_heartbeat_at < %s ORDER BY id` |
| `add_generations(run_id, generation_ids)` | number inserted | insert pending rows, skipping ids the run already has |
| `lease_pending_generation()` | generation row or `None`, locked | reference SQL below |
| `requeue_failed_generations(run_id)` | number changed | set `failed` generations of the run to `pending`, `attempts = 0`, `next_attempt_at = tx.now` |
| `visible_project_ids(user)` | list of project ids | reference SQL below |
| `events_after(after, project_ids, limit)` | list of event rows | `seq > after`, optional project filter, order `seq` ascending |
| `max_event_seq()` | `int` | `SELECT COALESCE(max(seq), 0) FROM ticket_events` |
| `cost_report(dimensions, filters)` | `(rows, totals)` | reference SQL in 9.5 |
| `count_active_owners()` | `int` | `SELECT count(*) FROM users WHERE role = 'owner' AND is_active` |

`project_ids` is `None` for "all projects" (agents) and a list for a user.
An empty list matches nothing.

Reference SQL for the less obvious ones:

```sql
-- unmet_dependencies
SELECT dt.*
FROM ticket_dependencies d
JOIN tickets dt ON dt.id = d.depends_on_ticket_id
WHERE d.ticket_id = %(ticket_id)s AND dt.status <> 'done'
ORDER BY dt.id;

-- ticket_extras, the "ready" part: ids from the batch that are NOT ready
SELECT t.id
FROM tickets t
WHERE t.id = ANY(%(ticket_ids)s)
  AND (t.status <> 'open' OR EXISTS (
        SELECT 1
        FROM ticket_dependencies d
        JOIN tickets dt ON dt.id = d.depends_on_ticket_id
        WHERE d.ticket_id = t.id AND dt.status <> 'done'));

-- add_generations
INSERT INTO run_generations
    (id, run_id, provider_generation_id, state, attempts, next_attempt_at,
     created_by, created_at, updated_by, updated_at)
VALUES (%(id)s, %(run_id)s, %(generation_id)s, 'pending', 0, %(now)s,
        %(actor)s, %(now)s, %(actor)s, %(now)s)
ON CONFLICT (run_id, provider_generation_id) DO NOTHING;

-- lease_pending_generation
SELECT *
FROM run_generations
WHERE state = 'pending' AND next_attempt_at <= %(now)s
ORDER BY next_attempt_at, id
LIMIT 1
FOR UPDATE SKIP LOCKED;

-- visible_project_ids: a grant replaces the global role; 'none' hides the project
SELECT p.id
FROM projects p
LEFT JOIN project_permissions g ON g.project_id = p.id AND g.user_id = %(user_id)s
WHERE %(global_role)s = 'owner' OR COALESCE(g.role, %(global_role)s) <> 'none'
ORDER BY p.id;

-- find_runs, the extra condition for awaiting=check
r.state = 'completed' AND r.result IS NULL AND r.machine_check_command IS NOT NULL
AND t.status = 'in_review' AND t.claimant_run_id = r.id
AND NOT EXISTS (SELECT 1 FROM check_results c WHERE c.run_id = r.id)

-- find_runs, the extra condition for awaiting=verdict
r.state = 'completed' AND r.result IS NULL AND r.requires_verdict
AND t.status = 'in_review' AND t.claimant_run_id = r.id
AND NOT EXISTS (SELECT 1 FROM verdicts v WHERE v.run_id = r.id)
AND (r.machine_check_command IS NULL
     OR EXISTS (SELECT 1 FROM check_results c WHERE c.run_id = r.id AND c.passed))
```

`find_tickets` and `find_runs` build their WHERE clause from a list of
fixed condition strings, one per filter that is present, joined with
` AND `, with all values passed as parameters. `find_runs` always joins
`tickets t ON t.id = r.ticket_id`.

### 10.4 Connections and migrations

- `PostgresStore` opens one `psycopg_pool.ConnectionPool` with the sizes from configuration (13.4). The process creates exactly one store, at start-up, and closes it at shutdown.
- `store.migrate()` applies pending migration files (13.6). `store.ping()` runs `SELECT 1` and returns `True` or `False`; `/readyz` uses it.
- Unique-constraint violations surface as `psycopg.errors.UniqueViolation`. The service layer catches that exception only where 2.7 names a "taken" or "exists" code, and maps it to that code.

### 10.5 Contract tests

`tests/store/` holds the contract tests. They use only `Store` and `Tx`
methods, never SQL, and they are the suite a later driver must pass (D3).
They cover, at least:

1. `insert` fills the audit columns from `tx.actor` and `tx.now`; `update` changes only `updated_by` and `updated_at` of the four.
2. `get` with a missing key returns `None`; `update` with a missing key raises `LookupError`.
3. A `dict` and a `list` written to a `jsonb` column are read back equal.
4. `find` returns newest first and `before` continues exactly after the last row, with no gap and no repeat, across three pages.
5. A block that raises leaves no row behind; a block that ends normally commits.
6. `next_ticket_number` returns 1, 2, 3 for three calls on a new project.
7. `select_next_ticket` honours priority order, `min_tier`, assignee, the type and tier filters, and skips a ticket with an unmet dependency.
8. Two transactions open at once: the second `select_next_ticket` does not return the ticket the first one locked.
9. Inserting a second `running` run for one ticket raises a unique violation.
10. `append_event` returns rising `seq` values, and `events_after` returns them in order.
11. `visible_project_ids` honours a grant in both directions, including `none`, and returns everything for a global owner.
12. `lease_pending_generation` returns only due generations and each one to a single caller.
