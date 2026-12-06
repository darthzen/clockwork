## 4. State Machines

The store enforces every rule in this section. No endpoint writes a ticket
status or a run state directly; statuses change only through the actions in
4.2.

### 4.1 Ticket statuses

| status | meaning | `claimant_run_id` |
|---|---|---|
| `open` | waiting to be claimed | null |
| `in_progress` | an agent is working; exactly one run is `running` | that run |
| `in_review` | the worker reported completion; waiting for the required signals | the completed run |
| `blocked` | paused for a stated reason until a person unblocks it | null |
| `done` | every required signal passed; the store closed it (D12) | the run that passed |
| `needs_human` | retries are exhausted and no stronger model is available, or timeouts repeated (D14) | null |
| `cancelled` | a person withdrew the ticket | null |

There is no `failed` status. A failed attempt returns the ticket to `open`
for another attempt, until the rules in 4.4 send it to `needs_human`.

### 4.2 Ticket actions and transitions

Each row is one action. An action from a status that is not listed for it is
409 `invalid_transition`, except where the row names another code. "Who"
uses the permissions of 11.4.

| action | endpoint | from | who | to | effect on the run | other effects |
|---|---|---|---|---|---|---|
| create | `POST /projects/{id}/tickets` | none | member+, worker | `open` | none | 4.8 |
| claim | `POST /tickets/{id}/claim`, `POST /claims/next` | `open` | worker | `in_progress` | new run, `running` | guards in 4.6; other status is 409 `ticket_not_open` |
| complete | `POST /runs/{id}/complete` | `in_progress` | the run's agent | `in_review`, then 4.4 decides | `completed` | `success_claimed = true` |
| fail | `POST /runs/{id}/fail` | `in_progress` | the run's agent | per 4.4 (counted failure) | `failed` | `success_claimed = false` |
| release | `POST /runs/{id}/release` | `in_progress` | the run's agent, member+ | `open` | `released` | no counter changes |
| block (holder) | `POST /tickets/{id}/block` | `in_progress` | the run's agent, member+ | `blocked` | `released` | `blocked_reason` set |
| block (idle) | `POST /tickets/{id}/block` | `open` | member+ | `blocked` | none | `blocked_reason` set |
| unblock | `POST /tickets/{id}/unblock` | `blocked` | member+ | `open` | none | `blocked_reason` cleared |
| record check result | `POST /runs/{id}/check-result` | `in_review` | runner, member+ | per 4.4 | `result` may be set | other status is 409 `not_in_review` |
| record verdict | `POST /runs/{id}/verdict` | `in_review` | verifier, member+ | per 4.4 | `result` may be set | other status is 409 `not_in_review` |
| heartbeat timeout | sweeper (4.5) | `in_progress` | system | per 4.5 | `abandoned` | `timeout_count` plus 1 |
| cancel | `POST /tickets/{id}/cancel` | `open`, `in_progress`, `in_review`, `blocked`, `needs_human` | member+ | `cancelled` | a `running` run becomes `released` | `claimant_run_id` cleared |
| reopen | `POST /tickets/{id}/reopen` | `done`, `needs_human`, `cancelled` | member+ | `open` | none | `attempt_count = 0`, `timeout_count = 0`, `completed_at` and `claimant_run_id` cleared; `min_tier` kept |

Every action appends its event (3.12) in the same transaction.

Editing a ticket with `PATCH /tickets/{id}` never changes its status and is
allowed in every status.

### 4.3 Run states

```
create (claim) ──> running ──> completed   worker called complete
                      ├──────> failed      worker called fail
                      ├──────> released    release, block, or cancel while running
                      └──────> abandoned   no heartbeat for the timeout period
```

- `running` is the only state with outgoing transitions. A run action on a run in any other state is 409 `run_not_running`, with the current state in `details`.
- `completed` means the worker claims success. It does not mean the work is right; `result` records that (4.4).
- `released` means the attempt ended without a judgment on the model: the harness gave the ticket back, the ticket was blocked, or a person cancelled it. Released runs are not counted as failed attempts. `release_reason` holds the reason text: the caller's `reason` for release, `blocked: ` plus the reason for block, and `cancelled` for cancel.
- `abandoned` means the harness stopped sending heartbeats.
- When a run leaves `running`, `finished_at` is set and the verification roll-up of 8.5 runs.
- A harness that gets 409 `run_not_running` stops work on that run. It may still send its final usage with `POST /runs/{id}/usage`, which is accepted in every state (8.1).

