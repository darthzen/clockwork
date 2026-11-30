# Agentic Ticketing System — Spec

Status: draft for sign-off, v1. It is locked once section 13 is answered. Supersedes notes/draft-v0.1.md where the two differ.
Decisions D1–D10 in DECISIONS.md are fixed; this spec implements them.

## 1. Purpose and Non-Goals
### 1.1 Purpose

A standalone ticket store for work done by AI agents (D1, D2). It answers D10's
three questions: what is being done, whether it is done right, and what it
actually costs per task by model and parameters. Cost-performance reports are
a first-class feature, not a by-product (D10).

The store is a new service. It holds tickets, agents, model endpoints, runs,
machine checks, verdicts, users and roles. It does not decide which agent
works which ticket: a separate dispatcher service lists, claims, completes,
fails and blocks tickets through the API (D1).

### 1.2 Non-Goals

- No dispatch or routing of work (D1).
- No CLI in v1 (D9).
- No implementation in this deliverable; this is the locked spec (D2).
- No CI/CD semantics: a ticket is a unit of agent work, not a build.
- No billing to third parties; cost is measured and reported, not invoiced.
- No full text search or audit-log browser in v1.
- No mobile app; the web UI is responsive but desktop-first.

## 2. Data Model

All tables use TEXT for ids (ULIDs), ISO-8601 UTC TEXT for timestamps,
INTEGER for booleans and counters, REAL for numbers, and TEXT for JSON blobs.
Every table carries `created_by`, `created_at`, `updated_by`, `updated_at`
(D4); they are omitted below for brevity but exist in the schema.

### 2.1 users

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| email | TEXT UNIQUE | login identity |
| display_name | TEXT | |
| password_hash | TEXT | argon2id |
| role | TEXT | global role: owner / admin / member / viewer (10.1) |
| is_active | INTEGER | 1 = can log in |

### 2.2 roles

| column | type | notes |
|---|---|---|
| name | TEXT PK | owner / admin / member / viewer |
| description | TEXT | |

The role set is fixed in v1. users.role and project_permissions.role both
reference this set. Custom roles are out of scope.

### 2.3 project_permissions

| column | type | notes |
|---|---|---|
| project_id | TEXT | FK projects, composite PK |
| user_id | TEXT | FK users, composite PK |
| role | TEXT | owner / admin / member / viewer |

A grant references the same role set as the global role. The rule is
stated once, in 10.3: a grant overrides the global role within that project,
in either direction.

### 2.4 projects

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| key | TEXT UNIQUE | short uppercase prefix, e.g. "GWN" |
| name | TEXT | |
| description | TEXT | optional |
| status | TEXT | active / paused / archived |
| next_ticket_number | INTEGER | starts at 1, see 13.1 |

### 2.5 api_tokens

One credential per principal; an agent is not a user.

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| hash | TEXT UNIQUE | sha256 of the token; the token itself is shown once at issue |
| principal_kind | TEXT | user / agent |
| principal_id | TEXT | FK users or agents, per principal_kind |
| last_used_at | TEXT | |
| revoked_at | TEXT | null while active |

### 2.6 tickets

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| project_id | TEXT | FK projects |
| number | INTEGER | unique within project, human id = key-number, e.g. GWN-001 |
| title | TEXT | |
| description | TEXT | what to do |
| acceptance_criteria | TEXT | how success is judged (D6) |
| status | TEXT | open / in_progress / in_review / blocked / done / failed, see 3.1 |
| priority | TEXT | low / medium / high / urgent |
| assignee_agent_id | TEXT | FK agents, nullable |
| claimant_run_id | TEXT | FK runs, nullable; the run currently working it |
| parent_id | TEXT | FK tickets, nullable; subtasks |
| due_at | TEXT | nullable |
| estimate | REAL | nullable; hours or points, as the project uses |
| blocked_reason | TEXT | optional, set when blocked |
| machine_check_command | TEXT | the check definition lives on the ticket |
| machine_check_runner | TEXT | store / runner, see 13.4 |
| started_at | TEXT | set on claim |
| completed_at | TEXT | set on done or failed |
| metadata | TEXT | JSON object, freeform |

