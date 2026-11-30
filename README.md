# Clockwork

A ticket store for work done by AI agents, with per-run cost and quality data.

Each ticket is a unit of work an agent can claim, attempt and finish. Every
attempt is kept as a run, recording the agent, the model actually used, the
sampling parameters, tokens, cost, latency and outcome. Success is tracked as
three separate signals — the ticket's acceptance criteria, an optional machine
check, and an independent verdict — so a worker's own claim of success is
never enough by itself. A ticket that keeps failing is escalated to a
stronger model tier. Cost and quality are reported per model, parameter set,
agent, project and ticket type, including local endpoints priced by
$ per GPU-hour.

Clockwork stores and judges; it does not dispatch. A separate dispatcher
claims tickets and runs agents over plain HTTP.

## Status

Specification locked; implementation in progress, one work package per pull request (section 14). Decisions D1–D23 are fixed. The spec is
written to be implemented one work package at a time by a mid-size local
model, so it carries the schema, the state machines, reference code and test
vectors rather than leaving them to the implementer.

## Where to start reading

- `DECISIONS.md` — the fixed decisions D1–D23 the spec implements.
- `PLAN.md` — the assembled spec. One file per section lives in `spec/`.
  - Sections 1–2: purpose and the conventions every other section relies on.
  - Sections 3–4: the PostgreSQL schema and the ticket and run state machines.
  - Sections 5–7: REST API, MCP tools, web UI.
  - Sections 8–9: cost computation, verification and reports.
  - Sections 10–13: storage interface, permissions, client contracts, stack and layout.
  - Section 14: the sixteen work packages, in build order.
  - Section 15: the acceptance criteria, one automated test each.
  - Section 16: open items. None blocks the build.

## Stack the spec fixes

Python with FastAPI, Pydantic, psycopg 3 and the official MCP Python SDK;
PostgreSQL; server-rendered pages with htmx; pytest; a SUSE BCI Python base
image. Exact versions are pinned in section 13.

## How the spec was checked

- The SQL in the spec (schema, claim query, numbering, report query) was executed on PostgreSQL 19, using the embedded PGlite build.
- The reference Python (storage operations, migrations, the done rule, retries and escalation, the heartbeat sweeper, cost computation, verification and mismatch rules) was extracted from the spec and run against that database with the pinned library versions.
- The MCP server wiring and the FastAPI error handling were run against the pinned versions.
- The worked cost examples and the expected report output were computed by that code, not by hand.

Section 16 lists what could not be verified this way.

## Building and checking the spec

```
bash tools/build-spec.sh        # assemble PLAN.md from spec/*.md
bash tools/check-spec.sh        # completeness gate on PLAN.md
bash tools/test-check-spec.sh   # prove the gate catches its own failures
```

The gate checks that every section heading appears exactly once and in order,
every section has a body, every decision id is cited, no review tags or TODOs
remain, code fences are balanced, section references resolve, and `PLAN.md`
matches what the build produces.

## License

GNU General Public License, version 3 only (SPDX: GPL-3.0-only). See `LICENSE`.
