## 12. v1 Acceptance Criteria

Each item is testable against a running v1.

1. A user logs in with email and password and gets a session token.
2. An owner creates a project and a second user with no grant sees it as
   viewer only; a member grant lets the second user create tickets.
3. Creating tickets in a project numbers them PRJ-001, PRJ-002, ... within
   the project, and the number survives restart.
4. An agent with its own token claims an open ticket; a second claim on the
   same ticket returns 409.
5. Completing a run stores every field of 7.2, computes cost per 7.1, and
   keeps the run even when the ticket is re-run later (D5).
6. A failed run keeps its row, marks the ticket failed, and a reopen + new
   run leaves both attempts in the run history.
7. A machine check with a failing exit code does not move the ticket to
   done; a passing exit code plus a passing verdict does (D6).
8. A verdict from the run's own agent is rejected (D6).
9. For a cloud endpoint, the verified cost is fetched and stored; a
   >5% difference from the reported cost sets the mismatch flag (D7).
10. For a local endpoint, cost equals inference time × rate and the shadow
    $/1M-token price is stored (D8).
11. `GET /reports/cost?group_by=model_used` returns cost, latency p50/p95,
    pass rate and token volume per model for the date range.
12. The MCP server can list, create, claim, complete and report on tickets
    using only an agent token.
13. The web UI board shows tickets by status per project and the ticket
    detail shows all runs, checks and verdicts.
14. The API test suite passes unchanged against a second Store
    implementation built on a different database (D3).
15. A ticket with a due date, a parent ticket, comments and edits shows
    them on its detail view and in the event history.
16. Every row returned by any endpoint carries created_by and updated_by
    matching the acting principal (D4).