### 2.7 ticket_labels and ticket_dependencies

Join tables instead of JSON arrays, so reports and queries stay portable
SQL.

| ticket_labels: ticket_id (FK, PK part), label (PK part) | | |
| ticket_dependencies: ticket_id (FK, PK part), depends_on_ticket_id (FK, PK part) | | |

### 2.8 ticket_comments

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| ticket_id | TEXT | FK tickets |
| body | TEXT | markdown |

Comments are written by users and agents alike; created_by is the author.

### 2.9 ticket_events

The history the ticket detail view shows (section 6) is this table.

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| ticket_id | TEXT | FK tickets |
| kind | TEXT | created / status / claim / assign / comment / check / verdict / ... |
| detail | TEXT | JSON; the before/after values for a status change, the run id, ... |

### 2.10 agents

An agent is a named worker: a model endpoint plus parameters plus tools
(D4, D5). It is not a process.

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| name | TEXT UNIQUE | e.g. "gwen-front" |
| endpoint_id | TEXT | FK model_endpoints |
| parameters | TEXT | JSON: temperature, top_p, top_k, min_p, max_output_tokens, reasoning_effort, plus any extra keys |
| parameters_hash | TEXT | canonical hash of parameters, see 2.15 |
| tools | TEXT | JSON array of tool names |
| is_active | INTEGER | inactive agents take no new claims |

The agent's credential is the api_tokens row with principal_kind = agent
and principal_id = this id; there is no credential_ref here.

### 2.11 model_endpoints

Where a model is served and what it costs (D7, D8).

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| name | TEXT UNIQUE | e.g. "openrouter", "lab-v100-a" |
| kind | TEXT | cloud / local |
| base_url | TEXT | for local servers |
| provider_api | TEXT | for cloud: the API to fetch generation records from (7.5) |
| pricing | TEXT | JSON, see 7.1 |
| is_active | INTEGER | |

The provider API key is not in this table: it is a service secret, see 7.5.

### 2.12 runs

One row per attempt at a ticket; every attempt is kept (D5).

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| ticket_id | TEXT | FK tickets |
| agent_id | TEXT | FK agents |
| endpoint_id | TEXT | FK model_endpoints |
| state | TEXT | running / succeeded / failed / abandoned, see 3.2 |
| last_heartbeat_at | TEXT | for the abandonment timeout, see section 11 |
| model_requested | TEXT | what the agent asked for |
| model_used_reported | TEXT | the worker's claim of what served the run (D7) |
| model_used_verified | TEXT | from the provider record, when fetched (D7) |
| parameters | TEXT | JSON: every sampling parameter actually used |
| parameters_hash | TEXT | sha256 of the parameters JSON with keys sorted |
| tokens_input | INTEGER | non-cached input tokens |
| tokens_output | INTEGER | |
| tokens_cache_read | INTEGER | 0 when unknown |
| cost_reported_usd | REAL | the worker's figure, or the store's computation from it (D7) |
| cost_verified_usd | REAL | from the provider record, when fetched (D7) |
| provider_generation_id | TEXT | the record to fetch and re-fetch (D7) |
| verification_state | TEXT | pending / verified / failed / not_applicable |
| verified_at | TEXT | when the provider record was last fetched |
| mismatch | INTEGER | 1 when reported and verified disagree, rule in 7.3 (D7) |
| latency_ms | INTEGER | wall-clock duration of the run |
| inference_time_s | REAL | measured GPU time for local runs (D8) |
| throughput_tps | REAL | (tokens_input + tokens_output) / inference_time_s |
| shadow_cost_per_mtok | REAL | D8 shadow price, formula in 7.1 |
| rounds | INTEGER | agent SDK rounds |
| error | TEXT | optional |
| success_claimed | INTEGER | the worker's own claim (D6) |
| started_at | TEXT | |
| finished_at | TEXT | |

### 2.13 check_results

The check definition lives on the ticket (2.6); each run's result is its own
row, so all attempts stay on record (D6).

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| run_id | TEXT | FK runs, unique (one result per run) |
| exit_code | INTEGER | |
| output_tail | TEXT | last ~2 KB of stdout/stderr |
| reported_by | TEXT | the store, or a runner id (13.4) |

