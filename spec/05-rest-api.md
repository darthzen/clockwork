## 5. REST API

### 5.1 General rules

- Base path: `/api/v1`. Health probes are at the root (5.11).
- Requests and responses are JSON, `Content-Type: application/json`, UTF-8.
- A request authenticates with `Authorization: Bearer <token>` (11.2). The web UI's session cookie is accepted as well.
- Errors use the body and codes of 2.7. Lists marked "paginated" follow 2.8.
- The tables below list only the errors specific to an endpoint. Every endpoint can also return 400 `invalid_json`, 401 `unauthenticated`, 403 `forbidden`, 404 `not_found` and 422 `validation_failed`.
- FastAPI serves the generated OpenAPI document at `/api/v1/openapi.json` and the interactive docs at `/api/v1/docs`. Both are public.

The "who" column uses these words. The full rules are in 11.4.

| word | meaning |
|---|---|
| `public` | no token needed |
| `any` | any authenticated user or agent |
| `viewer+`, `member+`, `admin+` | a user whose effective role in the resource's project is at least that role. Every agent also passes `viewer+` (D13) |
| `global admin+`, `global owner` | a user whose global role is at least that role |
| `worker`, `verifier`, `runner` | an agent with that role |
| `run agent` | the agent named by the run's `agent_id` |
| `self` | the user the resource belongs to |

A resource in a project the caller cannot see is 404 (D16).

### 5.2 Resource representations

The JSON object for a resource has exactly the columns of its table in
section 3, with the same names and in the same order, with these changes:

| object | table | removed | added |
|---|---|---|---|
| user | `users` | `password_hash` | none |
| project | `projects` | none | none |
| permission | `project_permissions` | none | none |
| endpoint | `model_endpoints` | none | none |
| price | `model_prices` | none | none |
| agent | `agents` | none | `endpoint_name` (string or null) |
| token | `api_tokens` | `token_hash` | none |
| ticket | `tickets` | none | `ref`, `project_key`, `labels` (array of strings, sorted), `depends_on` (array of ticket ids, sorted), `ready` (boolean, 4.6) |
| comment | `ticket_comments` | none | none |
| run | `runs` | none | `ticket_ref`, `agent_name`, `check_result` (check result object or null), `verdict` (verdict object or null) |
| generation | `run_generations` | none | none |
| check result | `check_results` | none | none |
| verdict | `verdicts` | none | none |
| event | `ticket_events` | none | `ticket_ref` |

Two endpoints return a larger object:

- `GET /tickets/{id}` returns the ticket object plus `runs`: every run of the ticket as run objects, oldest first.
- `GET /runs/{id}` returns the run object plus `generations`: every generation of the run, oldest first.

To fill the added fields for a page of tickets or runs, fetch them for all
ids on the page with one query per added field (`WHERE ticket_id = ANY(...)`),
never one query per row.

### 5.3 Projects and permissions

| endpoint | who | request | success | specific errors |
|---|---|---|---|---|
| `GET /projects` | any | `?status=`; paginated | 200 page of projects the caller can see | |
| `POST /projects` | global admin+ | body below | 201 project | 409 `key_taken` |
| `GET /projects/{id}` | viewer+ | | 200 project | |
| `PATCH /projects/{id}` | admin+ | any of the optional fields below except `key` | 200 project | |
| `DELETE /projects/{id}` | admin+ | | 200 project with `status` `archived` | |
| `GET /projects/{id}/permissions` | admin+ | | 200 `{"items": [permission]}`, all rows, ordered by `user_id` | |
| `PUT /projects/{id}/permissions/{user_id}` | admin+ | `{"role": string}` | 200 permission | |
| `DELETE /projects/{id}/permissions/{user_id}` | admin+ | | 200 `{"deleted": true}` | |

Project body:

