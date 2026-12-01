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

The sixteen work packages of section 14 are implemented. The acceptance criteria of section 15 are proven by the test suite. Decisions D1–D23 are fixed.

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

## Configuration

All configuration is environment variables, read once at start-up; a missing required variable or a value that does not parse stops the process with a message naming the variable.

| variable | default | meaning |
|---|---|---|
| `CLOCKWORK_DATABASE_URL` | required | PostgreSQL connection string |
| `CLOCKWORK_DB_POOL_MIN` | 2 | minimum pooled connections |
| `CLOCKWORK_DB_POOL_MAX` | 10 | maximum pooled connections |
| `CLOCKWORK_BOOTSTRAP_EMAIL` | none | first owner's email (11.6) |
| `CLOCKWORK_BOOTSTRAP_PASSWORD` | none | first owner's password (11.6) |
| `CLOCKWORK_SESSION_TTL_HOURS` | 168 | lifetime of a session token |
| `CLOCKWORK_COOKIE_SECURE` | false | add `Secure` to the session cookie; set true behind HTTPS |
| `CLOCKWORK_HEARTBEAT_TIMEOUT_SECONDS` | 120 | silence after which a run is abandoned (4.5) |
| `CLOCKWORK_SWEEP_INTERVAL_SECONDS` | 15 | pause between sweeper passes |
| `CLOCKWORK_VERIFY_INTERVAL_SECONDS` | 5 | pause between verification passes |
| `CLOCKWORK_JOBS_ENABLED` | true | run the two background jobs in this process (13.7) |
| `CLOCKWORK_OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | base URL for generation records (8.5) |
| `CLOCKWORK_PROVIDER_KEY_<NAME>` | none | provider API key for one endpoint |
| `CLOCKWORK_LOG_LEVEL` | info | Python logging level |

Booleans accept `true` and `false`, in any letter case.

The provider key of an endpoint is read from the variable named
`CLOCKWORK_PROVIDER_KEY_` followed by the endpoint's `name` in upper case
with every character that is not a letter or digit replaced by an
underscore. The endpoint `openrouter-main` uses
`CLOCKWORK_PROVIDER_KEY_OPENROUTER_MAIN`. Keys are never written to the
database, to a response, or to a log.

The listen address and port are arguments of the `uvicorn` command (13.8),
not settings.

## Running

Build the image:

```
podman build -t clockwork .
```

Run it:

```
podman run -p 8080:8080 \
  -e CLOCKWORK_DATABASE_URL=postgresql://user:password@db.example.com:5432/clockwork \
  -e CLOCKWORK_BOOTSTRAP_EMAIL=owner@example.com \
  -e CLOCKWORK_BOOTSTRAP_PASSWORD=change-me-please \
  clockwork
```

Or, without a container, after `pip install -r requirements.txt`:

```
python3 -m uvicorn clockwork.main:app --host 0.0.0.0 --port 8080
```

- PostgreSQL 16 or newer.
- At start-up the service applies the migrations and, when the `users` table is empty and both bootstrap variables are set, creates the first owner.
- `/healthz` is the liveness probe and `/readyz` the readiness probe.
- The service speaks plain HTTP on port 8080; TLS, host filtering and rate limiting belong to the reverse proxy.
- Logs go to standard output.
- The two background jobs run in every replica; `CLOCKWORK_JOBS_ENABLED=false` switches them off.
- The REST API is under `/api/v1`, with its OpenAPI document at `/api/v1/openapi.json`.
- The MCP server is at `/mcp/` and the web UI at `/ui/`.
- The service is ready when `/readyz` answers; `/healthz` answers once the process is up.

## Testing

The tests need a real PostgreSQL. `CLOCKWORK_TEST_DATABASE_URL` names an empty database the tests may wipe. Start one:

```
podman run --rm -e POSTGRES_PASSWORD=test -p 5432:5432 docker.io/library/postgres:17
```

Then:

```
python3 -m compileall -q clockwork
python3 -m pytest -q
```

## License

GNU General Public License, version 3 only (SPDX: GPL-3.0-only). See `LICENSE`.
