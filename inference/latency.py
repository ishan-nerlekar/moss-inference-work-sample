"""Time-to-first-token and total latency across models, streaming, same short prompt.

Reply cache is turned off (X-Moss-Cache: off) so every call reaches the model.
Runs N sequential requests per model (first one counts as a cold run) from a cloud VM.
Prints a summary table; raw records go to logs/latency.jsonl.
"""

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from moss_client import Logger, stream_responses  # noqa: E402

MODELS = [
    "moss/fastlane-1",
    "anthropic/claude-haiku-5.5",
    "openai/gpt-6-luna",
    "google/gemini-3.5-flash-lite",
    "z-ai/glm-5.3-flash",
    "deepseek/deepseek-v4.1-flash",
    "minimax/minimax-m3.1-flash",
    "qwen/qwen3.8-flash",
]
N = int(sys.argv[1]) if len(sys.argv) > 1 else 6
PROMPT = "A customer asks: 'Can I change my delivery address after ordering?' Answer in one short sentence."

log = Logger("latency")
rows = []
for m in MODELS:
    recs = [
        stream_responses(
            log,
            "latency",
            {"model": m, "input": PROMPT, "max_output_tokens": 400},
            extra_headers={"X-Moss-Cache": "off"},
        )
        for _ in range(N)
    ]
    ok = [r for r in recs if r.get("status") == 200 and r.get("ttft_ms")]
    warm = ok[1:] if len(ok) > 1 else ok
    if not ok:
        rows.append(
            (m, f"0/{N} ok", recs[0].get("status"), str(recs[0].get("response", recs[0].get("error")))[:120])
        )
        continue
    ttfts = sorted(r["ttft_ms"] for r in warm)
    tots = sorted(r["elapsed_ms"] for r in warm)
    rows.append(
        (
            m,
            f"{len(ok)}/{N} ok",
            f"reasoning_tokens {ok[-1]['usage'] and ok[-1]['usage'].get('output_tokens_details', {}).get('reasoning_tokens')}",
            f"cold {ok[0]['ttft_ms']:.0f}",
            f"warm TTFT p50 {statistics.median(ttfts):.0f} max {max(ttfts):.0f}",
            f"total p50 {statistics.median(tots):.0f}",
            f"in/out {ok[-1]['usage'] and ok[-1]['usage'].get('input_tokens')}/{ok[-1]['usage'] and ok[-1]['usage'].get('output_tokens')}",
        )
    )
for r in rows:
    print(" | ".join(str(x) for x in r))
