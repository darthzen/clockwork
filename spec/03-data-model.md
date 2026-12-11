## 3. Data Model

PostgreSQL is the only database in v1 (D3). The CREATE and ALTER blocks in 3.2
through 3.12, concatenated in order, are the file
`clockwork/store/migrations/0001_init.sql`.

### 3.1 Rules for all tables

- Types: `text` for ids and strings, `timestamptz` for time, `boolean`, `integer` or `bigint` for counts, `double precision` for money and rates, `jsonb` for JSON.
- Enumerations are `text` columns with CHECK constraints, never PostgreSQL enum types.
- Every table ends with the four audit columns of 2.6 (D4).
- Nothing is ever deleted except rows of `project_permissions`, `model_prices`, `ticket_labels` and `ticket_dependencies`.
- Foreign keys have no ON DELETE action; the default (reject) is intended.

### 3.2 users

```sql
CREATE TABLE users (
    id            text PRIMARY KEY,
    email         text NOT NULL UNIQUE,
    display_name  text NOT NULL,
    password_hash text NOT NULL,
    role          text NOT NULL CHECK (role IN ('none','viewer','member','admin','owner')),
    is_active     boolean NOT NULL DEFAULT true,
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL,
    updated_by    text NOT NULL,
    updated_at    timestamptz NOT NULL
);
```

- `email` is stored lowercased and is the login identity.
- `password_hash` is an argon2id hash (11.1). It never appears in any response.
- `role` is the global role (11.3).
- `is_active = false` blocks login and makes every token of the user invalid.

### 3.3 projects and project_permissions

```sql
CREATE TABLE projects (
    id                       text PRIMARY KEY,
    key                      text NOT NULL UNIQUE CHECK (key ~ '^[A-Z][A-Z0-9]{1,9}$'),
    name                     text NOT NULL,
    description              text NOT NULL DEFAULT '',
    status                   text NOT NULL DEFAULT 'active'
                             CHECK (status IN ('active','paused','archived')),
    next_ticket_number       integer NOT NULL DEFAULT 1,
    default_requires_verdict boolean NOT NULL DEFAULT true,
    -- record_only_types jsonb NOT NULL DEFAULT '[]' is added by migration 0003 (D27), as the last column
    -- ai_review jsonb NOT NULL DEFAULT '{}' is added by migration 0004 (D29), after it; runs gain
    -- handoff_reason text, handed_off_by text, handed_off_at timestamptz (0004) after confidence
    default_min_tier         integer NOT NULL DEFAULT 2 CHECK (default_min_tier BETWEEN 1 AND 4),
    default_max_attempts     integer NOT NULL DEFAULT 5 CHECK (default_max_attempts BETWEEN 1 AND 20),
    created_by               text NOT NULL,
    created_at               timestamptz NOT NULL,
    updated_by               text NOT NULL,
    updated_at               timestamptz NOT NULL
);

CREATE TABLE project_permissions (
    project_id text NOT NULL REFERENCES projects(id),
    user_id    text NOT NULL REFERENCES users(id),
    role       text NOT NULL CHECK (role IN ('none','viewer','member','admin','owner')),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, user_id)
);
CREATE INDEX project_permissions_user_idx ON project_permissions (user_id);
```

- `key` never changes after creation.
- `next_ticket_number` is the number the next ticket receives (4.8).
- The three `default_` columns are the project's verification and retry policy. New tickets copy them unless the creator overrides them (D12, D14).
- A `project_permissions` row is a grant. It replaces the user's global role inside that project (11.3).

### 3.4 model_endpoints and model_prices

Where a model is served and what it costs (D7, D8).

