## 9. Cost-Performance Reports

The reports answer D10: what work costs, by model, parameter set, agent,
project and ticket type, and how that trades against latency and
correctness. One endpoint, `GET /reports/cost`, serves the dashboard, the MCP
tool and any outside consumer.

### 9.1 Request

| parameter | value | default | rule |
|---|---|---|---|
| `group_by` | one to three dimension names separated by commas | required | names from the table below; a repeated or unknown name is 422 |
| `from` | timestamp | `to` minus 30 days | inclusive |
| `to` | timestamp | now | exclusive; must be later than `from` |
| `project_id` | project id or key | none | filter |
| `agent_id` | agent id or name | none | filter |
| `endpoint_id` | endpoint id or name | none | filter |
| `model` | string | none | filter on `runs.model_used` |
| `type` | string | none | filter on ticket `type` |

A report covers runs whose state is not `running` and whose `finished_at`
lies in the range. Every such run counts, whatever its state or result, so
the cost of failed, released and abandoned attempts is included (D10).

Dimensions:

| name | groups runs by | group value |
|---|---|---|
| `model` | `runs.model_used`, or the text `unknown` when null | model name |
| `parameters` | `runs.parameters_hash` (3.14) | hash |
| `agent` | `runs.agent_id` | agent id |
| `project` | the ticket's `project_id` | project id |
| `ticket_type` | the ticket's `type` | type |
| `endpoint` | `runs.endpoint_id` | endpoint id |
| `endpoint_kind` | the endpoint's `kind` | `cloud` or `local` |
| `tier` | `runs.tier` | the tier as text, `1` to `4` |
| `day` | the UTC calendar day of `finished_at` | `YYYY-MM-DD` |

### 9.2 Metrics

Every group carries exactly these metrics, in this order. "null" means JSON
`null`.

| metric | definition |
|---|---|
| `runs` | number of runs in the group |
| `runs_completed`, `runs_failed`, `runs_released`, `runs_abandoned` | runs in that state |
| `runs_passed`, `runs_rejected` | runs with that `result` |
| `pass_rate` | `runs_passed / (runs_passed + runs_rejected + runs_failed)`; null when the divisor is 0. Released, abandoned and still-undecided runs are left out |
| `checks_recorded`, `checks_passed` | check results on the group's runs, and those that passed |
| `check_pass_rate` | `checks_passed / checks_recorded`; null when none |
| `verdicts_recorded`, `verdicts_passed` | verdicts on the group's runs, and those that passed |
| `verdict_pass_rate` | `verdicts_passed / verdicts_recorded`; null when none |
| `verdict_score_avg` | mean verdict `score`; null when none |
| `cost_usd` | sum of `runs.cost_usd` |
| `cost_per_run_usd` | `cost_usd / runs` |
| `cost_per_pass_usd` | `cost_usd / runs_passed`; null when no run passed. This is the cost of one accepted result in this group, with the group's failed attempts included |
| `tokens_input`, `tokens_output`, `tokens_cache_read` | sums of the reported token columns |
| `cost_per_mtok` | `cost_usd / ((tokens_input + tokens_output) / 1e6)`; null when the divisor is 0. Same token basis as the D8 shadow price, so local and cloud groups compare directly |
| `latency_p50_ms`, `latency_p95_ms` | 50th and 95th percentile of `latency_ms` over runs that have one, by linear interpolation (`percentile_cont`); null when none |
| `mismatch_count` | runs with `mismatch` true |
| `runs_verified` | runs with `verification_state` `verified` |
| `runs_unverified` | runs with `verification_state` `pending` or `failed` |

Rounding of the output: money to 8 decimal places, the three rates to 4,
`cost_per_mtok` to 6, `verdict_score_avg` to 2, percentiles to the nearest
integer.

### 9.3 Response

```json
{
  "group_by": ["model"],
  "from": "2026-11-28T00:00:00.000Z",
  "to": "2026-11-30T00:00:00.000Z",
  "rows": [
    { "group": { "model": "vendor/model-x" }, "metrics": { "runs": 5 } }
  ],
  "totals": { "runs": 10 },
  "labels": { },
  "truncated": false
}
```

