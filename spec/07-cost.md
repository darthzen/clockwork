## 7. Cost Computation

### 7.1 Pricing config and formulas

model_endpoints.pricing is JSON, shaped by kind (D7, D8):

Cloud endpoint:
```json
{ "input_per_mtok": 0.50, "output_per_mtok": 1.50, "cache_read_per_mtok": 0.05 }
```
cost = (tokens_input / 1e6) * input_per_mtok
     + (tokens_output / 1e6) * output_per_mtok
     + (tokens_cache_read / 1e6) * cache_read_per_mtok

tokens_input counts non-cached input only, so cache reads are
billed once, at their own rate.

Local endpoint:
```json
{ "per_gpu_hour_usd": 0.35, "gpu_count": 1 }
```
cost = (inference_time_s / 3600) * per_gpu_hour_usd * gpu_count

D8's shadow price, stored alongside for local runs so local and cloud runs
compare on the same axis:
```
throughput_tps = (tokens_input + tokens_output) / inference_time_s
shadow_cost_per_mtok = cost / ((tokens_input + tokens_output) / 1e6)
```
That is, the shadow price is the run's cost spread over the tokens the
run actually moved, measured over the run's inference time.

The reported cost (from the agent) is kept; for cloud runs the store then
fetches the provider's generation record (D7) and stores the verified cost
too, flagging any mismatch. For local runs there is no provider record:
verification_state is `not_applicable`, the cost is derived from measured
inference time, and cost_verified_usd is left null.

**Which cost the reports use:** verified when verification_state is
verified, otherwise reported. Mismatched runs are counted per group.

### 7.2 Reported run payloads

`POST /runs/{id}/complete` accepts one of two shapes, by endpoint kind.

Cloud:
```json
{
  "model_requested": "auto",
  "model_used": "qwen3.8-27b-uncensored",
  "parameters": { "temperature": 0.8, "top_k": 40, "min_p": 0.05 },
  "tokens": { "input": 12500, "output": 3200, "cache_read": 8000 },
  "latency_ms": 2750,
  "rounds": 4,
  "provider_generation_id": "gen_01J9ZK...",
  "cost_reported_usd": 0.01145,
  "success_claimed": true
}
```

Local:
```json
{
  "model_requested": "qwen3.8-27b-uncensored",
  "model_used": "qwen3.8-27b-uncensored",
  "parameters": { "temperature": 0.8, "top_k": 40, "min_p": 0.05 },
  "tokens": { "input": 12500, "output": 3200, "cache_read": 0 },
  "latency_ms": 90000,
  "inference_time_s": 90,
  "rounds": 4,
  "success_claimed": true
}
```
The local shape has no provider_generation_id and no cost_reported_usd:
the store computes both cost and shadow price from inference_time_s (D8).
Each payload matches its worked example below.

### 7.3 Worked example — cloud run

Endpoint "openrouter": input $0.50/1M, output $1.50/1M, cache read
$0.05/1M. Reported usage: 12,500 input, 3,200 output, 8,000 cache-read.

```
cost = 12500/1e6 * 0.50 + 3200/1e6 * 1.50 + 8000/1e6 * 0.05
     = 0.00625 + 0.0048 + 0.0004
     = $0.01145
```

The store then fetches the OpenRouter generation record (D7). It reports the
real model behind auto-routing and a billed cost of $0.01161. Both values are
stored. |0.01145 − 0.01161| / 0.01161 = 1.40%, which is below the 5%
threshold, so the run is **not** flagged: mismatch stays 0 and
verification_state is verified.

Mismatch flag rule: mismatch = 1 when the model_used in the provider record
differs from the agent's model_used, or |reported − verified| exceeds 5% of
the verified cost. A mismatched run still counts as verified: reports use
the verified cost and count the run in its group's mismatch total.

### 7.4 Worked example — local run

Endpoint "local-gpu-a": $0.35 per GPU-hour, 1 GPU. Run used 90 seconds of
measured inference time and moved 15,700 tokens (12,500 input + 3,200
output).

```
cost     = (90 / 3600) * 0.35 * 1 = $0.00875
shadow   = 0.00875 / (15700 / 1e6) = $0.557 per 1M tokens
```

The run stores cost_reported_usd = 0.00875 (the store computes it from the
measured inference time; there is no provider record for local runs) and
shadow_cost_per_mtok = 0.557, so
it lines up next to cloud runs on a $/1M-token chart (D8).

### 7.5 Verification mechanics (cloud runs)

When: the fetch happens when the agent posts the completion payload
(7.2). The store looks up the provider record with
provider_generation_id via the endpoint's provider_api (2.11).

Retry: up to 5 attempts over roughly 10 minutes (first attempt immediate,
then backoff). The run keeps its completed state throughout; only
verification_state moves.

Outcomes:
- Record found: store the provider's model and cost. If they disagree with
  the payload, mismatch = 1 per the 7.3 rule. Either way
  verification_state = verified, verified_at set.
- No record after the retries: verification_state = failed with a note
  "provider record not found" (or the provider's error). The run keeps its
  reported cost, which reports then use.

Where the provider API key lives: it is a service secret per endpoint,
held by the store process (config or secret store), not a column in the
database (2.11).
