## 15. v1 Acceptance Criteria

v1 is accepted when every criterion below is proven by an automated test
that passes against a real PostgreSQL. Each criterion names the work package
whose tests prove it (section 14). Criteria are written so that a test can
only pass or fail; none needs a judgment.

### 15.1 Foundation

| id | package | criterion |
|---|---|---|
| AC-01 | WP-01 | `GET /healthz` answers 200 `{"status": "ok"}` without a token. |
| AC-02 | WP-01 | An unknown path and a wrong method both answer 404 `not_found` in the error body of 2.7. A body that is not JSON answers 400 `invalid_json`. A body with an unknown field answers 422 `validation_failed` and names the field. |
| AC-03 | WP-01, WP-02 | `GET /readyz` answers 503 `not_ready` when the database cannot be reached and 200 `{"status": "ready"}` once migrations are applied. |
| AC-04 | WP-02 | Migrating an empty database creates the 16 tables of section 3. Migrating again changes nothing and raises nothing. |
| AC-05 | WP-02 | Every row written through the store carries the four audit columns. An update changes `updated_by` and `updated_at` and leaves the other two (D4). |
| AC-06 | WP-02 | Appended events receive rising `seq` values and are read back in that order. |

### 15.2 Users, tokens, projects, catalogue

| id | package | criterion |
|---|---|---|
| AC-07 | WP-03 | With an empty `users` table and both bootstrap variables set, start-up creates exactly one active user with global role `owner`. A second start-up creates nothing. |
| AC-08 | WP-03 | Login with the right password returns a session token that expires 168 hours later. A wrong password, an unknown email and an inactive user all answer 401 `invalid_credentials`. |
| AC-09 | WP-03 | `GET /auth/me` returns the caller. After logout the same token answers 401. A token past its `expires_at` answers 401. |
| AC-10 | WP-03 | A user creates an API token for themselves and the token string is returned once. No response anywhere contains `token_hash` or `password_hash`. |
| AC-11 | WP-03 | Creating a token for another user answers 403 for every caller, including an owner. A global admin creates a token for an agent. An agent cannot create a token. |
| AC-12 | WP-03 | An admin can create a `member` and cannot create an `admin`. An admin cannot change an owner. Demoting or deactivating the last active owner answers 409 `last_owner`. |
| AC-13 | WP-03 | After a user is deactivated, that user's existing tokens answer 401. |
| AC-14 | WP-04 | A global admin creates a project and receives an `owner` grant in it. A second project with the same key answers 409 `key_taken`. |
| AC-15 | WP-04 | A global viewer with an `admin` grant can edit that project. A global admin with a `viewer` grant cannot (403). |
| AC-16 | WP-04 | A user whose effective role is `none` gets 404 for the project and does not see it in `GET /projects` (D16). A global owner still sees it despite a `none` grant. |
| AC-17 | WP-04 | A project admin cannot grant `owner` and cannot change the grant of a user whose grant is above their own (403). |
| AC-18 | WP-04 | `DELETE /projects/{id}` sets `status` to `archived` and keeps the row. `PATCH` with `status` `active` restores it. |
| AC-19 | WP-05 | Creating an agent stores normalized `parameters` and the hash of 3.14; all three test vectors of 3.14 hold. A duplicate name answers 409 `name_taken`. |
| AC-20 | WP-05 | A `worker` agent without `endpoint_id` or `model` answers 422. A `local` endpoint without `per_gpu_hour_usd`, or with `provider_api` `openrouter`, answers 422. |
| AC-21 | WP-05 | `PUT /endpoints/{id}/prices` inserts a price. A second `PUT` for the same model replaces the rates and leaves one row. |
| AC-22 | WP-05 | A token created for an agent authenticates as that agent: `GET /auth/me` returns the agent with its `role` and `tier`. `PATCH` of an agent's `name` or `role`, or of an endpoint's `name` or `kind`, answers 422. |

### 15.3 Tickets and events