- `rows` holds one object per group: `group` maps each requested dimension to its group value, and `metrics` holds every metric of 9.2 (the example is shortened).
- Rows are ordered by `cost_usd` descending, then by the group values ascending.
- `totals` holds the same metrics computed over all runs of the report, as if there were one group.
- `labels` maps a dimension name to an object that maps each group value to a display name. It has an entry for `agent` (agent name), `project` (project key), `endpoint` (endpoint name) and `parameters` (the `parameters` object of one run with that hash) when that dimension was requested.
- At most 1000 rows are returned; `truncated` is true when more groups exist.
- A report with no runs has `rows` empty and `totals` with counts of 0 and null for every derived metric.

### 9.4 The questions

| question | `group_by` |
|---|---|
| Which model gives the best result for the money? | `model` |
| Which parameter settings pay off? | `model,parameters` |
| Which agent burns the most per accepted result? | `agent` |
| Where does each project's money go? | `project,agent` |
| Which kinds of work are expensive? | `ticket_type,model` |
| Local or cloud for the same kind of work? | `endpoint_kind,ticket_type` |
| How is it trending? | `day,model` |

These seven are the preset links on the Costs page (7.3). The first one is
also how a tier score is checked against real results (D14): compare
`pass_rate` and `cost_per_pass_usd` across models on the same `ticket_type`.

### 9.5 Reference SQL

The query is assembled from a fixed table of dimension expressions. No
request text is ever placed into the SQL.

```python
DIMENSION_SQL = {
    "model": "COALESCE(r.model_used, 'unknown')",
    "parameters": "r.parameters_hash",
    "agent": "r.agent_id",
    "project": "t.project_id",
    "ticket_type": "t.type",
    "endpoint": "r.endpoint_id",
    "endpoint_kind": "e.kind",
    "tier": "r.tier::text",
    "day": "to_char(r.finished_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')",
}
```

For `group_by=model` the assembled statement is exactly this. More dimensions
add `g2` and `g3` to the SELECT list, the GROUP BY and the ORDER BY. The
totals query is the same statement without the group column, the GROUP BY and
the group part of the ORDER BY.

```sql
SELECT COALESCE(r.model_used, 'unknown') AS g1,
       count(*) AS runs,
       count(*) FILTER (WHERE r.state = 'completed') AS runs_completed,
       count(*) FILTER (WHERE r.state = 'failed') AS runs_failed,
       count(*) FILTER (WHERE r.state = 'released') AS runs_released,
       count(*) FILTER (WHERE r.state = 'abandoned') AS runs_abandoned,
       count(*) FILTER (WHERE r.result = 'passed') AS runs_passed,
       count(*) FILTER (WHERE r.result = 'rejected') AS runs_rejected,
       count(c.id) AS checks_recorded,
       count(c.id) FILTER (WHERE c.passed) AS checks_passed,
       count(v.id) AS verdicts_recorded,
       count(v.id) FILTER (WHERE v.passed) AS verdicts_passed,
       avg(v.score) AS verdict_score_avg,
       COALESCE(sum(r.cost_usd), 0) AS cost_usd,
       COALESCE(sum(r.tokens_input), 0) AS tokens_input,
       COALESCE(sum(r.tokens_output), 0) AS tokens_output,
       COALESCE(sum(r.tokens_cache_read), 0) AS tokens_cache_read,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY r.latency_ms) AS latency_p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY r.latency_ms) AS latency_p95_ms,
       count(*) FILTER (WHERE r.mismatch) AS mismatch_count,
       count(*) FILTER (WHERE r.verification_state = 'verified') AS runs_verified,
       count(*) FILTER (WHERE r.verification_state IN ('pending','failed')) AS runs_unverified
FROM runs r
JOIN tickets t ON t.id = r.ticket_id
JOIN projects p ON p.id = t.project_id
JOIN model_endpoints e ON e.id = r.endpoint_id
LEFT JOIN check_results c ON c.run_id = r.id
LEFT JOIN verdicts v ON v.run_id = r.id
WHERE r.state <> 'running'
  AND r.finished_at >= %(date_from)s AND r.finished_at < %(date_to)s
  AND (%(project_ids)s::text[] IS NULL OR t.project_id = ANY(%(project_ids)s::text[]))
  AND (%(agent_id)s::text IS NULL OR r.agent_id = %(agent_id)s)
  AND (%(endpoint_id)s::text IS NULL OR r.endpoint_id = %(endpoint_id)s)
  AND (%(model)s::text IS NULL OR r.model_used = %(model)s)
  AND (%(ticket_type)s::text IS NULL OR t.type = %(ticket_type)s)
GROUP BY g1
ORDER BY cost_usd DESC, g1
LIMIT 1001;
```

