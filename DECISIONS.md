# Decisions — Clockwork

The project owner's decisions. They are fixed. Where the earlier draft disagrees, this file wins.
Sources: owner interview 2026-11-24 (D1), owner interview 2026-11-30 (D2–D10).

- **D1 Scope.** A standalone ticket store, a brand-new service. It does not dispatch work. Its API lets a separate dispatcher list, claim, complete, fail and block tickets.
- **D2 Deliverable.** A locked spec only. No implementation now.
- **D3 Storage.** SQLite in v1. All access goes through a storage interface and portable SQL, so moving to a database built for many concurrent users (Postgres class) is a migration and a new driver, with no change above the interface.
- **D4 Users.** Multi-user in v1: users, roles, per-project permissions. Each agent authenticates with its own credential. Every record carries who created it and who acted.
- **D5 Runs.** A ticket has many runs; every attempt is kept. Each run records: agent, provider, model requested, model actually used, every sampling parameter (temperature, top_p, top_k, min_p, max output tokens, reasoning effort, and room for others), tokens (input, output, cache read), cost, latency, rounds, outcome, error.
- **D6 Success.** Three separate signals, all stored per run:
  1. the ticket's acceptance criteria (text);
  2. an optional machine check: a command or test whose exit code decides pass or fail;
  3. an independent verdict: a verifier that is not the worker (another agent, Jev, or a person) records pass/fail and a score against the acceptance criteria.
  The worker's own claim of success is recorded and is never enough by itself.
- **D7 Run data source.** Reported and verified. The agent or dispatcher reports model, parameters and usage when a run ends. For OpenRouter runs the store also fetches the generation record, to capture the real model behind auto-routing and the billed cost. Both the reported and the verified values are kept, and a mismatch is flagged.
- **D8 Local model cost.** Each local endpoint has a configured $/GPU-hour rate. Run cost = measured inference time × rate. A shadow $/million-token price is derived from the rate ÷ measured throughput, so local and cloud runs compare on the same axis. Both figures are stored.
- **D9 Interfaces in v1.** REST API, MCP server, web UI (ticket board plus cost-performance dashboards). No CLI.
- **D10 Purpose.** Know what is being done, whether it is done right, and what it actually costs per task by model and parameters. Cost-performance reports are a first-class feature: cost, latency and verdicts by model, parameter set, agent, project and ticket type.

## Not decided by the owner

The spec proposes an answer for each and lists it under "Open Decisions":
ticket numbering (per-project or global), whether the store enforces `depends_on`, polling versus webhooks for dispatchers, how machine checks are executed safely (the store runs them, or a runner reports the result).
