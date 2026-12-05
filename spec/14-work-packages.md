## 14. Work Packages

The build is split into seventeen work packages, sized so that one package and
the subsections it names fit in a single working session of a
qwen3.8:27b-class model (D11).

### 14.1 Rules for every work package

1. Do the packages in order. Each one builds on the ones before it.
2. Before starting, read section 2 (conventions) and the subsections listed under "Read". Nothing else in the spec is needed for that package.
3. Copy every block the spec calls reference code or reference SQL exactly. Write only the code around it.
4. Write the tests listed for the package first, then the code. A package is done when `python3 -m compileall -q clockwork` reports nothing and `pytest -q` passes for this package and every earlier one.
5. Never change an earlier package's test to make it pass. If an earlier test fails, the new code is wrong.
6. Keep to the file names of 13.2 and the names in the spec. Add no dependency, no file outside the layout, and no feature that the spec does not list.
7. Each test function carries the acceptance ids it proves in its name or docstring, for example `test_ac_14_ticket_numbers`.

Each package lists the acceptance criteria of section 15 that its tests must prove.

### 14.2 WP-01 Scaffold

- Goal: a running app with the error format, health probes and the test harness.
- Read: 2.3, 2.4, 2.7, 5.1, 5.11, 13.1, 13.2, 13.3, 13.4, 13.5.
- Build: `requirements.txt`, `clockwork/config.py`, `clock.py`, `ids.py`, `runtime.py`, `errors.py`, `present.py` (the `ts` function), `main.py` with `create_app()`, the four exception handlers, `/healthz` and `/readyz`; `tests/conftest.py` with the `client` fixture.
- Tests: `tests/api/test_wp01_scaffold.py`.
- Proves: AC-01, AC-02, AC-03 (the not-ready case).

### 14.3 WP-02 Storage

- Goal: the schema, the generic storage operations and the migration runner.
- Read: all of section 3, 10.1, 10.2, 10.4, 10.5, 13.6.
- Build: `clockwork/store/migrations/0001_init.sql`, `store/base.py`, `store/postgres.py` (generic operations, `append_event`, `migrate`, `ping`, `max_event_seq`, `events_after`); the `store` fixture; `/readyz` wired to `ping`.
- Tests: `tests/store/test_generic.py`, `tests/store/test_events.py`.
- Proves: AC-03 (the ready case), AC-04, AC-05, AC-06, and contract tests 1 to 5, 9 and 10 of 10.5.

### 14.4 WP-03 Users, login and tokens

- Goal: people can log in; tokens can be created, listed and revoked.
- Read: 2.6, 2.8, 2.10, 3.2, 3.6, 5.10, 11.1, 11.2, 11.5, 11.6.
- Build: `clockwork/auth.py` (11.1 and 11.2 code), `services/users.py`, `api/deps.py`, `api/auth.py`, `api/users.py`, the bootstrap step, `present.py` functions for user and token, the pagination helper, `count_active_owners`.
- Tests: `tests/api/test_wp03_users.py`.
- Proves: AC-07 to AC-13.

### 14.5 WP-04 Projects and permissions

- Goal: projects, grants, effective roles and hidden projects.
- Read: 3.3, 4.7, 5.3, 11.3, 11.4, and `visible_project_ids` in 10.3.
- Build: the role functions of 11.3 in `auth.py`, `services/projects.py`, `api/projects.py`, `visible_project_ids`.
- Tests: `tests/api/test_wp04_projects.py`, `tests/store/test_visibility.py`.
- Proves: AC-14 to AC-18, and contract test 11.

### 14.6 WP-05 Agents, endpoints and prices

- Goal: the catalogue a run refers to, and agent credentials.
- Read: 3.4, 3.5, 3.14, 5.7, 11.5.
- Build: `clockwork/canonical.py`, `services/agents.py`, `api/agents.py`.
- Tests: `tests/api/test_wp05_agents.py`.
- Proves: AC-19 to AC-22.

### 14.7 WP-06 Tickets, comments and events

- Goal: tickets can be created, read, listed, edited and discussed, and every change is in the event feed.
- Read: 2.2, 3.7, 3.8, 3.12, 4.1, 4.6 (dependencies and `parent_id` only), 4.7, 4.8, 5.2, 5.4, 5.9, and the ticket queries in 10.3.
- Build: `services/tickets.py` (create, get, list, patch, comments), `services/events.py`, `api/tickets.py`, `api/events.py`, the ticket queries of 10.3, `present.py` functions for ticket, comment and event.
- Tests: `tests/api/test_wp06_tickets.py`, `tests/api/test_wp06_events.py`.
- Proves: AC-23 to AC-31.

### 14.8 WP-07 Usage, cost and roll-up functions

- Goal: the functions that turn usage into cost and generations into verified figures. No endpoint yet.
- Read: 3.9, 3.10, 8.1, 8.2, 8.3, 8.4, 8.6, and `rollup_verification` in 8.5.
- Build: `services/costs.py` (`compute_costs`), `services/verification.py` (`rollup_verification`, `mismatch_reasons`), `apply_usage(tx, run, usage)` in `services/runs.py` implementing the merge rules of 8.1, `add_generations`.
- Tests: `tests/api/test_wp07_costs.py`. Runs and generations are inserted directly through the store.
- Proves: AC-32 to AC-36.