```sql
CREATE TABLE model_endpoints (
    id               text PRIMARY KEY,
    name             text NOT NULL UNIQUE,
    kind             text NOT NULL CHECK (kind IN ('cloud','local')),
    base_url         text,
    provider_api     text NOT NULL DEFAULT 'none' CHECK (provider_api IN ('none','openrouter')),
    per_gpu_hour_usd double precision CHECK (per_gpu_hour_usd >= 0),
    gpu_count        integer NOT NULL DEFAULT 1 CHECK (gpu_count >= 1),
    is_active        boolean NOT NULL DEFAULT true,
    created_by       text NOT NULL,
    created_at       timestamptz NOT NULL,
    updated_by       text NOT NULL,
    updated_at       timestamptz NOT NULL,
    CHECK (kind = 'cloud' OR provider_api = 'none'),
    CHECK (kind = 'cloud' OR per_gpu_hour_usd IS NOT NULL)
);

CREATE TABLE model_prices (
    id                  text PRIMARY KEY,
    endpoint_id         text NOT NULL REFERENCES model_endpoints(id),
    model               text NOT NULL,
    input_per_mtok      double precision NOT NULL CHECK (input_per_mtok >= 0),
    output_per_mtok     double precision NOT NULL CHECK (output_per_mtok >= 0),
    cache_read_per_mtok double precision NOT NULL DEFAULT 0 CHECK (cache_read_per_mtok >= 0),
    created_by          text NOT NULL,
    created_at          timestamptz NOT NULL,
    updated_by          text NOT NULL,
    updated_at          timestamptz NOT NULL,
    UNIQUE (endpoint_id, model)
);
```

- `kind` never changes after creation.
- `provider_api = 'openrouter'` turns on cost verification for the endpoint's runs (8.5). `none` means no provider record can be fetched.
- `per_gpu_hour_usd` and `gpu_count` price a local endpoint (8.2). They are ignored for cloud endpoints.
- Prices are per endpoint and model, because one cloud endpoint serves many models. `model` is the exact string the provider reports. A model with no price row has no computed cost (8.2).
- Provider API keys are not stored in the database (13.4).

### 3.5 agents

An agent is a named identity with its own credential (D4). It is not a process.

```sql
CREATE TABLE agents (
    id              text PRIMARY KEY,
    name            text NOT NULL UNIQUE,
    role            text NOT NULL DEFAULT 'worker' CHECK (role IN ('worker','verifier','runner')),
    endpoint_id     text REFERENCES model_endpoints(id),
    model           text,
    parameters      jsonb NOT NULL DEFAULT '{}',
    parameters_hash text NOT NULL,
    tools           jsonb NOT NULL DEFAULT '[]',
    tier            integer NOT NULL DEFAULT 2 CHECK (tier BETWEEN 1 AND 4),
    is_active       boolean NOT NULL DEFAULT true,
    created_by      text NOT NULL,
    created_at      timestamptz NOT NULL,
    updated_by      text NOT NULL,
    updated_at      timestamptz NOT NULL,
    CHECK (role <> 'worker' OR (endpoint_id IS NOT NULL AND model IS NOT NULL))
);
```

- `role` decides what the agent may do (11.4). A `worker` claims tickets and operates runs. A `verifier` records verdicts. A `runner` records machine-check results. An agent has exactly one role; a deployment that needs two roles registers two agents.
- `endpoint_id`, `model` and `parameters` are the agent's defaults. A new run starts with them and usage reports overwrite them (8.1).
- `parameters_hash` follows 3.14 and is recomputed whenever `parameters` changes.
- `tools` is a JSON array of tool names, for display only.
- `tier` is the model-strength level (D14). The scale is: 1 Haiku-class, 2 Sonnet-class, 3 Opus-class, 4 Fable-class. qwen3.8:27b starts at tier 2. An administrator sets the tier; the store never changes it.
- `is_active = false`: the agent can still finish runs it holds, and cannot claim.
- Jev, or any other verifier model, is registered as an agent with role `verifier` (D6).

### 3.6 api_tokens

```sql
CREATE TABLE api_tokens (
    id           text PRIMARY KEY,
    token_hash   text NOT NULL UNIQUE,
    kind         text NOT NULL CHECK (kind IN ('session','api')),
    principal    text NOT NULL,
    name         text NOT NULL DEFAULT '',
    expires_at   timestamptz,
    last_used_at timestamptz,
    revoked_at   timestamptz,
    created_by   text NOT NULL,
    created_at   timestamptz NOT NULL,
    updated_by   text NOT NULL,
    updated_at   timestamptz NOT NULL
);
CREATE INDEX api_tokens_principal_idx ON api_tokens (principal);
```

- `token_hash` is the lowercase hex sha256 of the token string. The token itself is returned once, at creation, and never stored (11.2).
- `principal` is a principal reference (2.6) naming a user or an agent.
- A principal may hold any number of tokens.
- A token is valid when `revoked_at IS NULL` and (`expires_at IS NULL` or `expires_at` is in the future).

### 3.7 tickets

