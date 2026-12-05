## 8. Cost Computation

Run data is reported and verified (D7): the harness reports what a run used,
the store computes what it can, and for OpenRouter endpoints the store
fetches the provider's own records. All three figures are kept.

### 8.1 Usage reports

A usage object describes what a run has consumed so far. It is accepted by
`heartbeat`, `usage`, `complete`, `fail`, `release` and `block` (5.4, 5.5), so
usage reaches the store for every kind of ending, including failed and
blocked attempts (D10).

```json
{
  "model_requested": "openrouter/auto",
  "model_used": "vendor/model-x",
  "parameters": { "temperature": 0.8, "top_k": 40, "min_p": 0.05 },
  "tokens": { "input": 12500, "output": 3200, "cache_read": 8000 },
  "latency_ms": 184000,
  "inference_time_s": null,
  "rounds": 4,
  "cost_reported_usd": 0.01145,
  "generation_ids": ["gen-aaa", "gen-bbb", "gen-ccc", "gen-ddd"]
}
```

Every field is optional. Unknown fields are rejected.

| field | type | stored in | rule |
|---|---|---|---|
| `model_requested` | string | `model_requested` | the model name the harness sent to the endpoint |
| `model_used` | string | `model_used_reported` | the `model` string in the endpoint's response, unchanged |
| `parameters` | object | `parameters`, `parameters_hash` | every sampling parameter sent (D5); normalized and hashed per 3.14 |
| `tokens.input` | integer | `tokens_input` | input tokens that were not read from cache |
| `tokens.output` | integer | `tokens_output` | output tokens, including reasoning tokens |
| `tokens.cache_read` | integer | `tokens_cache_read` | input tokens read from cache; 0 when the endpoint does not say |
| `latency_ms` | integer | `latency_ms` | wall-clock time of the run so far |
| `inference_time_s` | number | `inference_time_s` | time the model server spent on this run's calls; required for cost on a local endpoint (D8) |
| `rounds` | integer | `rounds` | number of model calls so far |
| `cost_reported_usd` | number | `cost_reported_usd` | cost as stated by the endpoint's responses, summed |
| `generation_ids` | array of strings, at most 500 | rows of `run_generations` | one id per model call, as returned by the provider |

Merge rules, applied in one transaction with the ticket and run locked (4.9):

1. All numbers are totals for the whole run so far, never increments. Each field that is present replaces the stored value. A field that is absent leaves the stored value alone. `tokens` members are handled one by one.
2. Each id in `generation_ids` that the run does not have yet is inserted into `run_generations` with `state = 'pending'`, `attempts = 0` and `next_attempt_at` now. Ids already present are ignored. Ids are never removed.
3. `parameters_hash` is recomputed when `parameters` changed.
4. The cost columns are recomputed with `compute_costs` (8.2).

How a harness fills the token fields:

| endpoint response style | `tokens.input` | `tokens.cache_read` | `tokens.output` |
|---|---|---|---|
| `prompt_tokens` with `prompt_tokens_details.cached_tokens` (OpenRouter and OpenAI style) | `prompt_tokens` minus `cached_tokens` | `cached_tokens` | `completion_tokens` |
| `input_tokens` with `cache_read_input_tokens` (Anthropic style) | `input_tokens` plus `cache_creation_input_tokens` | `cache_read_input_tokens` | `output_tokens` |
| local server reporting evaluated and reused prompt tokens | prompt tokens evaluated | prompt tokens reused from cache | generated tokens |

For OpenRouter, `cost_reported_usd` is the sum of `usage.cost` over the
run's responses, and each response's `id` is a generation id.

### 8.2 Cost computation

Reference code, file `clockwork/services/costs.py`. It is a pure function:
no database access, no clock.

```python
def compute_costs(run: dict, endpoint: dict, price: dict | None) -> dict:
    """Return the cost columns to store on the run.

    run: the run row after the usage merge.
    endpoint: the row of model_endpoints for run["endpoint_id"].
    price: the row of model_prices for (endpoint, model), or None.
    """
    tokens_in = run["tokens_input"]
    tokens_out = run["tokens_output"]
    tokens_cache = run["tokens_cache_read"]
    computed = throughput = shadow = None

    if endpoint["kind"] == "cloud":
        if price is not None:
            computed = (tokens_in / 1e6 * price["input_per_mtok"]
                        + tokens_out / 1e6 * price["output_per_mtok"]
                        + tokens_cache / 1e6 * price["cache_read_per_mtok"])
    else:
        seconds = run["inference_time_s"]
        if seconds is not None and seconds > 0:
            computed = seconds / 3600 * endpoint["per_gpu_hour_usd"] * endpoint["gpu_count"]
            moved = tokens_in + tokens_out
            if moved > 0:
                throughput = round(moved / seconds, 4)
                shadow = round(computed / (moved / 1e6), 8)

    if computed is not None:
        computed = round(computed, 8)

    effective = 0.0
    for candidate in (run["cost_verified_usd"], run["cost_reported_usd"], computed):
        if candidate is not None:
            effective = candidate
            break

    return {
        "cost_computed_usd": computed,
        "throughput_tps": throughput,
        "shadow_cost_per_mtok": shadow,
        "cost_usd": round(effective, 8),
        "model_used": (run["model_used_verified"] or run["model_used_reported"]
                       or run["model_requested"]),
    }
```

