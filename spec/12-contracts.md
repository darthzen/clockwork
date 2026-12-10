## 12. Worker, Verifier and Runner Contracts

The dispatcher, the verifier and the check runner are programs outside this
service (D1, D13, D15). This section is their contract. They use only HTTP
(D18): they poll, and nothing is pushed to them.

### 12.1 Worker harness

The harness is the program that runs a worker model. It holds the token of
one agent with role `worker`. Its loop:

1. Learn who it is: `GET /auth/me` once at start.
2. Ask for work: `POST /claims/next`. On 204 wait 5 seconds or longer and ask again. On 200 it holds a ticket and a run.
3. Start a timer that calls `POST /runs/{id}/heartbeat` every 30 seconds for as long as the run lasts. The timer runs on its own thread or task, independent of the model call, because one model call can last longer than the timeout. Each heartbeat should carry the usage so far.
4. Give the model the ticket: title, description, acceptance criteria, and the summaries, errors and verdict notes of earlier runs from `GET /tickets/{id}`, so a retry learns from the last attempt.
5. End the run with exactly one of:

| situation | call | counted as a failed attempt |
|---|---|---|
| the model says the work is done | `POST /runs/{id}/complete` with `result_summary`, `artifacts`, final `usage`, and its `confidence` 0 to 100 when it has one (D26) | decided by the signals (4.4) |
| the model could not do the work | `POST /runs/{id}/fail` with `error`, final `usage` | yes |
| the harness cannot continue for a reason that says nothing about the model: provider outage, rate limit, shutdown | `POST /runs/{id}/release` with `reason`, final `usage` | no |
| the ticket needs a person or another ticket first | `POST /tickets/{id}/block` with `reason`, final `usage` | no |

6. Stop the heartbeat timer and go back to step 2.

Rules:

- The final `usage` holds totals for the whole run: every model call, every generation id (8.1).
- A heartbeat that answers 409 `run_not_running` means the run was ended from outside: a timeout, a cancel, or a person's release. The harness stops the model, sends what usage it has with `POST /runs/{id}/usage`, and returns to step 2.
- After a crash, the harness finds runs it left behind with `GET /runs?agent_id=me&state=running` and releases them.
- `claim next` already applies tier, assignee, dependency and project rules; the harness does not re-check them.
- A dispatcher that serves several agents runs this loop once per agent token. To keep an expensive agent for escalated work only, it passes `min_tier_at_least`.

### 12.2 Model-driven variant

A model with MCP access can call `claim_next`, `complete_run`, `fail_run`,
`release_run` and `block_ticket` itself (6.3). The harness still owns the
two things a model cannot do:

- heartbeats: after every tool call, or on a short timer, the harness checks `GET /runs?agent_id=me&state=running` and starts the heartbeat timer for any run it finds;
- usage: when the run ends, the harness sends the totals with `POST /runs/{id}/usage`. This endpoint accepts a run in any state, so it works after the model called `complete_run`.

### 12.3 Verifier

A verifier holds the token of an agent with role `verifier`, or is a person.
Its loop:

1. Find work: `GET /runs?awaiting=verdict`. On an empty page wait 10 seconds or longer.
2. For each run, read `GET /runs/{id}`: the `acceptance_criteria` copy on the run, the `result_summary` and the `artifacts`.
3. Judge the work against the acceptance criteria and record `POST /runs/{id}/verdict` with `passed`, a `score` from 0 to 100 only when the verifier has its own, and `notes` that say what was wrong when it failed. The notes are what the next attempt reads.
4. Treat 409 `verdict_exists` and 409 `not_in_review` as "someone else handled it" and move on.

A verifier that returns a probability, such as Jev, maps it to `score` as the
probability times 100 and sets `passed` by its own threshold.

### 12.4 Check runner

A check runner holds the token of an agent with role `runner`. It runs where
the worker's files are, because the command usually needs them (D15). Its
loop:

1. Find work: `GET /runs?awaiting=check`. On an empty page wait 10 seconds or longer.
2. Execute the run's `machine_check_command` in the worker's working directory, with a time limit of its own choosing.
3. Record `POST /runs/{id}/check-result` with the command's `exit_code` and the last part of its combined output as `output_tail`. A command that hits the time limit is recorded with exit code 124.
4. Treat 409 `check_exists` and 409 `not_in_review` as "someone else handled it".

The store never sees the working directory or any secret the command needs.

### 12.5 Following changes

A program that wants to react to changes, instead of polling list
endpoints, polls the event feed: `GET /events?after=<last seq>` (5.9), once
at start with `after=latest`. Each event names its ticket, run and kind. The
feed is ordered and complete, so one cheap call per interval replaces a
message broker (D18).
