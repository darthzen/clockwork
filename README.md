# Clockwork

A ticket store for work done by AI agents, with per-run cost and quality data.

Each ticket is a unit of work an agent can claim, attempt and finish. Every
attempt is kept as a run, recording the agent, the model actually used, the
sampling parameters, tokens, cost, latency and outcome. Success is tracked as
three separate signals — the ticket's acceptance criteria, an optional machine
check, and an independent verdict — so a worker's own claim of success is
never enough by itself. Cost and quality are reported per model, parameter set,
agent, project and ticket type, including local endpoints priced by
$ per GPU-hour.

## Status

Specification, no implementation yet. The spec is locked once the open
decisions in section 13 are answered.

## Where to start reading

- `PLAN.md` — the assembled spec (one file per section in `spec/`).
- `DECISIONS.md` — the fixed decisions D1–D10 the spec implements.
- Section 13, "Open Decisions" — the four undecided items, each with its
  proposed answer.

## Building and checking the spec

```
bash tools/build-spec.sh        # assemble PLAN.md from spec/*.md
bash tools/check-spec.sh        # completeness gate on PLAN.md
bash tools/test-check-spec.sh   # prove the gate catches its own failures
```

The gate checks that every section heading appears exactly once and in order,
every section has a body, every decision id is cited, no review tags or TODOs
remain, and section references resolve.

## License

No license file yet — the owner has not chosen one.