### 4.4 Signals, the done rule, retries and escalation

A run carries its own copy of the judging rules, taken from the ticket at
claim time (3.9):

- the machine check is required when `runs.machine_check_command` is not null;
- the verdict is required when `runs.requires_verdict` is true.

A signal is accepted only when all of these hold. They are checked in this
order and the first failure is returned:

1. the caller is not the run's own agent; else 403 `self_verification` (D6, D13);
2. the caller may record this kind of signal (11.4); else 403 `forbidden`;
3. the run's state is `completed`, the ticket's status is `in_review`, and the ticket's `claimant_run_id` is this run; else 409 `not_in_review`;
4. for a check result: the run has a machine check command, else 409 `check_not_defined`; and no check result exists yet, else 409 `check_exists`;
5. for a verdict: no verdict exists yet, else 409 `verdict_exists`.

A verdict may be recorded on a run that does not require one. It then counts
exactly like a required verdict.

The done rule (D12), evaluated after `complete` and after every accepted
signal:

- if any recorded signal failed, the run is rejected: a counted failure;
- else if every required signal is recorded, the run passed and the ticket is `done`;
- else the ticket stays `in_review`.

A ticket whose run requires neither signal becomes `done` at `complete`. That
only happens when a person set `requires_verdict` to false on a ticket with
no machine check (5.4).

A counted failure is one of: `fail` on a run, a failed check result, a failed
verdict. After the fifth counted failure at one tier (`max_attempts`,
default 5) the ticket needs a higher-level model (D14): `min_tier` rises to
the next tier that has an active worker agent, and counting starts again.
When no higher tier has an active worker agent, the ticket becomes
`needs_human`.

Reference code, file `clockwork/services/signals.py`. `tx` is the storage
transaction of section 10.

```python
def count_failure(tx, ticket: dict) -> tuple[dict, int | None]:
    """Apply one counted failure. Returns (updated ticket, new min_tier or None)."""
    attempts = ticket["attempt_count"] + 1
    changes = {"status": "open", "claimant_run_id": None, "attempt_count": attempts}
    escalated_to = None
    if attempts >= ticket["max_attempts"]:
        higher = tx.next_higher_tier(ticket["min_tier"])
        if higher is None:
            changes["status"] = "needs_human"
        else:
            changes["min_tier"] = higher
            changes["attempt_count"] = 0
            escalated_to = higher
    return tx.update("tickets", {"id": ticket["id"]}, changes), escalated_to


def evaluate_signals(tx, ticket: dict, run: dict) -> tuple[str, dict, int | None]:
    """Apply the done rule. Returns (outcome, updated ticket, new min_tier or None).

    outcome is "waiting", "passed" or "rejected".
    """
    check = tx.get("check_results", {"run_id": run["id"]})
    verdict = tx.get("verdicts", {"run_id": run["id"]})
    check_required = run["machine_check_command"] is not None
    verdict_required = run["requires_verdict"]

    if (check and not check["passed"]) or (verdict and not verdict["passed"]):
        tx.update("runs", {"id": run["id"]}, {"result": "rejected"})
        ticket, escalated_to = count_failure(tx, ticket)
        return "rejected", ticket, escalated_to

    if (check or not check_required) and (verdict or not verdict_required):
        tx.update("runs", {"id": run["id"]}, {"result": "passed"})
        ticket = tx.update("tickets", {"id": ticket["id"]},
                           {"status": "done", "completed_at": tx.now})
        return "passed", ticket, None

    return "waiting", ticket, None
```

`tx.next_higher_tier(min_tier)` returns the lowest `tier` above `min_tier`
among agents with `role = 'worker'` and `is_active = true`, or `None`.

The caller appends the action's event with the ticket status before and after,
and with `attempt_count` equal to the ticket's value after the action. When
`escalated_to` is not `None` the caller also appends an `escalated` event.

`fail` calls `count_failure` directly after setting the run to `failed`.

Worked example, default policy, agents at tiers 2 and 4 only:

| step | event | `attempt_count` | `min_tier` | status |
|---|---|---|---|---|
| 1 | tier-2 run fails | 1 | 2 | `open` |
| 2 to 4 | three more counted failures | 4 | 2 | `open` |
| 5 | fifth counted failure | 0 | 4 | `open`, `escalated` event, tier 3 skipped because it has no worker |
| 6 to 9 | four counted failures by the tier-4 agent | 4 | 4 | `open` |
| 10 | fifth counted failure at tier 4 | 5 | 4 | `needs_human` |

