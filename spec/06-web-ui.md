## 6. Web UI Views

D9's web UI: a ticket board plus cost-performance dashboards. Each view
states what it loads and what it offers.

- **Board** — loads `GET /projects/{id}/tickets` (all statuses). Tickets
  render as columns by status, including the `in_review` column. Cards
  show number, title, priority, assignee, labels. Filters: assignee, label,
  priority, type. Actions: open a ticket, create a ticket, drag between
  open/in_progress/blocked (the drag calls the matching 4.3 endpoint).
- **Ticket detail** — loads `GET /tickets/{id}`: description, acceptance
  criteria, runs in order (model used, parameters, tokens, cost, latency,
  rounds, state, mismatch flag), check results, verdicts, comments, and the
  event history (2.9). Actions: edit fields, claim/complete/fail/block/
  unblock/reopen, add a comment, record a verdict, set or run the machine
  check.
- **Agents** — loads `GET /agents` plus `GET /agents/{id}/costs` (30-day
  rolling). Actions: create, edit, activate/deactivate.
- **Endpoints** — loads `GET /endpoints`. Actions: create, edit pricing
  (7.1), activate/deactivate.
- **Cost dashboards** — loads `GET /reports/cost` for the chosen grouping
  (8.1) and date range. The one view for both dashboards and reports (D3):
  pick a grouping, a range, and optional project/agent filters; the view
  renders cost, cost per completed ticket, cost per 1M tokens, p50/p95
  latency, pass rate and token volume per group as tables with a bar chart
  for cost.
- **Projects** — loads `GET /projects` and project detail including the
  permission table. Actions: create, archive, edit, manage grants.
- **Users and roles** — loads `GET /users` (admin). Actions: create, edit
  role, deactivate, issue an API token (the token is shown once).