- The price row is looked up with the run's `endpoint_id` and the model name `model_used_reported`, or `model_requested` when nothing was reported yet. No row means no computed cost for a cloud run.
- `tokens_input` holds non-cached input only, so cache reads are billed once, at their own rate.
- Which cost reports use (`cost_usd`): verified when it exists, else reported, else computed, else 0.
- For a local run the harness reports no cost; `cost_usd` is the computed GPU cost, and `shadow_cost_per_mtok` is the D8 shadow price: the run's cost spread over the tokens the GPU processed. It equals the GPU rate divided by measured throughput.
- `compute_costs` runs after every usage merge and at the end of every verification roll-up (8.5).

### 8.3 Worked example: cloud run

Endpoint `cloud-a`, kind `cloud`, provider api `openrouter`. Price row for
model `vendor/model-x`: input $0.50, output $1.50, cache read $0.05 per
million tokens. The run made four model calls. Final usage: 12,500 input,
3,200 output, 8,000 cache-read tokens, reported cost $0.01145, four
generation ids.

```
cost_computed_usd = 12500/1e6 * 0.50 + 3200/1e6 * 1.50 + 8000/1e6 * 0.05
                  = 0.00625 + 0.0048 + 0.0004
                  = 0.01145
```

The verification job fetches the four generation records (8.5). Their costs
are $0.00310, $0.00295, $0.00286 and $0.00270, all for model
`vendor/model-x`.

```
cost_verified_usd = 0.00310 + 0.00295 + 0.00286 + 0.00270 = 0.01161
difference        = |0.01145 - 0.01161| / 0.01161 = 0.01378   (1.378%)
```

1.378% is below the 5% threshold and the model matches, so `mismatch` stays
false. The run ends with `verification_state = 'verified'`,
`cost_reported_usd = 0.01145`, `cost_computed_usd = 0.01145`,
`cost_verified_usd = 0.01161` and `cost_usd = 0.01161`.

### 8.4 Worked example: local run

Endpoint `local-a`, kind `local`, $0.35 per GPU-hour, 1 GPU. Final usage:
12,500 input and 3,200 output tokens, `inference_time_s` of 90, no reported
cost.

```
cost_computed_usd    = 90 / 3600 * 0.35 * 1          = 0.00875
throughput_tps       = (12500 + 3200) / 90           = 174.4444
shadow_cost_per_mtok = 0.00875 / (15700 / 1e6)       = 0.55732484
```

The run ends with `verification_state = 'not_applicable'`,
`cost_reported_usd` null, `cost_verified_usd` null and `cost_usd = 0.00875`.
The shadow price of about $0.557 per million tokens sits on the same axis as
a cloud model's price (D8).

### 8.5 Verification

Verification applies to runs on an endpoint whose `provider_api` is
`openrouter`. Each generation id is fetched on its own; the run's verified
figures are the sum.

The provider request:

```
GET {CLOCKWORK_OPENROUTER_BASE_URL}/generation?id=<provider_generation_id>
Authorization: Bearer <provider key of the endpoint, 13.4>
```

The response body has one top-level member, `data`. Mapping:

| `data` field | stored in `run_generations` |
|---|---|
| `model` | `model` |
| `total_cost` | `cost_usd` |
| `native_tokens_prompt` minus `native_tokens_cached`, not below 0 | `tokens_input` |
| `native_tokens_cached` (0 when null) | `tokens_cache_read` |
| `native_tokens_completion` | `tokens_output` |

Outcome of one fetch:

| provider answer | meaning | what happens |
|---|---|---|
| 200 | record found | generation becomes `verified` |
| 404 | record not available yet | retry later |
| 429, any 5xx, timeout, connection error | temporary failure | retry later |
| 401, 403, any other 4xx | permanent failure | generation becomes `failed` at once; `error` holds the status |

Retry schedule: at most 5 attempts per generation. After attempt 1 the next
attempt is due 30 seconds later, then 60, 120 and 300 seconds. A generation
still without a record after the fifth attempt becomes `failed` with error
`provider record not found`. The request timeout is 10 seconds.

