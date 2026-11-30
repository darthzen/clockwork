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
