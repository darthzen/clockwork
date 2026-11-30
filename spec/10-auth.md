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
