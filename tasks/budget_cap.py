"""Is the max_cost_usd overshoot repeatable across tiers and caps? Same multi-site goal, five runs."""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from moss_client import Logger, call  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
log = Logger("budget_cap")
LONG_GOAL = (
    "Compare the current price of the Apple MacBook Air 13-inch M4 on apple.com/in, amazon.in and flipkart.com "
    "and tell me which is cheapest, with the three prices."
)

caps = [
    ("moss-fast", 0.01),
    ("moss-balanced", 0.01),
    ("moss-advanced", 0.01),
    ("moss-balanced", 0.05),
    ("moss-advanced", 0.10),
]
ids = {}
for model, cap in caps:
    st, d, h, rec = call(
        log,
        f"budget create {model} {cap}",
        "POST",
        "/tasks",
        {
            "goal": LONG_GOAL,
            "environment": {"type": "browser"},
            "model": model,
            "limits": {"max_runtime_seconds": 600, "max_cost_usd": cap},
        },
    )
    ids[(model, cap)] = d.get("id") if isinstance(d, dict) else None

summary = []
pending = dict(ids)
while pending:
    time.sleep(5)
    for k, tid in list(pending.items()):
        st, d, h, rec = call(log, f"budget poll {k}", "GET", f"/tasks/{tid}", None)
        if st == 200 and d["status"] in ("completed", "failed", "cancelled"):
            c = d["usage"]["cost"]
            row = {
                "model": k[0],
                "cap_usd": k[1],
                "task": tid,
                "status": d["status"],
                "error": d.get("error"),
                "model_usd": c["model_usd"],
                "total_usd": c["total_usd"],
                "steps": d["usage"]["steps"],
                "overshoot_x": round(c["model_usd"] / k[1], 2),
            }
            summary.append(row)
            print(row)
            pending.pop(k)

(ROOT / "results" / "budget_cap.json").write_text(json.dumps(summary, indent=2, default=str))