| field | type | create | rule |
|---|---|---|---|
| `key` | string | required | 2.10; cannot be changed later |
| `name` | string | required | 2.10 |
| `description` | string | optional, default empty | |
| `status` | string | not accepted on create | PATCH only; one of the project statuses |
| `default_requires_verdict` | boolean | optional, default true | D12 |
| `record_only_types` | array of ticket types, at most 20 | PATCH only; stored sorted and de-duplicated; default empty | D27 |
| `ai_review` | object: ticket type → `{"reviewer": verifier agent name, "human_at_or_below": 0-100}`, at most 20 types | PATCH only; replaces the whole object; each reviewer must be an existing verifier agent, else 422 `validation_failed`; default empty | D29 |
| `default_min_tier` | integer | optional, default 2 | D14 |
| `default_max_attempts` | integer | optional, default 5 | D14 |

- Creating a project also inserts a permission row giving its creator the role `owner` in it.
- `DELETE` archives; it never removes the row. `PATCH` with `status` set to `active` restores an archived project.
- A caller can grant or change only roles at or below their own effective role in the project, and cannot change the row of a user whose current grant is above their own. Otherwise 403 `forbidden`.
- `PUT` on an existing row replaces its role. `PUT` for an unknown user is 404.

### 5.4 Tickets

| endpoint | who | request | success | specific errors |
|---|---|---|---|---|
| `GET /tickets` | any | filters below; paginated | 200 page of tickets from projects the caller can see | |
| `GET /projects/{id}/tickets` | viewer+ | filters below except `project_id`; paginated | 200 page of tickets | |
| `POST /projects/{id}/tickets` | member+, worker | body below | 201 ticket | 409 `project_not_active`, `dependency_cycle` |
| `GET /tickets/{id}` | viewer+ | | 200 ticket with `runs` | |
| `PATCH /tickets/{id}` | member+ | any body field below | 200 ticket | 409 `project_not_active`, `dependency_cycle` |
| `GET /tickets/{id}/comments` | viewer+ | paginated | 200 page of comments | |
| `POST /tickets/{id}/comments` | member+, any agent | `{"body": string}` | 201 comment | 409 `project_not_active` |
| `GET /tickets/{id}/events` | viewer+ | paginated | 200 page of events | |
| `POST /tickets/{id}/block` | member+, run agent | `{"reason": string, "usage": usage or absent}` | 200 ticket | 409 `invalid_transition` |
| `POST /tickets/{id}/unblock` | member+ | `{}` | 200 ticket | 409 `invalid_transition` |
| `POST /tickets/{id}/cancel` | member+ | `{}` | 200 ticket | 409 `invalid_transition` |
| `POST /tickets/{id}/reopen` | member+ | `{}` | 200 ticket | 409 `invalid_transition` |

There is no endpoint that deletes a ticket (D5).

List filters. All are optional and combine with AND.

| parameter | value | matches |
|---|---|---|
| `project_id` | project id or key | tickets of that project |
| `status` | one status, or several separated by commas | any of the listed statuses |
| `type` | string | equal `type` |
| `priority` | one priority | equal `priority` |
| `label` | string | tickets carrying that label |
| `assignee_agent_id` | agent id | equal `assignee_agent_id` |
| `parent_id` | ticket id or ref | children of that ticket |
| `ready` | `true` or `false` | tickets that are, or are not, ready (4.6) |

Ticket body:

| field | type | create | rule |
|---|---|---|---|
| `title` | string | required | 2.10 |
| `acceptance_criteria` | string | required | 2.10; signal 1 of D6 |
| `description` | string | optional, default empty | 2.10 |
| `type` | string | optional, default `task` | 2.9 |
| `priority` | string | optional, default `medium` | 2.9 |
| `parent_id` | string or null | optional | ticket id or ref in the same project (4.6) |
| `due_at` | timestamp or null | optional | |
| `estimate` | number or null | optional | 0 or greater |
| `labels` | array of strings | optional, default empty | 2.10 |
| `depends_on` | array of strings | optional, default empty | ticket ids or refs in the same project (4.6) |
| `assignee_agent_id` | string or null | optional | an agent with role `worker` |
| `machine_check_command` | string or null | optional | 2.10 (D15) |
| `requires_verdict` | boolean | optional, default from project | D12 |
| `min_tier` | integer | optional, default from project | D14 |
| `max_attempts` | integer | optional, default from project | D14 |
| `metadata` | object | optional, default `{}` | 2.10 |

