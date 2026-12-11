## 7. Web UI Views

The web UI lets a person see what is going on and manage tickets (D9). It
has ticket views and cost-performance dashboards. People do not work tickets
through it: there is no claim, complete, fail, heartbeat or usage control
anywhere in the UI.

### 7.1 Rules

- Pages are rendered on the server with Jinja2 templates in `clockwork/ui/templates/`. There is no JavaScript build step and no single-page app (D17).
- UI routes live under `/ui` and call the same service functions as the REST API (13.3). They never call the REST API over HTTP.
- Every state-changing control is an HTML `<form method="post">`. The handler calls one service function and answers with a 303 redirect back to the page the form was on.
- When the service raises an `ApiError`, the handler redirects to the same page with `?error=` set to the error message. The base template shows that text in a banner.
- htmx is used for one thing only: refreshing a page fragment on a timer (7.5). The file `clockwork/ui/static/htmx.min.js` is vendored; the page loads no script from another host.
- One hand-written stylesheet, `clockwork/ui/static/app.css`. No CSS framework.
- Authentication is the session cookie of 11.2. A request without a valid session is redirected to `/ui/login`.
- A control the current user's role does not allow is not rendered. The service layer enforces the permission regardless (11.4).
- Timestamps are shown in UTC as `YYYY-MM-DD HH:MM`. Money is shown as dollars with 4 decimal places. A ticket is always shown by its ref.

The vendored htmx file:

```
version: 2.0.11
source:  https://cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js
sha384:  2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg
```

### 7.2 Pages

Every page extends `base.html`, which renders the navigation bar (Activity,
Tickets, Costs, Agents, Endpoints, Projects, Users, Tokens, Log out), the
error banner and the page body. "Users" is shown to global admins and owners
only.

| route | template | who | shows |
|---|---|---|---|
| `GET /ui/login` | `login.html` | public | email and password form |
| `GET /ui/` | none | any user | redirect to `/ui/activity` |
| `GET /ui/activity` | `activity.html` | any user | what is happening now (7.3) |
| `GET /ui/tickets` | `tickets.html` | any user | filterable ticket list, table or board layout (7.3) |
| `GET /ui/layout` | redirect | any user | sets the tickets layout cookie, returns to `back` (7.3) |
| `GET /ui/tickets/new` | `ticket_form.html` | member+ in the chosen project | form with every field of the ticket body in 5.4 |
| `GET /ui/tickets/{ref}` | `ticket_detail.html` | viewer+ | one ticket with its full history (7.3) |
| `GET /ui/tickets/{ref}/edit` | `ticket_form.html` | member+ | the same form, pre-filled |
| `GET /ui/costs` | `costs.html` | any user | cost-performance dashboard (7.3) |
| `GET /ui/agents` | `agents.html` | any user | agent table: name, role, tier, endpoint, model, active, 30-day cost, 30-day pass rate |
| `GET /ui/agents/{name}` | `agent_detail.html` | any user; forms for global admin+ | agent fields, edit form, its tokens with create and revoke |
| `GET /ui/endpoints` | `endpoints.html` | any user | endpoint table: name, kind, provider api, GPU rate, active |
| `GET /ui/endpoints/{name}` | `endpoint_detail.html` | any user; forms for global admin+ | endpoint fields, edit form, price table with add and delete |
| `GET /ui/projects` | `projects.html` | any user | visible projects: key, name, status, open and in-progress counts |
| `GET /ui/projects/{key}` | `project_detail.html` | viewer+; forms for admin+ | project fields, policy defaults, edit form, permission table with add, change and remove |
| `GET /ui/users` | `users.html` | global admin+ | user table with create form, role select, activate and deactivate |
| `GET /ui/tokens` | `tokens.html` | any user | the user's own API tokens with create and revoke |

A newly created token is shown once, on the page returned by the create
form, with the text "Copy this token now. It cannot be shown again."

### 7.3 The main views

**Activity** answers "what is going on right now". Four blocks, top to bottom:

| block | rows | columns |
|---|---|---|
| Needs you | every ticket waiting on a person (D28, D29), in groups: **Verdict** (an `in_review` run awaiting a verdict whose grade, the run's `confidence`, is at or below its type's `ai_review` threshold, whose type has no AI reviewer, that reported no grade, or that an AI reviewer handed off), **Timed out or failed** (`needs_human`), **Blocked** (`blocked`); an empty group is not shown. Counts cover every such ticket, not one page. Within a group, rows are split by ticket type, smallest type first; each type shows its 25 oldest rows and links to the Tickets list for the rest | ref, title, type, why it came to you (e.g. "Grade 65 ≤ 75; autoapprove passes only above 75", "No AI reviewer for render", "Handed to you by autoapprove: …"), since |
| AI review | what waits on an AI reviewer or a machine: **AI reviewer** (graded above the threshold, no verdict yet), **Machine check** (awaiting a check result); same layout | ref, title, type, detail ("Grade 82 > 75; waiting on autoapprove"; "then a verdict"), since |
| Running | every run in state `running` in visible projects, oldest first | ticket ref and title, agent, model, started, seconds since last heartbeat, tokens so far, cost so far |
| Recent events | the 50 newest events | time, ticket ref, kind, actor, one-line summary of `detail` |