Reference code for the job, file `clockwork/jobs.py`:

```python
RETRY_DELAYS = [30, 60, 120, 300]   # seconds after attempts 1..4
MAX_FETCH_ATTEMPTS = 5


def verify_once(store, provider) -> bool:
    """Process one due generation. Returns False when none is due."""
    with store.transaction("system") as tx:
        gen = tx.lease_pending_generation()   # FOR UPDATE SKIP LOCKED
        if gen is None:
            return False
        attempts = gen["attempts"] + 1
        delay = RETRY_DELAYS[min(attempts, len(RETRY_DELAYS)) - 1]
        tx.update("run_generations", {"id": gen["id"]},
                  {"attempts": attempts,
                   "next_attempt_at": tx.now + timedelta(seconds=delay)})
        run = tx.get("runs", {"id": gen["run_id"]})
        endpoint = tx.get("model_endpoints", {"id": run["endpoint_id"]})

    # The HTTP call happens outside any transaction.
    record, error, retryable = None, None, False
    try:
        record = provider.fetch_generation(endpoint, gen["provider_generation_id"])
    except ProviderError as err:
        error, retryable = str(err), err.retryable

    with store.transaction("system") as tx:
        run = tx.get("runs", {"id": gen["run_id"]})
        ticket = tx.get("tickets", {"id": run["ticket_id"]}, for_update=True)
        run = tx.get("runs", {"id": gen["run_id"]}, for_update=True)
        current = tx.get("run_generations", {"id": gen["id"]}, for_update=True)
        if current["state"] != "pending":
            return True                      # re-queued or handled elsewhere
        if record is not None:
            tx.update("run_generations", {"id": gen["id"]},
                      {"state": "verified", "model": record.model,
                       "cost_usd": record.cost_usd,
                       "tokens_input": record.tokens_input,
                       "tokens_output": record.tokens_output,
                       "tokens_cache_read": record.tokens_cache_read,
                       "error": None, "verified_at": tx.now})
        elif not retryable or attempts >= MAX_FETCH_ATTEMPTS:
            message = error if not retryable else "provider record not found"
            tx.update("run_generations", {"id": gen["id"]},
                      {"state": "failed", "error": message})
        rollup_verification(tx, ticket, run)
    return True
```

The lease in the first transaction pushes `next_attempt_at` forward before
the HTTP call, so a crash in the middle only delays the generation; nothing
is lost and no replica coordination is needed.

The roll-up turns the generations of a run into the run's verification
columns. It is a function of the current rows, so it can run any number of
times. Reference code, file `clockwork/services/verification.py`:

```python
def rollup_verification(tx, ticket: dict, run: dict) -> dict:
    """Recompute verification columns of a run. Ticket and run must be locked (4.9)."""
    endpoint = tx.get("model_endpoints", {"id": run["endpoint_id"]})
    old_state = run["verification_state"]
    changes = {"verification_error": None, "mismatch": False, "mismatch_reasons": [],
               "cost_verified_usd": None, "model_used_verified": None, "models_verified": [],
               "tokens_input_verified": None, "tokens_output_verified": None,
               "tokens_cache_read_verified": None, "verified_at": None}

    if endpoint["provider_api"] != "openrouter":
        state = "not_applicable"
    elif run["state"] == "running":
        state = "pending"
    else:
        gens = tx.find("run_generations", {"run_id": run["id"]})
        failed = [g for g in gens if g["state"] == "failed"]
        if not gens:
            state = "failed"
            changes["verification_error"] = "no generation ids reported"
        elif any(g["state"] == "pending" for g in gens):
            state = "pending"
        elif failed:
            state = "failed"
            changes["verification_error"] = (
                f"{len(failed)} of {len(gens)} generation records unavailable")
        else:
            state = "verified"
            cost_by_model: dict[str, float] = {}
            for g in gens:
                cost_by_model[g["model"]] = cost_by_model.get(g["model"], 0.0) + g["cost_usd"]
            # the model that cost the most; ties go to the alphabetically first name
            top_model = sorted(cost_by_model, key=lambda m: (-cost_by_model[m], m))[0]
            verified_cost = round(sum(g["cost_usd"] for g in gens), 8)
            changes.update({
                "cost_verified_usd": verified_cost,
                "model_used_verified": top_model,
                "models_verified": sorted(cost_by_model),
                "tokens_input_verified": sum(g["tokens_input"] for g in gens),
                "tokens_output_verified": sum(g["tokens_output"] for g in gens),
                "tokens_cache_read_verified": sum(g["tokens_cache_read"] for g in gens),
                "verified_at": tx.now,
            })
            reasons = mismatch_reasons(run, verified_cost, changes["models_verified"])  # 8.6
            changes["mismatch"] = bool(reasons)
            changes["mismatch_reasons"] = reasons

    changes["verification_state"] = state
    merged = {**run, **changes}
    price = tx.get("model_prices", {"endpoint_id": run["endpoint_id"],
                                    "model": run["model_used_reported"] or run["model_requested"]})
    changes.update(compute_costs(merged, endpoint, price))
    run = tx.update("runs", {"id": run["id"]}, changes)
    if state != old_state and state in ("verified", "failed"):
        tx.append_event(ticket, "cost_verified", run_id=run["id"],
                        detail={"verification_state": state, "mismatch": run["mismatch"],
                                "mismatch_reasons": run["mismatch_reasons"]})
    return run
```