- When an agent creates a ticket, the store sets `requires_verdict` to true and takes `min_tier` and `max_attempts` from the project, ignoring those three request fields (4.8). For type `chat`, and for any type in the project's `record_only_types`, the store takes `requires_verdict` from the project's `default_requires_verdict` instead (D25, D27).
- Agents cannot call `PATCH /tickets/{id}`; it is 403 `forbidden` for every agent (D13).
- `PATCH` appends one `updated` event listing every field whose value changed. A PATCH that changes nothing appends no event.
- `PATCH` of `acceptance_criteria`, `machine_check_command` or `requires_verdict` does not touch existing runs; the next run copies the new values (3.9).
- `block` by the run's agent, or by a person on an `in_progress` ticket, releases the run first; a `usage` object in the body is merged into that run (8.1). `block` on an `open` ticket ignores `usage`.
- The status actions follow 4.2 exactly.

### 5.5 Claims and runs

| endpoint | who | request | success | specific errors |
|---|---|---|---|---|
| `POST /claims/next` | worker | body below | 200 `{"ticket": ticket, "run": run}`, or 204 with no body when nothing is eligible | 409 `agent_inactive` |
| `POST /tickets/{id}/claim` | worker | `{}` | 201 `{"ticket": ticket, "run": run}` | the guard errors of 4.6 |
| `GET /runs` | any | filters below; paginated | 200 page of runs from projects the caller can see | |
| `GET /runs/{id}` | viewer+ | | 200 run with `generations` | |
| `POST /runs/{id}/heartbeat` | run agent | `{"usage": usage or absent}` | 200 `{"ok": true}` | 409 `run_not_running` |
| `POST /runs/{id}/usage` | run agent | `{"usage": usage}` | 200 run | |
| `POST /runs/{id}/complete` | run agent | `{"result_summary": string, "artifacts": array or absent, "usage": usage or absent, "confidence": number or absent}` | 200 `{"ticket": ticket, "run": run}` | 409 `run_not_running` |
| `POST /runs/{id}/fail` | run agent | `{"error": string, "result_summary": string or absent, "usage": usage or absent}` | 200 `{"ticket": ticket, "run": run}` | 409 `run_not_running` |
| `POST /runs/{id}/release` | run agent, member+ | `{"reason": string or absent, "usage": usage or absent}` | 200 `{"ticket": ticket, "run": run}` | 409 `run_not_running` |
| `POST /runs/{id}/verify` | admin+ | `{}` | 200 run | |

`POST /claims/next` body. All fields are optional; `{}` is valid.

| field | type | effect |
|---|---|---|
| `project_id` | project id or key | only tickets of that project |
| `type` | string | only tickets of that type |
| `min_tier_at_least` | integer 1 to 4 | only tickets whose `min_tier` is at least this; lets a high-tier agent take only escalated work |

Run list filters. All are optional and combine with AND.

| parameter | value | matches |
|---|---|---|
| `ticket_id` | ticket id or ref | runs of that ticket |
| `project_id` | project id or key | runs of tickets in that project |
| `agent_id` | agent id, or the word `me` for the calling agent | runs of that agent |
| `state` | one run state | equal `state` |
| `verification_state` | one verification state | equal `verification_state` |
| `mismatch` | `true` or `false` | equal `mismatch` |
| `awaiting` | `check` or `verdict` | runs waiting for that signal, defined below |

`awaiting=check`: the run's state is `completed`, its `result` is null, it is
the claimant run of an `in_review` ticket, it has a machine check command,
and it has no check result.

`awaiting=verdict`: the run's state is `completed`, its `result` is null, it
is the claimant run of an `in_review` ticket, `requires_verdict` is true, it
has no verdict, and either it has no machine check command or its check
result passed. A verifier therefore never spends tokens on a run whose
cheaper machine check is still open.

Behaviour:

