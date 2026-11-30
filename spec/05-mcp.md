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