- `project_ids` is null for an agent, and the list of visible project ids for a user. When the request has `project_id`, the list holds that one id (after checking the user can see it).
- A run has at most one check result and one verdict (3.11), so the two LEFT JOINs never multiply rows.
- The derived metrics (`pass_rate`, `check_pass_rate`, `verdict_pass_rate`, `cost_per_run_usd`, `cost_per_pass_usd`, `cost_per_mtok`) and all rounding are done in Python from the query's columns, with the formulas of 9.2.
- `LIMIT 1001` fetches one row more than is returned, to set `truncated`.

### 9.6 Test data and expected output

The report test builds this data with direct `tx.insert` calls, then compares
the API response with the expected output. The expected numbers below were
produced by running the reference SQL of 9.5 on PostgreSQL.

One project with key `PRJ`. Two endpoints: `cloud-a` (cloud, openrouter) and
`local-a` (local, $0.35 per GPU-hour, 1 GPU). Two worker agents: `agent-x`
(tier 3, `cloud-a`) and `agent-q` (tier 2, `local-a`). Six tickets:

| ticket | type |
|---|---|
| PRJ-001, PRJ-002, PRJ-004, PRJ-006 | `task` |
| PRJ-003, PRJ-005 | `bug` |

Eleven runs. `model_used` is `vendor/model-x` for `agent-x` and `qwen3.8-27b`
for `agent-q`. Token columns are input / output / cache read. All
`finished_at` times are UTC.

| run | ticket | agent | state | result | `cost_usd` | tokens | `latency_ms` | `verification_state` | `mismatch` | `finished_at` |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | PRJ-001 | agent-x | completed | passed | 0.0200 | 10000 / 2000 / 5000 | 60000 | verified | false | 2026-11-28 10:00 |
| 2 | PRJ-002 | agent-x | completed | rejected | 0.0300 | 15000 / 3000 / 0 | 90000 | verified | true | 2026-11-28 11:00 |
| 3 | PRJ-003 | agent-x | failed | null | 0.0100 | 5000 / 500 / 0 | 30000 | failed | false | 2026-11-28 12:00 |
| 4 | PRJ-003 | agent-x | completed | passed | 0.0250 | 12000 / 2500 / 6000 | 120000 | verified | false | 2026-11-29 09:00 |
| 5 | PRJ-002 | agent-q | completed | passed | 0.00875 | 12500 / 3200 / 0 | 90000 | not_applicable | false | 2026-11-29 10:00 |
| 6 | PRJ-004 | agent-q | completed | rejected | 0.0050 | 8000 / 1500 / 0 | 52000 | not_applicable | false | 2026-11-28 13:00 |
| 7 | PRJ-004 | agent-q | abandoned | null | 0 | 2000 / 100 / 0 | null | not_applicable | false | 2026-11-28 14:00 |
| 8 | PRJ-005 | agent-q | released | null | 0.0010 | 1000 / 200 / 0 | 10000 | not_applicable | false | 2026-11-29 11:00 |
| 9 | PRJ-005 | agent-q | completed | passed | 0.0070 | 10000 / 2500 / 0 | 72000 | not_applicable | false | 2026-11-29 12:00 |
| 10 | PRJ-006 | agent-x | completed | null | 0.0150 | 7000 / 1500 / 0 | 45000 | pending | false | 2026-11-29 13:00 |
| 11 | PRJ-004 | agent-q | running | null | 0 | 500 / 50 / 0 | null | not_applicable | false | null |