| id | package | criterion |
|---|---|---|
| AC-23 | WP-06 | Tickets of a project are numbered 1, 2, 3 with refs `PRJ-001`, `PRJ-002`, `PRJ-003`. Ten tickets created by ten simultaneous requests receive ten different consecutive numbers. |
| AC-24 | WP-06 | `GET /tickets/PRJ-7`, `GET /tickets/PRJ-007` and `GET /tickets/<ULID>` return the same ticket. |
| AC-25 | WP-06 | A ticket created without policy fields copies the project's three defaults (D12, D14). A ticket created by a worker agent has `requires_verdict` true even when the request says false and the project default is false, unless its type is `chat`: then it has the project default, false or true, whatever the request says (D25). |
| AC-26 | WP-06 | `PATCH`: an absent field is unchanged; `null` clears a nullable field; `null` on a required field answers 422; `labels` and `depends_on` replace the whole set. One `updated` event lists exactly the changed fields. A `PATCH` that changes nothing appends no event. |
| AC-27 | WP-06 | `PATCH /tickets/{id}` answers 403 for every agent (D13). |
| AC-28 | WP-06 | A dependency on a ticket of another project answers 422. A dependency set or a parent that closes a cycle answers 409 `dependency_cycle`. |
| AC-29 | WP-06 | Each list filter of 5.4 returns exactly the matching tickets, including `status` with several values and `ready`. Paging with `limit` 2 over five tickets returns each ticket once. |
| AC-30 | WP-06 | A member and any agent can comment; a viewer gets 403. Comments are listed newest first. |
| AC-31 | WP-06 | `GET /events?after=N` returns the later events in ascending `seq`. `after=latest` returns no items and the highest `seq`. A user never receives an event of a hidden project. |

### 15.4 Usage and cost functions

| id | package | criterion |
|---|---|---|
| AC-32 | WP-07 | `compute_costs` reproduces the cloud example of 8.3 (computed cost 0.01145) and the local example of 8.4 (cost 0.00875, throughput 174.4444, shadow price 0.55732484) (D8). |
| AC-33 | WP-07 | A cloud run whose model has no price row has `cost_computed_usd` null, and `cost_usd` equal to the reported cost, or 0 when none was reported. |
| AC-34 | WP-07 | Usage merge: a present field replaces the stored value, an absent field leaves it, generation ids accumulate without duplicates, and `parameters_hash` follows `parameters`. |
| AC-35 | WP-07 | Roll-up on a finished openrouter run: no generations gives `failed` with `no generation ids reported`; any pending gives `pending`; any failed gives `failed`; all verified gives `verified` with summed cost and tokens, and `model_used_verified` is the model with the highest summed cost. |
| AC-36 | WP-07 | `mismatch_reasons`: a reported model missing from the records gives `model`; a cost more than 5% off gives `cost`; a verified cost of 0 with a reported cost above one millionth gives `cost`; the example of 8.3 gives none (D7). |

### 15.5 Claims and run lifecycle

| id | package | criterion |
|---|---|---|
| AC-37 | WP-08 | `POST /claims/next` returns the most urgent ready ticket, the oldest first within one priority, and 204 when nothing is eligible. Twenty simultaneous calls against ten ready tickets return ten different tickets and ten 204 answers (D18). |
| AC-38 | WP-08 | Each guard of 4.6 returns its own error, tested one by one, and when two guards fail the earlier one in the table is returned. |
| AC-39 | WP-08 | A claim creates a `running` run that copies the agent's endpoint and tier and the ticket's acceptance criteria, machine check command and `requires_verdict`. A later `PATCH` of the ticket does not change the run's copies. `started_at` of the ticket is set by the first claim only. |
| AC-40 | WP-08 | A second claim on a claimed ticket answers 409 `ticket_not_open`. The database refuses a second `running` run for one ticket. |
| AC-41 | WP-08 | A heartbeat from the run's agent answers 200 and advances `last_heartbeat_at`. From another agent it answers 403. On a finished run it answers 409 `run_not_running` with the state in `details`. |
| AC-42 | WP-08 | `release` returns the ticket to `open` and leaves `attempt_count` unchanged. A member can release another agent's run. |
| AC-43 | WP-08 | `block` by the run's agent releases the run with a `release_reason` starting `blocked:` and merges the usage sent. A member can block an `open` ticket. An agent cannot block a ticket it does not hold. |
| AC-44 | WP-08 | `unblock`, `cancel` and `reopen` succeed from every status 4.2 lists for them and answer 409 `invalid_transition` from every other status. `reopen` sets both counters to 0 and keeps `min_tier`. Cancelling an `in_progress` ticket releases its run. |
| AC-45 | WP-08 | `POST /runs/{id}/usage` is accepted on a run that is no longer `running` and updates its cost. |
| AC-46 | WP-08 | In a `paused` project a claim answers 409 `project_not_active` and `POST /claims/next` skips its tickets, while a run that already exists can still heartbeat and release. In an `archived` project creating a ticket answers 409 `project_not_active`. |