```sql
CREATE TABLE tickets (
    id                    text PRIMARY KEY,
    project_id            text NOT NULL REFERENCES projects(id),
    number                integer NOT NULL,
    title                 text NOT NULL,
    description           text NOT NULL DEFAULT '',
    acceptance_criteria   text NOT NULL,
    type                  text NOT NULL DEFAULT 'task' CHECK (type ~ '^[a-z][a-z0-9_-]{0,31}$'),
    status                text NOT NULL DEFAULT 'open'
                          CHECK (status IN ('open','in_progress','in_review','blocked',
                                            'done','needs_human','cancelled')),
    priority              text NOT NULL DEFAULT 'medium'
                          CHECK (priority IN ('urgent','high','medium','low')),
    assignee_agent_id     text REFERENCES agents(id),
    claimant_run_id       text,
    parent_id             text REFERENCES tickets(id),
    due_at                timestamptz,
    estimate              double precision CHECK (estimate >= 0),
    blocked_reason        text,
    machine_check_command text,
    requires_verdict      boolean NOT NULL,
    min_tier              integer NOT NULL CHECK (min_tier BETWEEN 1 AND 4),
    max_attempts          integer NOT NULL CHECK (max_attempts BETWEEN 1 AND 20),
    attempt_count         integer NOT NULL DEFAULT 0,
    timeout_count         integer NOT NULL DEFAULT 0,
    started_at            timestamptz,
    completed_at          timestamptz,
    metadata              jsonb NOT NULL DEFAULT '{}',
    created_by            text NOT NULL,
    created_at            timestamptz NOT NULL,
    updated_by            text NOT NULL,
    updated_at            timestamptz NOT NULL,
    UNIQUE (project_id, number)
);
CREATE INDEX tickets_project_status_idx ON tickets (project_id, status);
CREATE INDEX tickets_open_idx ON tickets (min_tier, id) WHERE status = 'open';
CREATE INDEX tickets_parent_idx ON tickets (parent_id) WHERE parent_id IS NOT NULL;
```

| column | meaning |
|---|---|
| `number` | per-project sequence number; with the project key it forms the ref (2.2) |
| `acceptance_criteria` | how success is judged; signal 1 of D6; required |
| `type` | free label for the kind of work (2.9); a report dimension (D10) |
| `assignee_agent_id` | when set, only this agent may claim the ticket |
| `claimant_run_id` | the run that holds the ticket; rules in 4.1 |
| `parent_id` | a ticket in the same project; informational, with no effect on status |
| `estimate` | a number the store does not interpret; the project chooses the unit |
| `blocked_reason` | set by `block`, cleared by `unblock` |
| `machine_check_command` | the command a runner executes for signal 2 of D6; null means no machine check (D15) |
| `requires_verdict` | whether signal 3 of D6 is required before the ticket can be `done` (D12) |
| `min_tier` | lowest agent tier that may claim the ticket (D14) |
| `max_attempts` | failed attempts allowed at one tier before escalation (D14) |
| `attempt_count` | failed attempts counted at the current `min_tier` (4.4) |
| `timeout_count` | heartbeat timeouts since the last reset (4.5) |
| `started_at` | time of the first claim; never overwritten |
| `completed_at` | time the ticket became `done`; cleared by `reopen` |
| `metadata` | free JSON object the store does not interpret |

### 3.8 ticket_labels, ticket_dependencies and ticket_comments

```sql
CREATE TABLE ticket_labels (
    ticket_id  text NOT NULL REFERENCES tickets(id),
    label      text NOT NULL CHECK (label ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (ticket_id, label)
);
CREATE INDEX ticket_labels_label_idx ON ticket_labels (label);

CREATE TABLE ticket_dependencies (
    ticket_id            text NOT NULL REFERENCES tickets(id),
    depends_on_ticket_id text NOT NULL REFERENCES tickets(id),
    created_by           text NOT NULL,
    created_at           timestamptz NOT NULL,
    updated_by           text NOT NULL,
    updated_at           timestamptz NOT NULL,
    PRIMARY KEY (ticket_id, depends_on_ticket_id),
    CHECK (ticket_id <> depends_on_ticket_id)
);
CREATE INDEX ticket_dependencies_reverse_idx ON ticket_dependencies (depends_on_ticket_id);

CREATE TABLE ticket_comments (
    id         text PRIMARY KEY,
    ticket_id  text NOT NULL REFERENCES tickets(id),
    body       text NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX ticket_comments_ticket_idx ON ticket_comments (ticket_id, id);
```