The roll-up is called:

- whenever a run leaves `running` (complete, fail, release, block, cancel, timeout);
- after a usage merge on a run that is not `running`;
- at the end of every `verify_once`;
- by `POST /runs/{id}/verify` after it re-queues the failed generations.

### 8.6 Mismatch rule

Evaluated only when the run is `verified`. Reference code:

```python
MISMATCH_THRESHOLD = 0.05


def mismatch_reasons(run: dict, verified_cost: float, models_verified: list[str]) -> list[str]:
    reasons = []
    reported_model = run["model_used_reported"]
    if reported_model is not None and reported_model not in models_verified:
        reasons.append("model")
    reported_cost = run["cost_reported_usd"]
    if reported_cost is not None:
        if verified_cost > 0:
            if abs(reported_cost - verified_cost) / verified_cost > MISMATCH_THRESHOLD:
                reasons.append("cost")
        elif reported_cost > 0.000001:
            reasons.append("cost")
    return reasons
```

- Model: the reported model is flagged when it is not among the models the provider records name. The comparison is exact and case-sensitive.
- Cost: flagged when reported and verified differ by more than 5% of the verified cost (D21). When the verified cost is 0, any reported cost above one millionth of a dollar is flagged.
- A run with no reported model or no reported cost cannot mismatch on that reason.
- A mismatched run is still `verified`: reports use its verified cost and count it in `mismatch_count`.
- Token counts are stored both ways and are not compared, because providers count tokens with their own tokenizers.

### 8.7 Provider client

Reference code, file `clockwork/provider.py`:

```python
from dataclasses import dataclass
from typing import Protocol


@dataclass
class GenerationRecord:
    model: str
    cost_usd: float
    tokens_input: int
    tokens_output: int
    tokens_cache_read: int


class ProviderError(Exception):
    def __init__(self, message: str, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class KeyUsage:
    usage: float          # credit spend of the key since it was created
    usage_daily: float    # current UTC day
    usage_weekly: float   # current UTC week
    usage_monthly: float  # current UTC calendar month


class ProviderClient(Protocol):
    def fetch_generation(self, endpoint: dict, generation_id: str) -> GenerationRecord:
        """Return the record, or raise ProviderError."""

    def fetch_key_usage(self, endpoint: dict) -> KeyUsage:
        """Return the spend of the endpoint's provider key (9.7), or raise ProviderError."""
```

- `OpenRouterClient` implements the protocol with `httpx.Client(timeout=10)`, the request and mapping of 8.5, and the provider key of 13.4. A missing key raises `ProviderError("provider key not configured", retryable=False)`.
- `FakeProviderClient` implements it for tests: it is built from a dictionary that maps a generation id to a `GenerationRecord` or to a `ProviderError` to raise. An id that is not in the dictionary raises `ProviderError("404", retryable=True)`. Its `fetch_key_usage` looks the endpoint's `name` up in a second, optional dictionary `key_usage` (constructor argument, default empty) that maps a name to a `KeyUsage` or to a `ProviderError` to raise; a name that is not there raises `ProviderError("provider key not configured", retryable=False)`.
- `OpenRouterClient.fetch_key_usage` sends `GET {CLOCKWORK_OPENROUTER_BASE_URL}/key` with `Authorization: Bearer <provider key of the endpoint>`. A missing key raises `ProviderError("provider key not configured", retryable=False)`; a timeout, a connection error or a status other than 200 raises `ProviderError` with the same messages as `fetch_generation`. The body's `data` member maps `usage`, `usage_daily`, `usage_weekly` and `usage_monthly` to the four fields of `KeyUsage`; a missing or non-numeric field raises `ProviderError("invalid provider response", retryable=False)`.
- The process-wide client is held in `clockwork.runtime` (13.5), so tests swap it without patching.