### 15.6 Completion, signals and retries

| id | package | criterion |
|---|---|---|
| AC-47 | WP-09 | `complete` on a run that requires a verdict moves the ticket to `in_review`, sets the run to `completed` and `success_claimed` to true. The ticket is not `done` (D6). |
| AC-48 | WP-09 | `complete` on a run that requires neither signal moves the ticket to `done` at once. |
| AC-49 | WP-09 | A passing verdict on a run without a machine check moves the ticket to `done`, sets the run's `result` to `passed` and `completed_at` on the ticket, and keeps `claimant_run_id` (D12). |
| AC-50 | WP-09 | With both signals required, a passing check alone leaves the ticket `in_review` and the passing verdict then closes it. The same holds with the two signals in the other order. |
| AC-51 | WP-09 | A failing check or a failing verdict sets the run's `result` to `rejected`, returns the ticket to `open` and raises `attempt_count` by 1. A further signal for that run answers 409 `not_in_review`. |
| AC-52 | WP-09 | `fail` sets the run to `failed` and `success_claimed` to false and is a counted failure. |
| AC-53 | WP-09 | The fifth counted failure raises `min_tier` to the next tier that has an active worker, sets `attempt_count` to 0 and appends an `escalated` event. An agent below the new `min_tier` then gets 403 `tier_too_low` (D14). |
| AC-54 | WP-09 | When no higher tier has an active worker, the fifth counted failure moves the ticket to `needs_human`. |
| AC-55 | WP-09 | A worker that posts a check result or a verdict on its own run gets 403 `self_verification`. Another worker gets 403 `forbidden` (D13). |
| AC-56 | WP-09 | A second check result answers 409 `check_exists`, a second verdict 409 `verdict_exists`, and a check result for a run without a command 409 `check_not_defined`. |
| AC-57 | WP-09 | A check result's `passed` is true for exit code 0 only. An `output_tail` longer than 4096 characters is stored as its last 4096 characters (D15). |
| AC-58 | WP-09 | `awaiting=check` and `awaiting=verdict` list exactly the runs defined in 5.5. A run whose required check is still open is not listed under `awaiting=verdict`. |

### 15.7 Sweeper and verification

| id | package | criterion |
|---|---|---|
| AC-59 | WP-10 | `sweep_once` abandons a `running` run whose heartbeat is older than the timeout, returns the ticket to `open`, raises `timeout_count` by 1, leaves `attempt_count` alone, and appends a `run_abandoned` event whose actor is `system`. |
| AC-60 | WP-10 | The fifth timeout moves the ticket to `needs_human` and leaves `min_tier` unchanged. |
| AC-61 | WP-10 | A run with a fresh heartbeat is untouched. A late `complete` on the abandoned run answers 409 `run_not_running`, and `POST /runs/{id}/usage` on it is still accepted. |
| AC-62 | WP-11 | `OpenRouterClient` sends the request of 8.5 and maps the response fields as listed there. Status 404, 429 and 500 and a timeout raise a retryable error; 401 raises a permanent one; a missing provider key raises a permanent one without any request. |
| AC-63 | WP-11 | With the four generation records of 8.3, the run becomes `verified` with `cost_verified_usd` 0.01161, `cost_usd` 0.01161 and `mismatch` false, and exactly one `cost_verified` event exists (D7). |
| AC-64 | WP-11 | A record that stays unavailable is retried 30, 60, 120 and 300 seconds after attempts 1 to 4 and fails after the fifth attempt with `provider record not found`. The run becomes `failed` and its `cost_usd` stays the reported cost. |
| AC-65 | WP-11 | A permanent provider error fails the generation at its first attempt. |
| AC-66 | WP-11 | When the reported model is absent from the records, the run is `verified`, `mismatch` is true and `mismatch_reasons` holds `model`. |
| AC-67 | WP-11 | `POST /runs/{id}/verify` puts failed generations back to `pending`; once the records can be fetched the run becomes `verified`. |
| AC-68 | WP-11 | A run on a `local` endpoint, or on an endpoint with `provider_api` `none`, has `verification_state` `not_applicable` and the provider client is never called for it. |

### 15.8 Reports

