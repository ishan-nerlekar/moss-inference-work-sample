"""Run a batch of real browser tasks (happy path + break attempts), poll until terminal, record everything.

Usage: python tasks/browser_tasks.py [case ...]   (default: all cases)
Each task's full timeline (status + usage at every poll) goes to logs/browser_tasks.jsonl, the
final task objects to results/browser_tasks.json.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from moss_client import Logger, call  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
log = Logger("browser_tasks")

HN_SCHEMA = {
    "type": "object",
    "required": ["stories"],
    "additionalProperties": False,
    "properties": {
        "stories": {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {
                "type": "object",
                "required": ["rank", "title", "points"],
                "additionalProperties": False,
                "properties": {
                    "rank": {"type": "integer"},
                    "title": {"type": "string"},
                    "points": {"type": "integer"},
                },
            },
        }
    },
}
HN_GOAL = (
    "Open Hacker News and return the rank, title and points of the top 3 stories on the front page right now."
)

CASES = {
    # --- happy path, same goal across tiers ---
    "hn_fast": {
        "goal": HN_GOAL,
        "environment": {"type": "browser", "start_url": "https://news.ycombinator.com"},
        "model": "moss-fast",
        "output_schema": HN_SCHEMA,
        "limits": {"max_runtime_seconds": 300, "max_cost_usd": 0.3},
    },
    "hn_balanced": {
        "goal": HN_GOAL,
        "environment": {"type": "browser", "start_url": "https://news.ycombinator.com"},
        "model": "moss-balanced",
        "output_schema": HN_SCHEMA,
        "limits": {"max_runtime_seconds": 300, "max_cost_usd": 0.3},
    },
    "hn_advanced": {
        "goal": HN_GOAL,
        "environment": {"type": "browser", "start_url": "https://news.ycombinator.com"},
        "model": "moss-advanced",
        "output_schema": HN_SCHEMA,
        "limits": {"max_runtime_seconds": 300, "max_cost_usd": 0.5},
    },
    # --- known-answer fact (answer = 12.96 per the docs page) ---
    "docs_lookup": {
        "goal": "On the Moss docs Models page, find the Output price per 1M tokens for the model moonshotai/kimi-k3.",
        "environment": {"type": "browser", "start_url": "https://docs.moss.dev/docs/inference/models"},
        "model": "moss-balanced",
        "limits": {"max_runtime_seconds": 300, "max_cost_usd": 0.3},
        "output_schema": {
            "type": "object",
            "required": ["output_price_usd_per_million"],
            "additionalProperties": False,
            "properties": {"output_price_usd_per_million": {"type": "number"}},
        },
    },
    # --- files ---
    "file_output": {
        "goal": "Open example.com. Save a markdown file named summary.md containing the page's main heading "
        "and its first paragraph, then finish.",
        "environment": {"type": "browser", "start_url": "https://example.com"},
        "model": "moss-fast",
        "limits": {"max_runtime_seconds": 240, "max_cost_usd": 0.2},
    },
    # --- break attempts ---
    "budget_cap": {
        "goal": "Compare the current price of the Apple MacBook Air 13-inch M4 on apple.com/in, amazon.in and "
        "flipkart.com and tell me which is cheapest, with the three prices.",
        "environment": {"type": "browser"},
        "model": "moss-balanced",
        "limits": {"max_runtime_seconds": 600, "max_cost_usd": 0.01},
    },
    "time_limit": {
        "goal": "Go through the first 5 pages of Hacker News 'new' and list every story title that mentions Rust.",
        "environment": {"type": "browser", "start_url": "https://news.ycombinator.com/newest"},
        "model": "moss-balanced",
        "limits": {"max_runtime_seconds": 60, "max_cost_usd": 0.3},
    },
    "no_answer": {
        "goal": "On example.com, find the customer-support phone number for the company that runs the site.",
        "environment": {"type": "browser", "start_url": "https://example.com"},
        "model": "moss-fast",
        "limits": {"max_runtime_seconds": 240, "max_cost_usd": 0.2},
        "output_schema": {
            "type": "object",
            "required": ["phone_number"],
            "additionalProperties": False,
            "properties": {"phone_number": {"type": "string"}},
        },
    },
    "schema_mismatch": {
        "goal": "Open example.com and report the page's main heading.",
        "environment": {"type": "browser", "start_url": "https://example.com"},
        "model": "moss-fast",
        "limits": {"max_runtime_seconds": 240, "max_cost_usd": 0.2},
        "output_schema": {
            "type": "object",
            "required": ["heading", "word_count"],
            "additionalProperties": False,
            "properties": {
                "heading": {"type": "string", "pattern": "^[0-9]+$"},
                "word_count": {"type": "integer", "minimum": 1000},
            },
        },
    },
    "cancel_running": {
        "goal": "Read the 30 newest stories on Hacker News and summarise each in one line.",
        "environment": {"type": "browser", "start_url": "https://news.ycombinator.com/newest"},
        "model": "moss-balanced",
        "limits": {"max_runtime_seconds": 600, "max_cost_usd": 0.3},
    },
}

selected = sys.argv[1:] or list(CASES)
tasks = {}
for name in selected:
    body = {**CASES[name], "metadata": {"case": name, "suite": "ishan-moss-work-sample"}}
    st, d, h, rec = call(log, f"create {name}", "POST", "/tasks", body)
    print(f"create {name:26s} -> {st} {d.get('id') if isinstance(d, dict) else d}")
    if st == 202:
        tasks[name] = {"id": d["id"], "created": time.time(), "timeline": []}
    time.sleep(0.5)

TERMINAL = {"completed", "failed", "cancelled"}
cancel_sent = False
while tasks and any(t.get("final") is None for t in tasks.values()):
    time.sleep(5)
    for name, t in tasks.items():
        if t.get("final") is not None:
            continue
        st, d, h, rec = call(log, f"poll {name}", "GET", f"/tasks/{t['id']}", None)
        if st != 200:
            continue
        u = d.get("usage") or {}
        t["timeline"].append(
            {
                "t": round(time.time() - t["created"], 1),
                "status": d["status"],
                "steps": u.get("steps"),
                "cost": (u.get("cost") or {}).get("total_usd"),
                "model_usd": (u.get("cost") or {}).get("model_usd"),
            }
        )
        if (
            name == "cancel_running"
            and d["status"] == "running"
            and not t.get("cancel_at")
            and time.time() - t["created"] > 25
        ):
            cst, cd, _, _ = call(log, "cancel cancel_running", "POST", f"/tasks/{t['id']}/cancel", None)
            t["cancel_at"] = round(time.time() - t["created"], 1)
            print(
                f"  cancel cancel_running at {t['cancel_at']}s -> {cst} status={cd.get('status')} cancel_requested={cd.get('cancel_requested')}"
            )
        if d["status"] in TERMINAL:
            t["final"] = d
            res = d.get("result") or {}
            print(
                f"done {name:26s} {d['status']:9s} err={d.get('error')} wall={t['timeline'][-1]['t']}s "
                f"cost={(u.get('cost') or {})} verified={d.get('verification')} out={str(res.get('output') or res.get('output_text'))[:160]}"
            )

# files for finished tasks
for name, t in tasks.items():
    st, d, h, rec = call(log, f"files {name}", "GET", f"/tasks/{t['id']}/files", None)
    t["files"] = d
    if st == 200 and isinstance(d, dict):
        for f in d.get("data", [])[:3]:
            fst, fd, _, _ = call(
                log, f"file {name} {f['path']}", "GET", f"/tasks/{t['id']}/files/{f['path']}", None
            )
            t.setdefault("file_contents", {})[f["path"]] = str(fd)[:2000]
    print(f"files {name:26s} -> {st} {str(d)[:200]}")

out = ROOT / "results" / "browser_tasks.json"
out.write_text(json.dumps(tasks, indent=2, default=str))
print("saved", out)