The nav's Activity link carries the Needs you count (not AI review) on every page when it is above zero.

A heartbeat age above 60 seconds is highlighted.

**Tickets** is a filterable list. Filters (a GET form): project, status,
type, priority, label, assignee, ready. Two layouts over the same data.
The layout is a view preference, not a filter: a Table/Board toggle beside
the page title (`GET /ui/layout?to=…&back=…`) stores it in the `cwk_layout`
cookie and returns to the same filtered list, and changing filters keeps it.
An explicit `?layout=` still wins and is remembered. `back` must be a
`/ui/tickets` URL; anything else returns to `/ui/tickets`.

- `table` (default): one row per ticket with ref, title, type, status, priority, tier (`min_tier`), attempts (`attempt_count` of `max_attempts`), assignee, labels, updated. 50 rows per page with a "next page" link carrying the cursor.
- `board`: one column per ticket status in the order of 2.9, each listing its tickets as cards with ref, title, priority and assignee. The board is read-only; cards cannot be dragged (D9). It shows at most 200 tickets and says so when more exist.

**Ticket detail** shows, top to bottom:

1. header: ref, title, status, type, priority, tier, attempts, timeouts, assignee, labels, parent, dependencies with their statuses, due date;
2. description and acceptance criteria;
3. machine check command and whether a verdict is required;
4. runs, oldest first, one panel each: agent, state, result, model used, parameters, tokens (input, output, cache read), cost with its source (verified, reported or computed), mismatch flag and reasons, verification state, latency, rounds, confidence, result summary, artifacts as links, error, check result (exit code, passed, output tail), verdict (passed, score, notes, verifier);
5. comments, oldest first, with an "add comment" form;
6. event history, newest first.

Action forms on this page, each shown only in the statuses where 4.2 allows
the action, and only to member+:

| form | fields | service call |
|---|---|---|
| Edit | link to the edit page | ticket update |
| Block | reason | block |
| Unblock | none | unblock |
| Cancel | none | cancel |
| Reopen | none | reopen |
| Release run | reason | release, on the running run |
| Record verdict | passed (yes or no), notes; the score shown is the run's confidence and is not typed (D26) | verdict, on the claimant run while `in_review` |
| Record check result | exit code, output tail | check result, on the claimant run while `in_review` and a check is defined |
| Add comment | body | comment |

**Costs** is the dashboard for D10. A GET form picks: group by (one to three
of the dimensions in 9.1), date range (default the last 30 days), and the
optional filters of 9.1. The page calls the report service once and shows:

- a table with one row per group and one column per metric of 9.2;
- a horizontal bar per row for `cost_usd`, drawn as a `<div>` whose CSS width is the row's cost divided by the largest cost, as a percentage;
- the totals row from the report.

Seven preset links sit above the form, one per question in 9.4.

### 7.4 Form routes

Every form posts to a route under `/ui` that mirrors the REST action, for
example `POST /ui/tickets/{ref}/block`. The handler:

1. reads the form fields and builds the same arguments the REST handler builds;
2. calls the service function with the session's principal;
3. redirects with status 303 to the page named in the form's hidden `next` field, which must start with `/ui/`; otherwise to `/ui/activity`.

`POST /ui/login` checks the credentials, creates a session token, sets the
cookie (11.2) and redirects to `/ui/activity`. On failure it re-renders the
login page with the message "Wrong email or password." `POST /ui/logout`
revokes the session token, clears the cookie and redirects to `/ui/login`.

### 7.5 Refresh

Three fragments refresh themselves, so a person watching sees agents move
without reloading:

| page | fragment route | refreshed element | interval |
|---|---|---|---|
| Activity | `GET /ui/fragments/activity` | the four blocks | 10 seconds |
| Tickets | `GET /ui/fragments/tickets` with the page's query string | the table or board | 30 seconds |
| Ticket detail | `GET /ui/fragments/tickets/{ref}` | header, runs and events; not the forms | 10 seconds |

Reference markup for a refreshing element:

```html
<div id="activity" hx-get="/ui/fragments/activity" hx-trigger="every 10s" hx-swap="innerHTML">
  {% include "fragments/activity.html" %}
</div>
```

Each fragment route renders the same partial template the full page
includes, so a fragment and its first render can never differ. Forms sit
outside refreshed elements, so typing is never interrupted.
