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

CREATE TABLE projects (
    id                       text PRIMARY KEY,
    key                      text NOT NULL UNIQUE CHECK (key ~ '^[A-Z][A-Z0-9]{1,9}$'),
    name                     text NOT NULL,
    description              text NOT NULL DEFAULT '',
    status                   text NOT NULL DEFAULT 'active'
                             CHECK (status IN ('active','paused','archived')),
    next_ticket_number       integer NOT NULL DEFAULT 1,
    default_requires_verdict boolean NOT NULL DEFAULT true,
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
    updated_at                 timestamptz NOT NULL
) WITH (fillfactor = 80);
CREATE UNIQUE INDEX runs_one_running_per_ticket_idx ON runs (ticket_id) WHERE state = 'running';
CREATE INDEX runs_running_idx ON runs (id) WHERE state = 'running';
CREATE INDEX runs_ticket_idx ON runs (ticket_id, id);
CREATE INDEX runs_agent_idx ON runs (agent_id, id);
CREATE INDEX runs_finished_idx ON runs (finished_at) WHERE finished_at IS NOT NULL;

ALTER TABLE tickets
    ADD CONSTRAINT tickets_claimant_run_fk FOREIGN KEY (claimant_run_id) REFERENCES runs(id);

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
    score      double precision NOT NULL CHECK (score >= 0 AND score <= 100),
    notes      text NOT NULL DEFAULT '',
    created_by text NOT NULL,
    created_at timestamptz NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL
);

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
