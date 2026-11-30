## 13. Open Decisions

The four items DECISIONS.md leaves undecided, plus two the spec raises. Each has
its proposed answer.

### 13.1 Ticket numbering: per-project or global?
Proposed: per-project sequential (PRJ-001). It matches how tickets are read
out loud and keeps each project's history independent. Cost: the same number
can exist in two projects, so the human id is always key-number.

### 13.2 Enforce depends_on or just record it?
Proposed: record only in v1. Enforcement means the store blocks a
completion on an unfinished dependency, which couples the store to work it
does not own (D1). The dispatcher can check before claiming.

### 13.3 Polling or webhooks for dispatchers?
Proposed: polling in v1, with the claim endpoint's 409 making races safe.
Webhooks add a delivery-retry problem for one subscriber class; add them
when a second dispatcher exists.

### 13.4 Who runs machine checks: the store or a runner?
Proposed: a runner reports the result. The check command often needs the
agent's working tree and secrets; the store should not hold those. The store
stores the command, the exit code and the output tail (2.9).

### 13.5 Mismatch threshold (Proposed)
Proposed: flag when reported and verified cost differ by more than 5%, or
when the model differs at all. One threshold keeps the flag meaningful
without a per-endpoint config.

### 13.6 Heartbeat timeout (Proposed)
Proposed: 2 minutes of silence marks a run abandoned, heartbeat cadence 30
seconds. Long enough for a slow tool call, short enough that a dead process
does not hold a ticket.
