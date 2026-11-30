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