- The `usage` object is defined in 8.1. Wherever it is accepted it is merged into the run before anything else happens.
- `heartbeat` sets `last_heartbeat_at` and merges `usage`. It appends no event.
- `usage` is accepted in every run state, so a harness can deliver its numbers after a timeout, a cancel, or a completion made through MCP. On a run that is not `running` it then runs the verification roll-up again (8.5).
- `complete` and `fail` follow 4.2 and 4.4.
- `release` by a person is the way to free a ticket from a harness that is known to be stuck, without waiting for the timeout.
- `verify` sets every `failed` generation of the run back to `pending` with `attempts = 0` and `next_attempt_at` now, then runs the roll-up (8.5).
- A client that repeats `complete`, `fail` or `release` after a lost response gets 409 `run_not_running`. When `details.state` is the state the client intended, the first call succeeded.

### 5.6 Signals: check results and verdicts

| endpoint | who | request | success | specific errors |
|---|---|---|---|---|
| `POST /runs/{id}/check-result` | runner, member+ | `{"exit_code": integer, "output_tail": string or absent}` | 201 `{"check_result": check result, "ticket": ticket, "run": run}` | 403 `self_verification`; 409 `not_in_review`, `check_not_defined`, `check_exists` |
| `POST /runs/{id}/handoff` | verifier, member+ | `{"reason": string, 1-2000}` | 200 `{"ticket": ticket, "run": run}`; the ticket stays `in_review`, the run records `handoff_reason`, `handed_off_by`, `handed_off_at`, and a `handed_off` event is appended (D29) | 403 `self_verification`; 409 `not_in_review` (no verdict awaited), `handoff_exists` |
| `POST /runs/{id}/verdict` | verifier, member+ | `{"passed": boolean, "score": number or absent, "notes": string or absent}`; an absent or null score takes the run's `confidence` (D26) | 201 `{"verdict": verdict, "ticket": ticket, "run": run}` | 403 `self_verification`; 409 `not_in_review`, `verdict_exists` |

- The runner or verifier is the authenticated principal. No request field names it (D13).
- The store sets `check_results.passed` from `exit_code` (3.11).
- The runner executes `runs.machine_check_command`, the copy on the run, not the ticket's current value (D15).
- Acceptance rules and the resulting ticket status follow 4.4. The response carries the ticket and run after the done rule ran.

### 5.7 Agents, endpoints and prices

| endpoint | who | request | success | specific errors |
|---|---|---|---|---|
| `GET /agents` | any | `?role=&is_active=`; paginated | 200 page of agents | |
| `POST /agents` | global admin+ | body below | 201 agent | 409 `name_taken` |
| `GET /agents/{id}` | any | | 200 agent | |
| `PATCH /agents/{id}` | global admin+ | any body field below except `name` and `role` | 200 agent | |
| `GET /endpoints` | any | paginated | 200 page of endpoints | |
| `POST /endpoints` | global admin+ | body below | 201 endpoint | 409 `name_taken` |
| `GET /endpoints/{id}` | any | | 200 endpoint | |
| `PATCH /endpoints/{id}` | global admin+ | any body field below except `name` and `kind` | 200 endpoint | |
| `GET /endpoints/{id}/prices` | any | | 200 `{"items": [price]}`, all rows, ordered by `model` | |
| `PUT /endpoints/{id}/prices` | global admin+ | price body below | 200 price | |
| `DELETE /endpoints/{id}/prices/{price_id}` | global admin+ | | 200 `{"deleted": true}` | |

Agents and endpoints are never deleted; set `is_active` to false instead.
`{id}` for an agent or endpoint accepts the id or the name.

Agent body:

| field | type | create | rule |
|---|---|---|---|
| `name` | string | required | 2.10 |
| `role` | string | optional, default `worker` | 2.9 |
| `endpoint_id` | string or null | required when `role` is `worker` | an existing endpoint |
| `model` | string or null | required when `role` is `worker` | the model the agent asks for |
| `parameters` | object | optional, default `{}` | 2.10; stored normalized, hashed per 3.14 |
| `tools` | array of strings | optional, default empty | 2.10 |
| `tier` | integer | optional, default 2 | D14 |
| `is_active` | boolean | optional, default true | |

