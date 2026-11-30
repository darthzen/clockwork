# Decisions — Clockwork

The project owner's decisions. They are fixed. Where the spec disagrees, this file wins.
Sources: owner interview 2026-11-24 (D1), owner interview 2026-11-30 (D2–D10), owner review of the first locked draft 2026-11-30 (D3 and D9 amended, D11–D18 added), owner decisions 2026-11-30 (D19–D23), owner decision 2026-11-30 to build (D2 amended).

- **D1 Scope.** A standalone ticket store, a brand-new service. It does not dispatch work. Its API lets a separate dispatcher list, claim, complete, fail and block tickets.
- **D2 Deliverable (amended 2026-11-30).** A locked spec, then the implementation, built from the spec one work package at a time (section 14) in this repository beside the spec. *Before the amendment: "A locked spec only. No implementation now."*
- **D3 Storage (amended 2026-11-30).** PostgreSQL only in v1. All access goes through a storage interface. v1 does not ship a second database driver; a contract-test suite written against the storage interface is the proof any later driver must pass. *Before the amendment: SQLite in v1 with portable SQL, Postgres later.*
- **D4 Users.** Multi-user in v1: users, roles, per-project permissions. Each agent authenticates with its own credential. Every record carries who created it and who acted.
- **D5 Runs.** A ticket has many runs; every attempt is kept. Each run records: agent, provider, model requested, model actually used, every sampling parameter (temperature, top_p, top_k, min_p, max output tokens, reasoning effort, and room for others), tokens (input, output, cache read), cost, latency, rounds, outcome, error.
- **D6 Success.** Three separate signals, all stored per run:
  1. the ticket's acceptance criteria (text);
  2. an optional machine check: a command or test whose exit code decides pass or fail;
  3. an independent verdict: a verifier that is not the worker (another agent, Jev, or a person) records pass/fail and a score against the acceptance criteria.
  The worker's own claim of success is recorded and is never enough by itself.
- **D7 Run data source.** Reported and verified. The agent or dispatcher reports model, parameters and usage when a run ends. For OpenRouter runs the store also fetches the generation record, to capture the real model behind auto-routing and the billed cost. Both the reported and the verified values are kept, and a mismatch is flagged.
- **D8 Local model cost.** Each local endpoint has a configured $/GPU-hour rate. Run cost = measured inference time × rate. A shadow $/million-token price is derived from the rate ÷ measured throughput, so local and cloud runs compare on the same axis. Both figures are stored.
- **D9 Interfaces in v1 (amended 2026-11-30).** REST API, MCP server, web UI (ticket views plus cost-performance dashboards). No CLI. The web UI exists so a person can see what is going on and manage tickets; people do not work tickets through it. A kanban board is a possible layout and is not the assumed primary view. *Before the amendment: "ticket board plus cost-performance dashboards".*
- **D10 Purpose.** Know what is being done, whether it is done right, and what it actually costs per task by model and parameters. Cost-performance reports are a first-class feature: cost, latency and verdicts by model, parameter set, agent, project and ticket type.
- **D11 Implementer.** The spec must be detailed enough that a qwen3.8:27b-class model can implement it successfully and accurately. This is the bar for calling the spec locked.
- **D12 Verification policy.** Each project has a default, and each ticket can override it. An independent verdict is required by default. The store closes a ticket itself the moment every required signal has passed; no person has to approve or close it.
- **D13 Agent permissions.** Agents read everything, create tickets and comments, and operate their own runs. An agent cannot edit a ticket it holds. The verifier runs outside the store: the store lists the runs waiting for a verdict and rejects a verdict that comes from the worker's own credential.
- **D14 Retries and tiers.** A ticket gets 5 attempts. After the fifth failed attempt it is marked as needing a higher-level model. Model tiers run 1 to 4, anchored as Haiku-class 1, Sonnet-class 2, Opus-class 3, Fable-class 4. qwen3.8:27b is scored tier 2, and tier 2 is the default for new tickets. The qwen score is a conservative starting point and is revisited against the store's own pass-rate data.
- **D15 Machine checks.** A runner executes the check command and reports the exit code and output tail. The store never executes commands.
- **D16 Project isolation.** A `none` role exists, so a project can be hidden from a user.
- **D17 Stack.** Python: FastAPI, Pydantic, psycopg 3 with synchronous handlers, the official MCP Python SDK, server-rendered pages with htmx, pytest, on a SUSE BCI Python base image. The service must be ready for others to adopt at scale, which it meets by running as stateless replicas on PostgreSQL. Go was considered and declined: its speed advantage is not reached at this workload, and Python gives the D11 implementer better odds.
- **D18 Communication.** No messaging service or broker. All communication is HTTP: polling, an atomic claim-next call, and an ordered event feed.
- **D19 Ticket numbering.** Tickets are numbered per project. A ticket is shown as a ref made of the project key and the number, such as `PRJ-007`.
- **D20 Dependencies.** `depends_on` is recorded and is enforced at claim time only: a ticket cannot be claimed until everything it depends on is `done`. Completion is never blocked by a dependency.
- **D21 Cost mismatch threshold.** A run is flagged when its reported cost and its verified cost differ by more than 5% of the verified cost.
- **D22 Heartbeat and timeouts.** A running run sends a heartbeat at least every 30 seconds. A run is abandoned after 120 seconds of silence. 5 timeouts send a ticket to `needs_human`.
- **D23 License.** GPL-3.0-only for now. The owner may later loosen it to Apache-2.0, and starts strict because a license can be loosened later more easily than tightened.