### 4.5 Heartbeats and timeouts

- The harness sends `POST /runs/{id}/heartbeat` at least every 30 seconds while the run is `running` (D22). Each heartbeat sets `last_heartbeat_at` to the server time.
- A `running` run whose `last_heartbeat_at` is older than `CLOCKWORK_HEARTBEAT_TIMEOUT_SECONDS` (default 120) has timed out.
- The sweeper job checks every `CLOCKWORK_SWEEP_INTERVAL_SECONDS` (default 15).
- A timeout is not a counted failure, because it says nothing about the model: the harness or its host died. The run becomes `abandoned` and `timeout_count` rises by 1.
- When `timeout_count` reaches 5 the ticket becomes `needs_human`; otherwise it returns to `open` (D22). `min_tier` does not change.
- A late `complete`, `fail`, `release` or `heartbeat` on the abandoned run is 409 `run_not_running`.

Reference code, file `clockwork/jobs.py`:

```python
MAX_TIMEOUTS = 5


def sweep_once(store, settings) -> int:
    """Abandon every running run whose heartbeat is too old. Returns the count."""
    with store.transaction("system") as tx:
        cutoff = tx.now - timedelta(seconds=settings.heartbeat_timeout_seconds)
        run_ids = tx.stale_running_run_ids(cutoff)
    abandoned = 0
    for run_id in run_ids:
        with store.transaction("system") as tx:
            run = tx.get("runs", {"id": run_id})
            ticket = tx.get("tickets", {"id": run["ticket_id"]}, for_update=True)
            run = tx.get("runs", {"id": run_id}, for_update=True)
            cutoff = tx.now - timedelta(seconds=settings.heartbeat_timeout_seconds)
            if run["state"] != "running" or run["last_heartbeat_at"] >= cutoff:
                continue  # another replica handled it, or a heartbeat arrived
            run = tx.update("runs", {"id": run_id},
                            {"state": "abandoned", "finished_at": tx.now})
            timeouts = ticket["timeout_count"] + 1
            status = "needs_human" if timeouts >= MAX_TIMEOUTS else "open"
            updated = tx.update("tickets", {"id": ticket["id"]},
                                {"status": status, "claimant_run_id": None,
                                 "timeout_count": timeouts})
            rollup_verification(tx, updated, run)  # 8.5
            tx.append_event(updated, "run_abandoned", run_id=run_id,
                            detail={"status_from": ticket["status"], "status_to": status,
                                    "timeout_count": timeouts})
            abandoned += 1
    return abandoned
```

The job needs no leader election. Two replicas that pick the same run
serialize on the ticket row lock, and the second one sees a state that is no
longer `running`.

### 4.6 Claim guards, readiness and dependencies

A ticket is ready when its status is `open` and every ticket it depends on
has status `done`. A dependency on a `cancelled` ticket keeps the dependent
ticket not ready until a person removes the dependency.

`POST /tickets/{id}/claim` checks, in this order, and returns the first failure:

| check | error |
|---|---|
| caller is an agent with role `worker` | 403 `forbidden` |
| `assignee_agent_id` is null or the caller | 403 `not_assignee` |
| agent `tier` is at least the ticket's `min_tier` | 403 `tier_too_low` |
| agent `is_active` | 409 `agent_inactive` |
| project status is `active` | 409 `project_not_active` |
| ticket status is `open` | 409 `ticket_not_open` |
| the ticket is ready | 409 `dependencies_unmet` |

The three 403 checks come first, in line with the general order of 2.7.

`POST /claims/next` applies the same guards as a filter and picks one ticket
for the caller. Reference SQL, used inside `tx.select_next_ticket`:

```sql
SELECT t.*
FROM tickets t
JOIN projects p ON p.id = t.project_id
WHERE t.status = 'open'
  AND p.status = 'active'
  AND t.min_tier <= %(agent_tier)s
  AND (t.assignee_agent_id IS NULL OR t.assignee_agent_id = %(agent_id)s)
  AND (%(project_id)s::text IS NULL OR t.project_id = %(project_id)s)
  AND (%(ticket_type)s::text IS NULL OR t.type = %(ticket_type)s)
  AND (%(min_tier_at_least)s::integer IS NULL OR t.min_tier >= %(min_tier_at_least)s)
  AND NOT EXISTS (
        SELECT 1
        FROM ticket_dependencies d
        JOIN tickets dt ON dt.id = d.depends_on_ticket_id
        WHERE d.ticket_id = t.id AND dt.status <> 'done')
ORDER BY CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                         WHEN 'medium' THEN 2 ELSE 3 END,
         t.id
LIMIT 1
FOR UPDATE OF t SKIP LOCKED;
```