### 2.14 verdicts

An independent verdict from a verifier that is not the worker (D6).

| column | type | notes |
|---|---|---|
| id | TEXT PK | ULID |
| run_id | TEXT | FK runs |
| verifier_kind | TEXT | agent / jev / user |
| verifier_id | TEXT | agent id, "jev", or user id, per verifier_kind |
| pass | INTEGER | 1 / 0 |
| score | REAL | 0–100 against the ticket's acceptance criteria |
| notes | TEXT | optional |

created_at (carried by every table) is the ordering field: verdicts are
shown in created_at order. The worker's own claim
(runs.success_claimed) is stored but never sufficient by itself (D6).

### 2.15 Parameter hash rule

`parameters_hash` is sha256 of the parameters JSON serialized with keys
sorted and whitespace removed. Reports group on the hash (8.1); the
human-readable parameters stay in the JSON column for display. Agents carry
the same hash for their default parameter set.
## 3. State Machines

### 3.1 Ticket states

```
  (none) ──create──> open
  open ──claim──> in_progress
  in_progress ──block──> blocked
  in_progress ──run succeeds──> in_review
  in_progress ──run fails──> failed
  blocked ──unblock (claim released)──> open
  in_review ──check + verdict pass──> done
  in_review ──check or verdict fail──> failed
  done ──reopen (claim released)──> open
  failed ──reopen (claim released)──> open
```

- `open` — created, not claimed.
- `in_progress` — claimed; exactly one run is the claimant
  (tickets.claimant_run_id).
- `in_review` — the claimed run finished successfully and the ticket is
  waiting on its machine check and/or verdict. The claim is kept; the
  ticket is visible as waiting work on the board.
- `blocked` — work paused for a stated reason. The claim is kept; the
  ticket stays assigned to the same run.
- `done` — the acceptance path passed: see the done rule below.
- `failed` — the run failed, a check or verdict failed, or the dispatcher
  marked it failed.

Done rule: a ticket with no machine check and no verifier moves to
done on a successful run. With a machine check, the check must pass. With a
verdict (human or Jev), the verdict must pass. When both exist, both must
pass.

Blocked rule: `block` pauses the ticket and keeps the claim;
`unblock` returns it to `open` and releases the claim (the run is marked
abandoned). `reopen` applies to done and failed only, and releases the
claim.

Transitions are enforced by the API; a direct status write is only allowed
from a human with the project's admin role or above, and the API records the
actor (D4). Every transition appends a ticket_events row (2.9).

### 3.2 Run states

```
  create ──> running ──> succeeded
                │
                ├──> failed
                └──> abandoned
```

- `running` — claimed, work in flight; last_heartbeat_at is refreshed by
  heartbeats, see section 11.
- `succeeded` — the worker reports completion; its claim is recorded, not
  trusted (D6).
- `failed` — the worker reports an error.
- `abandoned` — the run was interrupted without a report: a heartbeat
  timeout, an unblock, or a reopen.

A run is linked to a ticket for its whole life: every attempt at a ticket is
a separate run row (D5).
## 4. REST API

Base path `/api/v1`. JSON bodies. Auth per section 10. Errors are
`{ "error": { "code": string, "message": string } }` with the right HTTP
status. List endpoints accept `?cursor=` and `?limit=` (default 50) and
return `{ "items": [...], "next_cursor": string|null }`.

Roles below are the effective role on the project (10.3); `—` means any
authenticated principal.

### 4.1 Projects

| endpoint | request | response | status | role |
|---|---|---|---|---|
| GET /projects | `?status=` | project list | 200 | — |
| POST /projects | `{key, name, description?}` | project | 201; 409 key taken | admin+ |
| GET /projects/{id} | — | project | 200; 404 | — |
| PATCH /projects/{id} | `{status?, description?}` | project | 200; 404 | admin+ |
| DELETE /projects/{id} | — | `{status: "archived"}` | 200; 404 | admin+ |
| GET /projects/{id}/permissions | — | grant list | 200 | admin+ |
| PUT /projects/{id}/permissions/{userId} | `{role}` | grant | 200; 404 | admin+ |

### 4.2 Tickets