- A dependency says `ticket_id` cannot be claimed until `depends_on_ticket_id` is `done` (4.6, D20). Both tickets are in the same project.
- Comments are markdown text written by users and agents. They are never edited or deleted. `created_by` is the author.

### 3.9 runs

One row per attempt at a ticket; every attempt is kept (D5).

```sql
CREATE TABLE runs (
    id                         text PRIMARY KEY,
    ticket_id                  text NOT NULL REFERENCES tickets(id),
    agent_id                   text NOT NULL REFERENCES agents(id),
    endpoint_id                text NOT NULL REFERENCES model_endpoints(id),
    tier                       integer NOT NULL CHECK (tier BETWEEN 1 AND 4),
    state                      text NOT NULL DEFAULT 'running'
                               CHECK (state IN ('running','completed','failed','released','abandoned')),
    result                     text CHECK (result IN ('passed','rejected')),
    acceptance_criteria        text NOT NULL,
    machine_check_command      text,
    requires_verdict           boolean NOT NULL,
    last_heartbeat_at          timestamptz NOT NULL,
    model_requested            text,
    model_used_reported        text,
    model_used_verified        text,
    model_used                 text,
    models_verified            jsonb NOT NULL DEFAULT '[]',
    parameters                 jsonb NOT NULL DEFAULT '{}',
    parameters_hash            text NOT NULL,
    tokens_input               bigint NOT NULL DEFAULT 0,
    tokens_output              bigint NOT NULL DEFAULT 0,
    tokens_cache_read          bigint NOT NULL DEFAULT 0,
    tokens_input_verified      bigint,
    tokens_output_verified     bigint,
    tokens_cache_read_verified bigint,
    cost_reported_usd          double precision,
    cost_computed_usd          double precision,
    cost_verified_usd          double precision,
    cost_usd                   double precision NOT NULL DEFAULT 0,
    verification_state         text NOT NULL DEFAULT 'not_applicable'
                               CHECK (verification_state IN ('not_applicable','pending','verified','failed')),
    verification_error         text,
    verified_at                timestamptz,
    mismatch                   boolean NOT NULL DEFAULT false,
    mismatch_reasons           jsonb NOT NULL DEFAULT '[]',
    latency_ms                 bigint,
    inference_time_s           double precision,
    throughput_tps             double precision,
    shadow_cost_per_mtok       double precision,
    rounds                     integer,
    error                      text,
    success_claimed            boolean,
    result_summary             text,
    artifacts                  jsonb NOT NULL DEFAULT '[]',
    release_reason             text,
    started_at                 timestamptz NOT NULL,
    finished_at                timestamptz,
    created_by                 text NOT NULL,
    created_at                 timestamptz NOT NULL,
    updated_by                 text NOT NULL,
    updated_at                 timestamptz NOT NULL,
    confidence                 double precision CHECK (confidence >= 0 AND confidence <= 100)
) WITH (fillfactor = 80);
CREATE UNIQUE INDEX runs_one_running_per_ticket_idx ON runs (ticket_id) WHERE state = 'running';
CREATE INDEX runs_running_idx ON runs (id) WHERE state = 'running';
CREATE INDEX runs_ticket_idx ON runs (ticket_id, id);
CREATE INDEX runs_agent_idx ON runs (agent_id, id);
CREATE INDEX runs_finished_idx ON runs (finished_at) WHERE finished_at IS NOT NULL;

ALTER TABLE tickets
    ADD CONSTRAINT tickets_claimant_run_fk FOREIGN KEY (claimant_run_id) REFERENCES runs(id);
```

