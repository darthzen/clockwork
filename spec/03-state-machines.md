## 3. State Machines

### 3.1 Ticket states

```
  (none) ──create──> open
  open ──claim──> in_progress
  in_progress ──block──> blocked
  in_progress ──run succeeds──> in_review
  in_progress ──run fails──> failed
  blocked ──unblock (claim released)──> open
  in_review ──check + verdict pass──> done
  in_review ──check or verdict fail──> failed
  done ──reopen (claim released)──> open
  failed ──reopen (claim released)──> open
```

- `open` — created, not claimed.
- `in_progress` — claimed; exactly one run is the claimant
  (tickets.claimant_run_id).
- `in_review` — the claimed run finished successfully and the ticket is
  waiting on its machine check and/or verdict. The claim is kept; the
  ticket is visible as waiting work on the board.
- `blocked` — work paused for a stated reason. The claim is kept; the
  ticket stays assigned to the same run.
- `done` — the acceptance path passed: see the done rule below.
- `failed` — the run failed, a check or verdict failed, or the dispatcher
  marked it failed.

Done rule: a ticket with no machine check and no verifier moves to
done on a successful run. With a machine check, the check must pass. With a
verdict (human or Jev), the verdict must pass. When both exist, both must
pass.

Blocked rule: `block` pauses the ticket and keeps the claim;
`unblock` returns it to `open` and releases the claim (the run is marked
abandoned). `reopen` applies to done and failed only, and releases the
claim.

Transitions are enforced by the API; a direct status write is only allowed
from a human with the project's admin role or above, and the API records the
actor (D4). Every transition appends a ticket_events row (2.9).

### 3.2 Run states

```
  create ──> running ──> succeeded
                │
                ├──> failed
                └──> abandoned
```

- `running` — claimed, work in flight; last_heartbeat_at is refreshed by
  heartbeats, see section 11.
- `succeeded` — the worker reports completion; its claim is recorded, not
  trusted (D6).
- `failed` — the worker reports an error.
- `abandoned` — the run was interrupted without a report: a heartbeat
  timeout, an unblock, or a reopen.

A run is linked to a ticket for its whole life: every attempt at a ticket is
a separate run row (D5).