Check results: run 1 exit code 0, run 5 exit code 0, run 6 exit code 2.
Verdicts: run 1 passed with score 90, run 2 failed with score 40, run 4
passed with score 80, run 5 passed with score 85, run 9 passed with score 95.

Request:

```
GET /api/v1/reports/cost?group_by=model&from=2026-11-28T00:00:00Z&to=2026-11-30T00:00:00Z
```

Expected `rows`, in order, and `totals`. Run 11 is excluded because it is
still running.

```json
{
  "rows": [
    {
      "group": { "model": "vendor/model-x" },
      "metrics": {
        "runs": 5, "runs_completed": 4, "runs_failed": 1, "runs_released": 0, "runs_abandoned": 0,
        "runs_passed": 2, "runs_rejected": 1, "pass_rate": 0.5,
        "checks_recorded": 1, "checks_passed": 1, "check_pass_rate": 1.0,
        "verdicts_recorded": 3, "verdicts_passed": 2, "verdict_pass_rate": 0.6667, "verdict_score_avg": 70.0,
        "cost_usd": 0.1, "cost_per_run_usd": 0.02, "cost_per_pass_usd": 0.05,
        "tokens_input": 49000, "tokens_output": 9500, "tokens_cache_read": 11000,
        "cost_per_mtok": 1.709402,
        "latency_p50_ms": 60000, "latency_p95_ms": 114000,
        "mismatch_count": 1, "runs_verified": 3, "runs_unverified": 2
      }
    },
    {
      "group": { "model": "qwen3.8-27b" },
      "metrics": {
        "runs": 5, "runs_completed": 3, "runs_failed": 0, "runs_released": 1, "runs_abandoned": 1,
        "runs_passed": 2, "runs_rejected": 1, "pass_rate": 0.6667,
        "checks_recorded": 2, "checks_passed": 1, "check_pass_rate": 0.5,
        "verdicts_recorded": 2, "verdicts_passed": 2, "verdict_pass_rate": 1.0, "verdict_score_avg": 90.0,
        "cost_usd": 0.02175, "cost_per_run_usd": 0.00435, "cost_per_pass_usd": 0.010875,
        "tokens_input": 33500, "tokens_output": 7500, "tokens_cache_read": 0,
        "cost_per_mtok": 0.530488,
        "latency_p50_ms": 62000, "latency_p95_ms": 87300,
        "mismatch_count": 0, "runs_verified": 0, "runs_unverified": 0
      }
    }
  ],
  "totals": {
    "runs": 10, "runs_completed": 7, "runs_failed": 1, "runs_released": 1, "runs_abandoned": 1,
    "runs_passed": 4, "runs_rejected": 2, "pass_rate": 0.5714,
    "checks_recorded": 3, "checks_passed": 2, "check_pass_rate": 0.6667,
    "verdicts_recorded": 5, "verdicts_passed": 4, "verdict_pass_rate": 0.8, "verdict_score_avg": 78.0,
    "cost_usd": 0.12175, "cost_per_run_usd": 0.012175, "cost_per_pass_usd": 0.0304375,
    "tokens_input": 82500, "tokens_output": 17000, "tokens_cache_read": 11000,
    "cost_per_mtok": 1.223618,
    "latency_p50_ms": 60000, "latency_p95_ms": 108000,
    "mismatch_count": 1, "runs_verified": 3, "runs_unverified": 2
  }
}
```

Two more expected values from the same data, for the filter and the day
dimension:

```
group_by=model&type=bug    rows: vendor/model-x runs 2 cost_usd 0.035; qwen3.8-27b runs 2 cost_usd 0.008
group_by=day               rows: 2026-11-28 runs 5 cost_usd 0.065 pass_rate 0.25; 2026-11-29 runs 5 cost_usd 0.05675 pass_rate 1.0
```