| endpoint | request | response | status | role |
|---|---|---|---|---|
| GET /projects/{id}/tickets | `?status=&assignee=&label=&priority=&type=` | ticket list (number, title, status, priority, assignee, labels) | 200 | — |
| POST /projects/{id}/tickets | `{title, description, acceptance_criteria?, priority?, type?, parent_id?, due_at?, estimate?, labels?, depends_on?, metadata?}` | ticket with number | 201; 404 | member+ |
| GET /tickets/{id} | — | ticket + runs + check_results + verdicts + comments + events | 200; 404 | — |
| PATCH /tickets/{id} | any of: title, description, acceptance_criteria, priority, labels, type, parent_id, due_at, estimate, depends_on, metadata, assignee_agent_id | ticket | 200; 404 | member+ |
| DELETE /tickets/{id} | — | `{deleted: true}` | 200; 404 | admin+ |
| POST /tickets/{id}/comments | `{body}` | comment | 201; 404 | — |
| GET /tickets/{id}/events | — | event list, created_at order | 200 | — |

### 4.3 Dispatch endpoints (D1)

| endpoint | request | response | status | role |
|---|---|---|---|---|
| POST /tickets/{id}/claim | `{agent_id}` | `{ticket, run}` | 201; 404; 409 already claimed; 422 ticket not open | agent token of that agent |
| POST /runs/{id}/heartbeat | `{}` | `{ok: true}` | 200; 404; 409 run not running | agent token of the run's agent |
| POST /runs/{id}/complete | run payload, 7.2 | `{run, ticket}` | 200; 404; 409 run not running | agent token of the run's agent |
| POST /runs/{id}/fail | `{error}` | `{run, ticket}` | 200; 404; 409 | agent token of the run's agent |
| POST /tickets/{id}/block | `{reason}` | ticket | 200; 404; 409 not in_progress | agent token or member+ |
| POST /tickets/{id}/unblock | `{}` | ticket | 200; 404; 409 not blocked | agent token or member+ |
| POST /tickets/{id}/reopen | `{}` | ticket | 200; 404; 409 not done/failed | member+ |

`complete` stores the payload, computes cost (7.1), marks the run
succeeded, then applies the done rule (3.1): done when satisfied, otherwise
the ticket moves to `in_review`.

### 4.4 Agents and endpoints

| endpoint | request | response | status | role |
|---|---|---|---|---|
| GET /agents | — | agent list | 200 | — |
| POST /agents | `{name, endpoint_id, parameters, tools?}` | agent with parameters_hash | 201; 409 name taken | admin+ |
| GET /agents/{id} | — | agent | 200; 404 | — |
| PATCH /agents/{id} | any of: endpoint_id, parameters, tools, is_active | agent | 200; 404 | admin+ |
| DELETE /agents/{id} | — | `{deleted: true}` | 200; 404; 409 has open claims | admin+ |
| GET /endpoints | — | endpoint list | 200 | — |
| POST /endpoints | `{name, kind, base_url?, provider_api?, pricing}` | endpoint | 201; 409 | admin+ |
| GET /endpoints/{id} | — | endpoint | 200; 404 | — |
| PATCH /endpoints/{id} | any field | endpoint | 200; 404 | admin+ |
| DELETE /endpoints/{id} | — | `{deleted: true}` | 200; 404; 409 in use | admin+ |

### 4.5 Checks and verdicts

| endpoint | request | response | status | role |
|---|---|---|---|---|
| PUT /tickets/{id}/machine-check | `{command, runner}` | ticket | 200; 404 | member+ |
| POST /check-results | `{run_id, exit_code, output_tail, reported_by}` | check_result | 201; 404; 409 run already has a result | agent token (runner) or member+ (store) |
| POST /runs/{id}/verdicts | `{verifier_kind, verifier_id, pass, score, notes?}` | verdict | 201; 404; 409 verifier is the run's agent (D6) | verifier's token or member+ |

### 4.6 Reports

| endpoint | request | response | status | role |
|---|---|---|---|---|
| GET /reports/cost | `?group_by=&from=&to=&project=&agent=` | report rows, 8.1 | 200 | — |
| GET /projects/{id}/costs | `?from=&to=` | project totals | 200; 404 | — |
| GET /agents/{id}/costs | `?from=&to=` | agent totals | 200; 404 | — |