| id | package | criterion |
|---|---|---|
| AC-69 | WP-12 | With the data of 9.6, the request of 9.6 returns the expected `rows` in order and the expected `totals`, within the tolerance of 2.5 (D10). |
| AC-70 | WP-12 | The two further expected results of 9.6 (the `type` filter and the `day` dimension) hold. |
| AC-71 | WP-12 | An unknown dimension, a repeated dimension, four dimensions, and a `to` that is not later than `from` each answer 422. |
| AC-72 | WP-12 | A user's report leaves out runs of hidden projects. An agent's report covers all projects. |
| AC-73 | WP-12 | `labels` carries names for the `agent`, `project` and `endpoint` dimensions. A report with no runs returns empty `rows` and `totals` with counts of 0 and null derived metrics. |

### 15.9 MCP and web UI

| id | package | criterion |
|---|---|---|
| AC-74 | WP-13 | The MCP tool list holds exactly the eighteen names of 6.3 (D9). |
| AC-75 | WP-13 | With a worker token, the tools `whoami`, `claim_next`, `add_comment` and `complete_run` work in sequence, and each returns what its REST equivalent returns. |
| AC-76 | WP-13 | A tool call without a token returns a tool error whose text starts with `unauthenticated:`. `record_verdict` with a worker token on that worker's own run returns a tool error whose text starts with `self_verification:`. |
| AC-77 | WP-13 | No tool has an argument for usage, tokens, cost or heartbeat. `claim_next` returns nulls for `ticket` and `run` when nothing is eligible. |
| AC-78 | WP-14 | Without a session, `/ui/activity` redirects to `/ui/login`. A correct login sets the `cwk_session` cookie with `HttpOnly` and `SameSite=Strict` and redirects to `/ui/activity`. A wrong password shows "Wrong email or password." |
| AC-79 | WP-14 | The Activity page shows a running run with its ticket ref and agent name, and under "Needs you" an `in_review` ticket awaiting a verdict in the Verdict group, one awaiting a check in the Machine check group, a `needs_human` ticket under "Timed out or failed" and a `blocked` ticket under "Blocked"; the nav shows the count. |
| AC-80 | WP-14 | The Tickets page lists ticket refs and honours its filters. `layout=board` renders one column per ticket status. No page of the UI contains a form that claims, completes or fails a run (D9). |
| AC-81 | WP-14 | Each fragment route returns the same markup the full page includes. Tickets of a hidden project never appear on any page. |
| AC-82 | WP-15 | The ticket detail page shows every run with its cost and the cost's source, the check result, the verdict, the comments and the events. |
| AC-83 | WP-15 | Each form of 7.3 performs its action and answers with a 303 redirect. A service error comes back as an `error` query parameter and is shown in the banner. |
| AC-84 | WP-15 | A viewer sees no action form on the ticket detail page, and a form post made anyway is refused. |
| AC-85 | WP-15 | The Costs page, with the data of 9.6, shows both models and the totals, and carries the seven preset links of 9.4. |
| AC-86 | WP-15 | The token page shows a new token once. The agent, endpoint, project and user pages render, and their forms work for a user with the role each needs. |

### 15.10 Operation

| id | package | criterion |
|---|---|---|
| AC-87 | WP-16 | With jobs enabled and short intervals, a stale run is abandoned without any direct call to `sweep_once`. With jobs disabled, no job thread exists. |
| AC-88 | WP-16 | The image builds from the `Dockerfile` of 13.8, and the container answers `/healthz` and `/readyz` when given a PostgreSQL (D17). |
| AC-89 | WP-16 | The whole suite passes in one run. No file under `tests/store/` contains SQL, and nothing outside `clockwork/store/` imports `psycopg` (D3). |

### 15.11 Reconciliation

| id | package | criterion |
|---|---|---|
| AC-90 | WP-17 | With the data of 9.7, `period=month`, `week`, `day` and `all` return the expected billed, recorded, runs and unattributed values for `or-a`, and `from` as listed. `local-a` never appears. |
| AC-91 | WP-17 | A provider error on one endpoint fills that row's `error`, leaves its billed and unattributed null, and counts it in `endpoints_failed`; the other rows and the status code (200) are unaffected. |
| AC-92 | WP-17 | A caller below `global admin` gets 403 `forbidden`; an unknown `period` gets 422 `validation_failed` naming `period`. |
| AC-93 | WP-17 | `OpenRouterClient.fetch_key_usage`, given a mock transport, sends `GET /key` with the endpoint's provider key, maps the four usage fields, and raises `ProviderError("provider key not configured", retryable=False)` when the key variable is unset. |
