## 8. Cost-Performance Reports

The reports answer D10: what it costs per task, by model and parameters,
and how that trades against latency and correctness.

### 8.1 The questions and their groupings

`GET /reports/cost` takes `group_by` (one or more, in order) and a date
range. Each report row shows: cost, cost per completed ticket, cost per 1M
tokens, p50/p95 latency, pass rate (machine-check and verdict), and token
volume.

| question | group_by |
|---|---|
| Which model is the best cost-performance? | model_used |
| Which parameter settings pay off? | model_used, parameters_hash (2.15) |
| Which agent burns the most per ticket? | agent |
| Where does each project's money go? | project, agent |
| Which kinds of work are expensive? | ticket_type, model_used |
| Local vs cloud at the same job? | endpoint_kind, ticket_type |
| Trend over time? | date (day), model_used |

Rows that mix reported and verified costs show the verified column when
available (D7); mismatches are counted per group.

