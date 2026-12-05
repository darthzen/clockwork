## 16. Open Items

Nothing in this section blocks the build. Every item has a working default
in the spec.

### 16.1 Defaults decided by the owner

The owner decided these on 2026-11-30. They are fixed and are no longer open.

| item | decision | value | where |
|---|---|---|---|
| ticket numbering | D19 | per project, shown as a ref such as `PRJ-007` | 2.2, 4.8 |
| dependencies | D20 | recorded, and enforced at claim time only: a ticket cannot be claimed until everything it depends on is `done`. Completion is never blocked | 4.6 |
| cost mismatch threshold | D21 | 5% of the verified cost | 8.6 |
| heartbeat | D22 | every 30 seconds; a run is abandoned after 120 seconds of silence | 4.5, 13.4 |
| repeated timeouts | D22 | 5 timeouts send a ticket to `needs_human` | 4.5 |
| license | D23 | GPL-3.0-only; the text is in `LICENSE` at the repository root | README |

### 16.2 Facts to confirm on a live system

These could not be settled from documentation alone. Each one affects a
single, named rule.

| question | affects | until confirmed |
|---|---|---|
| Does the `model` string of an OpenRouter generation record have the same form as the `model` string of the chat response? | the `model` mismatch reason (8.6) | a difference in form would flag runs as mismatched; compare on the first verified runs |
| Does `native_tokens_prompt` include the cached tokens? | the verified token columns (8.5); no cost figure | the mapping subtracts cached tokens, which is correct if it does |
| How long after a call is a generation record available? | the retry schedule (8.5) | the schedule covers about eight and a half minutes |
| Is tier 2 the right score for qwen3.8:27b? | D14 | compare its `pass_rate` and `cost_per_pass_usd` with tier-2 and tier-3 agents on the same ticket types (9.4) |
| Does the image of 13.8 build as written? | AC-88 | the Dockerfile was not built while this spec was written |

### 16.3 Known limits of v1

- The cost of verifying and of running machine checks is not recorded. Cost per task covers worker runs only.
- Agents see every project. Project isolation (D16) applies to users.
- One current price per endpoint and model. Runs keep the cost computed when they ended; there is no price history.
- Cache-write tokens are counted as input tokens in the computed cost (8.1).
- The OpenAPI document describes request bodies. Response shapes are defined by this spec (5.2).
- The event lock (3.12) bounds ticket actions per second (13.9).
- Login throttling and rate limiting are left to the reverse proxy (13.8).
- Reconciliation (9.7) compares OpenRouter credit spend only. Spend through the key's own provider keys (BYOK, `byok_usage_*`) is not compared.
- OpenRouter documents `usage_monthly` as the current UTC calendar month. That `usage_daily` and `usage_weekly` cover the UTC day and the ISO week starting Monday is assumed, not confirmed.