### 14.9 WP-08 Claims and run lifecycle

- Goal: agents can claim work, keep it alive, hand it back; people can block, unblock, cancel and reopen.
- Read: 4.1, 4.2, 4.3, 4.6, 4.7, 4.9, 5.2, 5.5, 11.4, and `select_next_ticket` in 10.3.
- Build: in `services/runs.py`: claim, claim next, heartbeat, usage, release, get, list (all filters except `awaiting`); in `services/tickets.py`: block, unblock, cancel, reopen; `api/runs.py`; `select_next_ticket`, `find_runs`, `run_extras`; `present.py` function for run.
- Tests: `tests/api/test_wp08_claims.py`, `tests/store/test_claim_next.py`.
- Proves: AC-37 to AC-46, and contract tests 6 to 8.

### 14.10 WP-09 Completion, signals and retries

- Goal: the done rule, counted failures and escalation.
- Read: 4.2, 4.4, 5.5, 5.6, 11.4.
- Build: `services/signals.py` (4.4 reference code, check result, verdict), complete and fail in `services/runs.py`, the complete, fail, check-result and verdict routes in `api/runs.py`, the `awaiting` filters of `find_runs`, `next_higher_tier`, present functions for check result and verdict.
- Tests: `tests/api/test_wp09_signals.py`.
- Proves: AC-47 to AC-58.

### 14.11 WP-10 Heartbeat sweeper

- Goal: runs whose harness died are abandoned and their tickets freed.
- Read: 4.5, 4.9.
- Build: `sweep_once` in `clockwork/jobs.py` (reference code), `stale_running_run_ids`.
- Tests: `tests/api/test_wp10_sweeper.py`. The tests move the clock and call `sweep_once` directly.
- Proves: AC-59 to AC-61.

### 14.12 WP-11 Cost verification job

- Goal: generation records are fetched, retried, rolled up and flagged.
- Read: 8.5, 8.6, 8.7, 13.4 (provider keys).
- Build: `clockwork/provider.py` (protocol, `OpenRouterClient`, `FakeProviderClient`), `verify_once` in `jobs.py` (reference code), `lease_pending_generation`, `requeue_failed_generations`, the `POST /runs/{id}/verify` endpoint.
- Tests: `tests/api/test_wp11_verification.py`, `tests/store/test_lease.py`. `OpenRouterClient` is tested against an `httpx.MockTransport`, never the real service.
- Proves: AC-62 to AC-68, and contract test 12.

### 14.13 WP-12 Reports

- Goal: the cost-performance report.
- Read: all of section 9, 5.8.
- Build: `services/reports.py`, `api/reports.py`, `cost_report`.
- Tests: `tests/api/test_wp12_reports.py`, built on the data of 9.6.
- Proves: AC-69 to AC-73.

### 14.14 WP-13 MCP server

- Goal: the eighteen tools.
- Read: all of section 6.
- Build: `clockwork/mcp_server.py`, the mount and lifespan in `main.py`.
- Tests: `tests/api/test_wp13_mcp.py`. The tests start the app on a local port with `uvicorn` in a thread and call tools with the SDK's client.
- Proves: AC-74 to AC-77.

### 14.15 WP-14 Web UI: frame, login, activity, tickets

- Goal: a person can log in and watch.
- Read: 7.1, 7.2, 7.3 (Activity and Tickets), 7.4, 7.5, 11.2.
- Build: `ui/routes.py`, `base.html`, `login.html`, `activity.html`, `tickets.html`, the fragments, `static/app.css`, `static/htmx.min.js` (the file of 7.1, checked against its hash).
- Tests: `tests/api/test_wp14_ui.py`. Tests request pages through `client` and assert on status codes and on text that must appear in the HTML.
- Proves: AC-78 to AC-81.

### 14.16 WP-15 Web UI: ticket detail, costs, administration

- Goal: the remaining pages and every form.
- Read: 7.2, 7.3 (Ticket detail and Costs), 7.4, 9.4.
- Build: the remaining templates of 7.2 and their routes and form handlers.
- Tests: `tests/api/test_wp15_ui.py`.
- Proves: AC-82 to AC-86.

### 14.17 WP-16 Jobs, image and final pass

- Goal: the service runs as a container and passes every acceptance criterion.
- Read: 13.7, 13.8, all of section 15.
- Build: `start_jobs` and its wiring in the lifespan, `Dockerfile`, `README.md` (how to configure, run and test, taken from 13.4, 13.5 and 13.8).
- Tests: `tests/api/test_wp16_jobs.py`; then the whole suite.
- Proves: AC-87 to AC-89, and that AC-01 to AC-86 still pass together.

### 14.18 WP-17 Provider key reconciliation

- Goal: billed spend per OpenRouter key set against recorded run cost (D24).
- Read: 9.7, 8.7, 13.4.
- Build: `KeyUsage` and `fetch_key_usage` in `clockwork/provider.py` (both clients), `PERIODS`, `period_start`, `USAGE_FIELD` and `reconciliation_report` in `services/reports.py`, the route in `api/reports.py`.
- Tests: `tests/api/test_wp17_reconciliation.py`, built on the test data of 9.7; then the whole suite.
- Proves: AC-90 to AC-93.
