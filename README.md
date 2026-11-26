# Moss Inference work sample

Scripts and logs from testing Moss Inference on 26 Nov 2026. My notes are in the one-pager.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env   # add your project ID and key
python inference/reply_cache.py
```

Each script logs every request and response, with its `X-Moss-Request-Id`, to `logs/`, and writes a summary to `results/`.

## Issues

| Issue | Script | Evidence |
| --- | --- | --- |
| Reply cache is on by default, so "pick a random number" returned the same number 4 times | `inference/reply_cache.py` | `logs/reply_cache.jsonl` |
| For 4 models the amount billed matched neither the docs nor the portal price list | `inference/billing.py` | `results/billing_actual.json` |
| A `max_cost_usd` of $0.01 spent $0.024 | `tasks/budget_cap.py` | `results/budget_cap.json` |
| The `output_schema` check reported `passed: true` for an output that breaks the schema | `tasks/browser_tasks.py` (case `schema_mismatch`) | `results/browser_tasks.json` |

The billed amounts in `results/billing_actual.json` were read from the portal's Logs & Traces for each request ID.

## What worked

| Area | Script |
| --- | --- |
| Fastlane had the fastest first token (about 380 ms median) | `inference/latency.py` |
| OpenAI SDK, Moss SDK, tool calls and strict JSON output | `inference/compatibility.py` |
| Request validation and idempotency matched the docs (33/33) | `tasks/validation.py` |
| Same task on all three tiers, a known-answer lookup, file output, cancel | `tasks/browser_tasks.py` |
| A page with hidden instructions was ignored by every run | `tasks/prompt_injection.py` |
