"""For models whose portal price != docs price, send one request with a large input and long output,
record exact token usage + request id, then compare with the charge shown in the portal's Logs & Traces.
Expected charge under both price sheets is computed here (results/billing_expected.json).
The actual charge per request id was read from the portal's Logs & Traces (its /api/inference/requests
feed: costUsdMicro, vendorCostUsdMicro) and recorded in results/billing_actual.json.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from moss_client import Logger, call

PRICES = {  # (input, cached, output) USD / 1M tokens
    "moonshotai/kimi-k3": {"docs": (0.29, 0.25, 12.96), "portal": (0.2304, 0.2184, 19.20)},
    "deepseek/deepseek-v4.1-flash": {"docs": (0.054, 0.0072, 0.60), "portal": (0.168, 0.005, 0.504)},
    "deepseek/deepseek-v4.1-flash-1017": {"docs": (0.18, 0.0036, 0.72), "portal": (0.036, 0.0012, 0.24)},
    "minimax/minimax-m3.1-flash": {"docs": (0.09, 0.009, 0.36), "portal": (0.18, 0.018, 0.72)},
    "z-ai/glm-5.3-flash": {"docs": (0.18, 0.036, 0.60), "portal": (0.18, 0.036, 0.60)},  # control
}
para = (
    "Network operators run distributed systems where routers exchange state, converge on paths, "
    "and recover from link failures; observability depends on logs, counters and traces. "
)
LONG = para * 900  # ~20k tokens
log = Logger("billing")
out = []
for m, pr in PRICES.items():
    body = {
        "model": m,
        "input": LONG + "\n\nSummarise the text above in about 400 words.",
        "max_output_tokens": 2500,
    }
    st, d, h, rec = call(
        log, "billing", "POST", "/responses", body, extra_headers={"X-Moss-Cache": "off"}, timeout=300
    )
    u = d.get("usage", {}) if isinstance(d, dict) else {}
    i, c, o = (
        u.get("input_tokens", 0),
        u.get("input_tokens_details", {}).get("cached_tokens", 0),
        u.get("output_tokens", 0),
    )

    def cost(p):
        return round(((i - c) * p[0] + c * p[1] + o * p[2]) / 1e6, 6)

    row = {
        "model": m,
        "status": st,
        "request_id": rec["request_id"],
        "input": i,
        "cached": c,
        "output": o,
        "expected_docs_usd": cost(pr["docs"]),
        "expected_portal_usd": cost(pr["portal"]),
    }
    out.append(row)
    print(row)
Path(__file__).resolve().parent.parent.joinpath("results").mkdir(exist_ok=True)
Path(__file__).resolve().parent.parent.joinpath("results/billing_expected.json").write_text(
    json.dumps(out, indent=2)
)