`SKIP LOCKED` means two dispatchers asking at the same moment receive two
different tickets and neither waits (D17, D18). The order is priority first,
then oldest ticket first.

What a successful claim does, in one transaction:

1. insert the run: `state = 'running'`, `agent_id`, `endpoint_id` and `tier` from the agent, `acceptance_criteria`, `machine_check_command` and `requires_verdict` from the ticket, `model_requested` from the agent's `model`, `parameters` and `parameters_hash` from the agent, `last_heartbeat_at` and `started_at` equal to now, `verification_state` equal to `pending` when the endpoint's `provider_api` is `openrouter` and `not_applicable` otherwise;
2. update the ticket: `status = 'in_progress'`, `claimant_run_id` set, `started_at` set if it is null;
3. append the `claimed` event.

Dependency writes (ticket create and PATCH) reject, with 422, an entry that
is not a ticket of the same project, and reject, with 409
`dependency_cycle`, a set that would make the ticket depend on itself through
any chain. Reference code:

```python
def creates_cycle(edges: list[tuple[str, str]], ticket_id: str, depends_on: list[str]) -> bool:
    """edges: every (ticket_id, depends_on_ticket_id) pair of the project, without this ticket's own."""
    graph: dict[str, list[str]] = {}
    for src, dst in edges:
        graph.setdefault(src, []).append(dst)
    stack, seen = list(depends_on), set()
    while stack:
        node = stack.pop()
        if node == ticket_id:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(graph.get(node, []))
    return False
```

`parent_id` must name a ticket of the same project. Following `parent_id`
upward from the new parent must not reach the ticket itself; if it does, the
write is 409 `dependency_cycle`.

### 4.7 Project status effects

| project status | ticket create | ticket edit and ticket actions by people | claim | actions on existing runs |
|---|---|---|---|---|
| `active` | allowed | allowed | allowed | allowed |
| `paused` | allowed | allowed | 409 `project_not_active`; skipped by `POST /claims/next` | allowed |
| `archived` | 409 `project_not_active` | 409 `project_not_active` | 409 `project_not_active`; skipped by `POST /claims/next` | allowed |

Runs that exist when a project is paused or archived can still send
heartbeats and usage, complete, fail and release, and can still receive
signals, so no work or cost data is lost.

### 4.8 Ticket creation and numbering

In one transaction:

1. allocate the number. Reference SQL, used inside `tx.next_ticket_number`:

```sql
UPDATE projects
SET next_ticket_number = next_ticket_number + 1
WHERE id = %(project_id)s
RETURNING next_ticket_number - 1 AS number;
```

2. insert the ticket with that number and `status = 'open'`. Fields the caller did not send take these values: `requires_verdict`, `min_tier` and `max_attempts` from the project's three `default_` columns; `type` is `task`; `priority` is `medium`;
3. insert the labels and dependencies;
4. append the `created` event.

The row lock taken by the UPDATE makes numbers unique and gap-free per
project, with no retry loop.

A ticket created by an agent always gets `requires_verdict = true` and the
project's `default_min_tier` and `default_max_attempts`, whatever the request
says (5.4). An agent can therefore never create work that closes on its own
word (D6, D13). One exception: a ticket of type `chat` records usage, not work
(D25), so an agent creating one gets the project's `default_requires_verdict`
instead of true. The request's `requires_verdict` is ignored in both cases.

### 4.9 Locking order

Every transaction that reads a ticket in order to change it, or to change one
of its runs, signals or events, takes locks in this order and no other:

1. the ticket row, with `tx.get("tickets", ..., for_update=True)`;
2. the run row, with `tx.get("runs", ..., for_update=True)`;
3. the event lock of 3.12, taken inside `tx.append_event`.

An endpoint addressed by run id first reads the run without a lock to learn
its `ticket_id`, then locks the ticket, then reads the run again with a lock,
and uses only the second read. One order everywhere means no deadlocks.
