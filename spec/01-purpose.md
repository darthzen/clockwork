## 1. Purpose and Non-Goals

### 1.1 Purpose

Clockwork is a standalone ticket store for work done by AI agents (D1). It
answers three questions (D10): what is being done, whether it is done right,
and what it actually costs per task by model and parameters. Cost-performance
reports are a first-class feature.

The store holds projects, tickets, agents, model endpoints, prices, runs,
machine-check results, verdicts, users and tokens. It does not decide which
agent works which ticket and it never runs an agent or a command (D1, D15).
A separate dispatcher claims tickets, runs agents and reports back over HTTP
(D18).

This document is the deliverable (D2). It is written so that a
qwen3.8:27b-class model can implement it one work package at a time (D11).

### 1.2 Non-Goals

- No dispatch or routing of work (D1).
- No execution of machine checks or any other command by the store (D15).
- No CLI in v1 (D9).
- No messaging service, broker, webhooks or server-push in v1 (D18).
- No second database driver in v1 (D3).
- No people working tickets through the web UI: no claim, complete or fail buttons (D9).
- No CI/CD semantics: a ticket is a unit of agent work, not a build.
- No billing to third parties; cost is measured and reported, not invoiced.
- No full-text search.
- No hard deletes of tickets, runs, agents, endpoints or users. Records are cancelled, archived or deactivated, so every attempt stays on record (D5).
- No custom roles, no custom ticket statuses, no custom fields beyond `metadata`.

### 1.3 Components

One Python process (D17) serves everything:

| part | path prefix | section |
|---|---|---|
| REST API | `/api/v1` | 5 |
| MCP endpoint | `/mcp` | 6 |
| Web UI | `/ui` | 7 |
| Health probes | `/healthz`, `/readyz` | 5 |
| Background job: heartbeat sweeper | none | 4 |
| Background job: cost verification | none | 8 |

All state lives in PostgreSQL (D3). The process keeps nothing in memory
between requests, so any number of replicas can run behind a load balancer
(D17).

### 1.4 Who talks to the store

| actor | credential | what it does |
|---|---|---|
| person | user session or user API token | creates and edits tickets, watches progress, records verdicts, manages agents, endpoints, users |
| worker harness | token of an agent with role `worker` | claims tickets, sends heartbeats and usage, completes, fails or releases runs |
| worker model | same agent token, through MCP | reads tickets, comments, creates follow-up tickets, reports its result |
| verifier | token of an agent with role `verifier`, or a user | records the independent verdict on another agent's run |
| check runner | token of an agent with role `runner`, or a user | executes the machine check outside the store and records the result |

The harness is the program that runs the model. The harness, never the model,
owns heartbeats and usage numbers, because a model does not know its own token
counts and cannot keep a timer (section 12).