### 4.7 Users and auth

| endpoint | request | response | status | role |
|---|---|---|---|---|
| GET /users | — | user list (no hashes) | 200 | admin+ |
| POST /users | `{email, display_name, password, role}` | user (no hash) | 201; 409 email taken | admin+ |
| PATCH /users/{id} | any of: display_name, role, is_active, password | user | 200; 404 | admin+ or self (role/is_active: admin+ only) |
| POST /auth/login | `{email, password}` | `{token, user}` | 200; 401 | — |
| POST /auth/logout | — | `{ok: true}` | 200 | — |
| POST /auth/token | `{principal_kind, principal_id}` | `{token}` shown once | 201; 404 | admin+ |
## 5. MCP Tools

The MCP server exposes the same operations as tools so agents can work
tickets without REST boilerplate. Each tool's arguments are the REST
request fields of the endpoint it maps to, plus the path parameters.
Responses are the REST response bodies.

| tool | arguments | maps to |
|---|---|---|
| list_projects | status? | GET /projects |
| create_project | key, name, description? | POST /projects |
| list_tickets | project_id, status?, assignee?, label?, priority?, type? | GET /projects/{id}/tickets |
| get_ticket | ticket_id | GET /tickets/{id} |
| create_ticket | project_id, title, description, acceptance_criteria?, priority?, type?, parent_id?, due_at?, estimate?, labels?, depends_on?, metadata? | POST /projects/{id}/tickets |
| update_ticket | ticket_id, (any of the PATCH fields) | PATCH /tickets/{id} |
| add_comment | ticket_id, body | POST /tickets/{id}/comments |
| claim_ticket | ticket_id, agent_id | POST /tickets/{id}/claim |
| run_heartbeat | run_id | POST /runs/{id}/heartbeat |
| complete_run | run_id, (the 7.2 payload) | POST /runs/{id}/complete |
| fail_run | run_id, error | POST /runs/{id}/fail |
| block_ticket | ticket_id, reason | POST /tickets/{id}/block |
| unblock_ticket | ticket_id | POST /tickets/{id}/unblock |
| reopen_ticket | ticket_id | POST /tickets/{id}/reopen |
| set_machine_check | ticket_id, command, runner | PUT /tickets/{id}/machine-check |
| record_check_result | run_id, exit_code, output_tail, reported_by | POST /check-results |
| record_verdict | run_id, verifier_kind, verifier_id, pass, score, notes? | POST /runs/{id}/verdicts |
| get_cost_report | group_by, from?, to?, project?, agent? | GET /reports/cost |

The MCP server authenticates each session with the calling agent's own
credential (D4), so every record carries the acting agent. A tool call
made with a user session acts as that user.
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
## 7. Cost Computation

### 7.1 Pricing config and formulas

model_endpoints.pricing is JSON, shaped by kind (D7, D8):

Cloud endpoint:
```json
{ "input_per_mtok": 0.50, "output_per_mtok": 1.50, "cache_read_per_mtok": 0.05 }
```
cost = (tokens_input / 1e6) * input_per_mtok
     + (tokens_output / 1e6) * output_per_mtok
     + (tokens_cache_read / 1e6) * cache_read_per_mtok

tokens_input counts non-cached input only, so cache reads are
billed once, at their own rate.

Local endpoint:
```json
{ "per_gpu_hour_usd": 0.35, "gpu_count": 1 }
```
cost = (inference_time_s / 3600) * per_gpu_hour_usd * gpu_count

D8's shadow price, stored alongside for local runs so local and cloud runs
compare on the same axis:
```
throughput_tps = (tokens_input + tokens_output) / inference_time_s
shadow_cost_per_mtok = cost / ((tokens_input + tokens_output) / 1e6)
```
That is, the shadow price is the run's cost spread over the tokens the
run actually moved, measured over the run's inference time.

The reported cost (from the agent) is kept; for cloud runs the store then
fetches the provider's generation record (D7) and stores the verified cost
too, flagging any mismatch. For local runs there is no provider record:
verification_state is `not_applicable`, the cost is derived from measured
inference time, and cost_verified_usd is left null.