| column | meaning |
|---|---|
| `endpoint_id`, `tier` | copied from the agent when the run is created; later edits to the agent do not change them |
| `state` | lifecycle of the attempt (4.3) |
| `result` | `passed` or `rejected` once the signals decide; null otherwise (4.4) |
| `acceptance_criteria`, `machine_check_command`, `requires_verdict` | copied from the ticket when the run is created, so each attempt records what it was judged against (D6). Later ticket edits affect later runs only |
| `last_heartbeat_at` | set at creation and by every heartbeat (4.5). Not indexed, on purpose: heartbeats then update the row in place |
| `model_requested` | what the harness asked for; starts as the agent's `model` |
| `model_used_reported` | the model the harness says served the run (D7) |
| `model_used_verified` | the model from the provider records (8.5) |
| `model_used` | the effective model for reports: verified, else reported, else requested |
| `models_verified` | sorted JSON array of every distinct model in the provider records |
| `parameters`, `parameters_hash` | sampling parameters actually used (D5) and their hash (3.14) |
| `tokens_input` | reported input tokens that were not read from cache |
| `tokens_output` | reported output tokens |
| `tokens_cache_read` | reported input tokens read from cache |
| `tokens_*_verified` | the same three counts summed from the provider records; null until verified |
| `cost_reported_usd` | the cost the harness reported; null when it reported none |
| `cost_computed_usd` | the cost the store computed from prices or GPU time (8.2); null when it cannot |
| `cost_verified_usd` | the cost from the provider records (8.5); null until verified |
| `cost_usd` | the effective cost for reports: verified, else reported, else computed, else 0 |
| `verification_state`, `verification_error`, `verified_at` | status of the provider check (8.5) |
| `mismatch`, `mismatch_reasons` | whether reported and verified values disagree, and how (8.6) |
| `latency_ms` | wall-clock time the harness spent on the run, as the harness reports it |
| `inference_time_s` | summed model inference time; required for cost on local endpoints (D8) |
| `throughput_tps`, `shadow_cost_per_mtok` | D8 figures computed by the store (8.2) |
| `rounds` | number of model calls in the run |
| `error` | the failure text from `fail` |
| `success_claimed` | the worker's own claim: true after `complete`, false after `fail`, null otherwise (D6) |
| `result_summary`, `artifacts` | the work product: what the worker did and where to find it. The verifier judges these against the acceptance criteria |
| `release_reason` | why the run was released (4.3) |
| `started_at`, `finished_at` | creation time, and the time the run left `running` |

The partial unique index is the guarantee that a ticket never has two
running runs.

### 3.10 run_generations

A run makes several model calls, and a provider gives each call its own
generation id. Each id is verified separately (D7).

```sql
CREATE TABLE run_generations (
    id                     text PRIMARY KEY,
    run_id                 text NOT NULL REFERENCES runs(id),
    provider_generation_id text NOT NULL,
    state                  text NOT NULL DEFAULT 'pending'
                           CHECK (state IN ('pending','verified','failed')),
    attempts               integer NOT NULL DEFAULT 0,
    next_attempt_at        timestamptz NOT NULL,
    model                  text,
    cost_usd               double precision,
    tokens_input           bigint,
    tokens_output          bigint,
    tokens_cache_read      bigint,
    error                  text,
    verified_at            timestamptz,
    created_by             text NOT NULL,
    created_at             timestamptz NOT NULL,
    updated_by             text NOT NULL,
    updated_at             timestamptz NOT NULL,
    UNIQUE (run_id, provider_generation_id)
);
CREATE INDEX run_generations_pending_idx ON run_generations (next_attempt_at) WHERE state = 'pending';
```

- `attempts` counts fetch attempts made; `next_attempt_at` is when the next one is due (8.5).
- `model`, `cost_usd` and the three token columns hold what the provider record says; they are null until `state = 'verified'`.

### 3.11 check_results and verdicts

Signals 2 and 3 of D6. A run has at most one of each.

```sql
CREATE TABLE check_results (
    id          text PRIMARY KEY,
    run_id      text NOT NULL UNIQUE REFERENCES runs(id),
    exit_code   integer NOT NULL,
    passed      boolean NOT NULL,
    output_tail text NOT NULL DEFAULT '',
    created_by  text NOT NULL,
    created_at  timestamptz NOT NULL,
    updated_by  text NOT NULL,
    updated_at  timestamptz NOT NULL
);

CREATE TABLE verdicts (
    id         text PRIMARY KEY,
    run_id     text NOT NULL UNIQUE REFERENCES runs(id),
    passed     boolean NOT NULL,
    score      double precision CHECK (score >= 0 AND score <= 100),
    notes      text NOT NULL DEFAULT '',
    created_by text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL
);
```

- `check_results.passed` is computed by the store: true exactly when `exit_code = 0`.
- `verdicts.passed` decides the signal. `score` is extra information for reports and never changes a status. A verdict recorded without a score takes the run's `confidence`, and is null when the run has none (D26). `runs.confidence` is added by migration 0002 and so is the last column of the table.
- `created_by` is the runner or verifier. The request body cannot name a different one (D13).

### 3.12 ticket_events

