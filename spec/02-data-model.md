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
| key | TEXT UNIQUE | short uppercase prefix, e.g. "PRJ" |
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
| number | INTEGER | unique within project, human id = key-number, e.g. PRJ-001 |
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
| name | TEXT UNIQUE | e.g. "front-agent" |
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
| name | TEXT UNIQUE | e.g. "openrouter", "local-gpu-a" |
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