**Which cost the reports use:** verified when verification_state is
verified, otherwise reported. Mismatched runs are counted per group.

### 7.2 Reported run payloads

`POST /runs/{id}/complete` accepts one of two shapes, by endpoint kind.

Cloud:
```json
{
  "model_requested": "auto",
  "model_used": "qwen3.8-27b-uncensored",
  "parameters": { "temperature": 0.8, "top_k": 40, "min_p": 0.05 },
  "tokens": { "input": 12500, "output": 3200, "cache_read": 8000 },
  "latency_ms": 2750,
  "rounds": 4,
  "provider_generation_id": "gen_01J9ZK...",
  "cost_reported_usd": 0.01145,
  "success_claimed": true
}
```

Local:
```json
{
  "model_requested": "qwen3.8-27b-uncensored",
  "model_used": "qwen3.8-27b-uncensored",
  "parameters": { "temperature": 0.8, "top_k": 40, "min_p": 0.05 },
  "tokens": { "input": 12500, "output": 3200, "cache_read": 0 },
  "latency_ms": 90000,
  "inference_time_s": 90,
  "rounds": 4,
  "success_claimed": true
}
```
The local shape has no provider_generation_id and no cost_reported_usd:
the store computes both cost and shadow price from inference_time_s (D8).
Each payload matches its worked example below.

### 7.3 Worked example — cloud run

Endpoint "openrouter": input $0.50/1M, output $1.50/1M, cache read
$0.05/1M. Reported usage: 12,500 input, 3,200 output, 8,000 cache-read.

```
cost = 12500/1e6 * 0.50 + 3200/1e6 * 1.50 + 8000/1e6 * 0.05
     = 0.00625 + 0.0048 + 0.0004
     = $0.01145
```

The store then fetches the OpenRouter generation record (D7). It reports the
real model behind auto-routing and a billed cost of $0.01161. Both values are
stored. |0.01145 − 0.01161| / 0.01161 = 1.40%, which is below the 5%
threshold, so the run is **not** flagged: mismatch stays 0 and
verification_state is verified.

Mismatch flag rule: mismatch = 1 when the model_used in the provider record
differs from the agent's model_used, or |reported − verified| exceeds 5% of
the verified cost. A mismatched run still counts as verified: reports use
the verified cost and count the run in its group's mismatch total.

### 7.4 Worked example — local run

Endpoint "lab-v100-a": $0.35 per GPU-hour, 1 GPU. Run used 90 seconds of
measured inference time and moved 15,700 tokens (12,500 input + 3,200
output).

```
cost     = (90 / 3600) * 0.35 * 1 = $0.00875
shadow   = 0.00875 / (15700 / 1e6) = $0.557 per 1M tokens
```

The run stores cost_reported_usd = 0.00875 (the store computes it from the
measured inference time; there is no provider record for local runs) and
shadow_cost_per_mtok = 0.557, so
it lines up next to cloud runs on a $/1M-token chart (D8).

### 7.5 Verification mechanics (cloud runs)

When: the fetch happens when the agent posts the completion payload
(7.2). The store looks up the provider record with
provider_generation_id via the endpoint's provider_api (2.11).

Retry: up to 5 attempts over roughly 10 minutes (first attempt immediate,
then backoff). The run keeps its completed state throughout; only
verification_state moves.

Outcomes:
- Record found: store the provider's model and cost. If they disagree with
  the payload, mismatch = 1 per the 7.3 rule. Either way
  verification_state = verified, verified_at set.