The history of every ticket and the feed dispatchers, verifiers and the web
UI poll (D18).

```sql
CREATE TABLE ticket_events (
    seq        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id text NOT NULL REFERENCES projects(id),
    ticket_id  text NOT NULL REFERENCES tickets(id),
    run_id     text REFERENCES runs(id),
    kind       text NOT NULL CHECK (kind IN (
                   'created','updated','commented','claimed','released','blocked','unblocked',
                   'run_completed','run_failed','run_abandoned','check_recorded','verdict_recorded',
                   'escalated','reopened','cancelled','cost_verified')),
    detail     jsonb NOT NULL DEFAULT '{}',
    created_by text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX ticket_events_ticket_idx ON ticket_events (ticket_id, seq);
CREATE INDEX ticket_events_project_idx ON ticket_events (project_id, seq);
```

Every action that changes a ticket, a run's state, or a signal appends
exactly one event in the same transaction; `escalated` is the one event that
is appended in addition to another. `created_by` is the actor.

| kind | `run_id` | keys of `detail` |
|---|---|---|
| `created` | null | `status_to` |
| `updated` | null | `changes`: object mapping each changed field to `[old, new]` |
| `commented` | null | `comment_id` |
| `claimed` | the new run | `agent_id`, `status_from`, `status_to` |
| `released` | the run | `reason`, `status_from`, `status_to` |
| `blocked` | the released run, or null | `reason`, `status_from`, `status_to` |
| `unblocked` | null | `status_from`, `status_to` |
| `run_completed` | the run | `status_from`, `status_to` |
| `run_failed` | the run | `error`, `status_from`, `status_to`, `attempt_count` |
| `run_abandoned` | the run | `status_from`, `status_to`, `timeout_count` |
| `check_recorded` | the run | `check_result_id`, `passed`, `status_from`, `status_to`, `attempt_count` |
| `verdict_recorded` | the run | `verdict_id`, `passed`, `score`, `status_from`, `status_to`, `attempt_count` |
| `handed_off` | the run | `reason` (first 500 characters) |
| `escalated` | the run that caused it | `min_tier_from`, `min_tier_to` |
| `reopened` | null | `status_from`, `status_to` |
| `cancelled` | the released run, or null | `status_from`, `status_to` |
| `cost_verified` | the run | `verification_state`, `mismatch`, `mismatch_reasons` |

`status_from` and `status_to` are the ticket status before and after the
action; they are equal when the action did not change it.

The feed must never show event N+1 before event N. Reference SQL, run
immediately before every insert into this table, inside the same
transaction:

```sql
SELECT pg_advisory_xact_lock(7001);
```

The lock is released at commit. Because every writer takes it before drawing
its `seq`, events become visible in `seq` order.

### 3.13 schema_migrations

The migration runner (13.6) creates and maintains this table itself; it is
not part of `0001_init.sql`.

```sql
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    integer PRIMARY KEY,
    applied_at timestamptz NOT NULL
);
```

### 3.14 Parameter hash rule

Reports group runs by parameter set (D10), so equal parameter sets must
produce equal hashes. Reference code, file `clockwork/canonical.py`:

```python
import hashlib
import json


def normalize(value):
    """Drop null members and turn whole-number floats into integers."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def canonical_parameters(parameters: dict) -> str:
    return json.dumps(normalize(parameters), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True)


def parameters_hash(parameters: dict) -> str:
    return hashlib.sha256(canonical_parameters(parameters).encode("ascii")).hexdigest()
```

Test vectors. Each input must produce exactly this canonical string and hash.

```
input:     {"temperature": 0.8, "top_k": 40, "min_p": 0.05}
canonical: {"min_p":0.05,"temperature":0.8,"top_k":40}
hash:      82a5dce1fef60147f31a02b68cc41bafe325eb5d31cccbca4ccbcdf80bb16674

input:     {"top_k": 40.0, "min_p": 0.05, "temperature": 0.8, "top_p": null}
canonical: {"min_p":0.05,"temperature":0.8,"top_k":40}
hash:      82a5dce1fef60147f31a02b68cc41bafe325eb5d31cccbca4ccbcdf80bb16674

input:     {}
canonical: {}
hash:      44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a
```

The stored `parameters` column keeps the JSON exactly as normalized by
`normalize`. A parameter that one run sends explicitly and another run leaves
at the provider default produces two different hashes; the store cannot know
provider defaults.
