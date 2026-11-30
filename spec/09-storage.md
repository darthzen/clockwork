## 9. Storage Interface

v1 is SQLite (D3), but no SQL leaks above the interface:

- `Store` exposes one method per read or write the API needs, e.g.
  `createTicket`, `claimTicket`, `appendRun`, `recordVerdict`,
  `reportCost(groupBy, range)`.
- Queries are written in portable SQL: no SQLite-only functions, no
  `PRAGMA` in query code, types limited to the 2.x set, JSON stored as TEXT
  and parsed in the store.
- The SQLite implementation uses WAL mode and a single writer connection.
- Moving to Postgres-class storage (D3) means a new driver implementing
  `Store` plus a migration of the schema; the API, MCP and UI layers do not
  change.