- No record after the retries: verification_state = failed with a note
  "provider record not found" (or the provider's error). The run keeps its
  reported cost, which reports then use.

Where the provider API key lives: it is a service secret per endpoint,
held by the store process (config or secret store), not a column in the
database (2.11).
## 8. Cost-Performance Reports

The reports answer D10: what it costs per task, by model and parameters,
and how that trades against latency and correctness.

### 8.1 The questions and their groupings

`GET /reports/cost` takes `group_by` (one or more, in order) and a date
range. Each report row shows: cost, cost per completed ticket, cost per 1M
tokens, p50/p95 latency, pass rate (machine-check and verdict), and token
volume.

| question | group_by |
|---|---|
| Which model is the best cost-performance? | model_used |
| Which parameter settings pay off? | model_used, parameters_hash (2.15) |
| Which agent burns the most per ticket? | agent |
| Where does each project's money go? | project, agent |
| Which kinds of work are expensive? | ticket_type, model_used |
| Local vs cloud at the same job? | endpoint_kind, ticket_type |
| Trend over time? | date (day), model_used |

Rows that mix reported and verified costs show the verified column when
available (D7); mismatches are counted per group.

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

## 10. Authentication and Authorization

Multi-user in v1 (D4).

### 10.1 Humans

Login is email + password (argon2id hash). Sessions are bearer tokens
valid for 7 days. The global role (users.role, 2.1) sets what a user can
do across projects: owner (everything, including users and endpoints),
admin (manage projects and grants), member (create and edit tickets in
their projects), viewer (read).

### 10.2 Agents

Each agent authenticates with its own credential (D4): an api_tokens row
with principal_kind = agent and principal id = the agent (2.5), issued by
`POST /auth/token`. A run made with that token is attributed to the agent;
every record carries created_by and the acting principal (D4). Users
authenticate the same way, via api_tokens rows with principal_kind = user.

### 10.3 Per-project permissions

The grant rule, stated once here: a project grant overrides the global
role within the project, in either direction. A user who is viewer
globally may hold an admin grant on one project; a user who is admin
globally may hold a viewer grant on another. The effective role is the
project grant if one exists, else the global role. Project owners
(created_by) always have full rights.
## 11. Dispatcher Contract

The dispatcher is outside this service (D1). Its contract:

1. List work: `GET /projects/{id}/tickets?status=open&assignee={agent}`.
   Polling is the v1 mechanism; see 13.3 on webhooks.
2. Claim: `POST /tickets/{id}/claim` with its agent. A 409 means another
   dispatcher won the race; move on.
3. Run the agent, sending heartbeats at least every 30 seconds. A run with
   no heartbeat for 2 minutes is marked abandoned (3.2).
4. Finish: `POST /runs/{id}/complete` with the reported payload (7.2), or
   `POST /runs/{id}/fail` with the error.
5. Block: `POST /tickets/{id}/block` with a reason when the ticket needs a
   human or another ticket first.

The store does not care how the agent runs (D1): it records what happened.

## 12. v1 Acceptance Criteria

Each item is testable against a running v1.

1. A user logs in with email and password and gets a session token.
2. An owner creates a project and a second user with no grant sees it as
   viewer only; a member grant lets the second user create tickets.
3. Creating tickets in a project numbers them GWN-001, GWN-002, ... within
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
## 13. Needs Rick's Sign-Off

The four items DECISIONS.md leaves undecided, plus my own doubts. Each has
my proposed answer.

### 13.1 Ticket numbering: per-project or global?
Proposed: per-project sequential (GWN-001). It matches how tickets are read
out loud and keeps each project's history independent. Cost: the same number
can exist in two projects, so the human id is always key-number.

### 13.2 Enforce depends_on or just record it?
Proposed: record only in v1. Enforcement means the store blocks a
completion on an unfinished dependency, which couples the store to work it
does not own (D1). The dispatcher can check before claiming.

### 13.3 Polling or webhooks for dispatchers?
Proposed: polling in v1, with the claim endpoint's 409 making races safe.
Webhooks add a delivery-retry problem for one subscriber class; add them
when a second dispatcher exists.

### 13.4 Who runs machine checks: the store or a runner?
Proposed: a runner reports the result. The check command often needs the
agent's working tree and secrets; the store should not hold those. The store
stores the command, the exit code and the output tail (2.9).

### 13.5 Mismatch threshold (my doubt)
Proposed: flag when reported and verified cost differ by more than 5%, or
when the model differs at all. One threshold keeps the flag meaningful
without a per-endpoint config.

### 13.6 Heartbeat timeout (my doubt)
Proposed: 2 minutes of silence marks a run abandoned, heartbeat cadence 30
seconds. Long enough for a slow tool call, short enough that a dead process
does not hold a ticket.