Endpoint body:

| field | type | create | rule |
|---|---|---|---|
| `name` | string | required | 2.10 |
| `kind` | string | required | `cloud` or `local` |
| `base_url` | string or null | optional | |
| `provider_api` | string | optional, default `none` | must be `none` when `kind` is `local` |
| `per_gpu_hour_usd` | number or null | required when `kind` is `local` | 0 or greater (D8) |
| `gpu_count` | integer | optional, default 1 | 1 or greater |
| `is_active` | boolean | optional, default true | |

Price body: `model` (string, required), `input_per_mtok` (number, required),
`output_per_mtok` (number, required), `cache_read_per_mtok` (number, optional,
default 0). All three rates are 0 or greater. `PUT` inserts the price for
that endpoint and model, or replaces the rates when the pair already exists.
Price changes never alter the stored cost of finished runs.

### 5.8 Reports

| endpoint | who | request | success |
|---|---|---|---|
| `GET /reports/cost` | any | query parameters of 9.1 | 200 report object of 9.3 |
| `GET /reports/reconciliation` | global admin+ | query parameters of 9.7 | 200 reconciliation object of 9.7 |

A user's report covers only the projects that user can see. An agent's
report covers all projects.

### 5.9 Events

| endpoint | who | request | success |
|---|---|---|---|
| `GET /events` | any | `?after=&project_id=&limit=` | 200 `{"items": [event], "next_after": integer}` |

This is the feed that replaces a message broker (D18).

- `after` is an integer, default 0, or the word `latest`. With an integer, the response holds events with `seq` greater than `after`, in ascending `seq` order, at most `limit` of them (default 50, maximum 200).
- `next_after` is the `seq` of the last event returned, or the request's `after` when no event was returned. A client stores it and sends it as `after` next time.
- With `after=latest` the response has no items and `next_after` is the highest `seq` in the table, or 0 when the table is empty. A client that does not want history starts this way.
- `project_id` narrows the feed to one project. A user receives only events of projects that user can see.
- The guarantee of 3.12 means a client never misses an event by polling this way.

### 5.10 Auth, tokens and users

| endpoint | who | request | success | specific errors |
|---|---|---|---|---|
| `POST /auth/login` | public | `{"email": string, "password": string}` | 200 `{"token": string, "expires_at": timestamp, "user": user}` | 401 `invalid_credentials` |
| `POST /auth/logout` | any | `{}` | 200 `{"ok": true}` | |
| `GET /auth/me` | any | | 200 `{"principal": string, "user": user or null, "agent": agent or null}` | |
| `GET /auth/tokens` | any | `?principal=`; paginated | 200 page of tokens | |
| `POST /auth/tokens` | any user | `{"principal": string or absent, "name": string, "expires_at": timestamp or absent}` | 201 `{"token": string, "record": token}` | |
| `DELETE /auth/tokens/{id}` | any user | | 200 `{"revoked": true}` | |
| `GET /users` | global admin+ | paginated | 200 page of users | |
| `POST /users` | global admin+ | `{"email", "display_name", "password", "role"}`, all required | 201 user | 409 `email_taken` |
| `GET /users/{id}` | global admin+, self | | 200 user | |
| `PATCH /users/{id}` | global admin+, self | any of `display_name`, `password`, `current_password`, `role`, `is_active` | 200 user | 409 `last_owner` |

- `login` creates a token of kind `session` (11.2). `logout` revokes the token that made the request.
- `GET /auth/me` is how a harness learns its own agent id, role and tier.
- The token string appears only in the responses of `login` and `POST /auth/tokens`. It cannot be read again.
- The rules for who may create, list and revoke which tokens, and who may change which user, are in 11.5.

### 5.11 Health

These two are outside `/api/v1` and need no token.

| endpoint | success | failure |
|---|---|---|
| `GET /healthz` | 200 `{"status": "ok"}` whenever the process is running | none |
| `GET /readyz` | 200 `{"status": "ready"}` when a `SELECT 1` succeeds and every migration is applied | 503 `not_ready` |
