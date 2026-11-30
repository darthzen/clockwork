## 11. Dispatcher Contract

The dispatcher is outside this service (D1). Its contract:

1. List work: `GET /projects/{id}/tickets?status=open&assignee={agent}`.
   Polling is the v1 mechanism; see 13.3 on webhooks.
2. Claim: `POST /tickets/{id}/claim` with its agent. A 409 means another
   dispatcher won the race; move on.
3. Run the agent, sending heartbeats at least every 30 seconds. A run with
   no heartbeat for 2 minutes is marked abandoned (3.2).
4. Finish: `POST /runs/{id}/complete` with the reported payload (7.2), or
   `POST /runs/{id}/fail` with the error.
5. Block: `POST /tickets/{id}/block` with a reason when the ticket needs a
   human or another ticket first.

The store does not care how the agent runs (D1): it records what happened.

