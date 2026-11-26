"""Tasks API request validation and error contract. None of these should start a billable task
(except the idempotency pair, which is cancelled immediately)."""

import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from moss_client import Logger, call  # noqa: E402

log = Logger("task_validation")
results = []
OK = {
    "goal": "Return the page title of https://example.com",
    "environment": {"type": "browser", "start_url": "https://example.com"},
    "model": "moss-fast",
    "limits": {"max_runtime_seconds": 60, "max_cost_usd": 0.02},
}


def expect(name, body, want, code=None, hdrs=None, raw=None, method="POST", path="/tasks"):
    st, d, h, rec = call(log, name, method, path, body, extra_headers=hdrs, raw_body=raw)
    e = d.get("error") if isinstance(d, dict) else None
    e = e if isinstance(e, dict) else {}
    ok = st == want and (code is None or e.get("code") == code)
    results.append(
        {
            "case": name,
            "want": f"{want} {code or ''}",
            "got": f"{st} {e.get('code')}",
            "pass": ok,
            "message": e.get("message"),
            "request_id": rec.get("request_id"),
        }
    )
    if (
        st == 202 and want != 202 and isinstance(d, dict) and d.get("id")
    ):  # accidental task: stop it, keep a record
        cst, cd, _, _ = call(log, f"auto-cancel after {name}", "POST", f"/tasks/{d['id']}/cancel", None)
        results[-1]["accidental_task"] = d["id"]
    print(
        f"{'PASS' if ok else 'FAIL'}  {name:46s} want {want} {code or '':22s} got {st} {e.get('code')}  {str(e.get('message'))[:110]}"
    )
    return st, d, h


expect("unknown top-level field", {**OK, "foo": 1}, 400)
expect("environment.type=desktop", {**OK, "environment": {"type": "desktop"}}, 400)
expect("missing environment", {k: v for k, v in OK.items() if k != "environment"}, 400)
expect("missing goal", {k: v for k, v in OK.items() if k != "goal"}, 400)
expect("goal 20,001 chars", {**OK, "goal": "a" * 20001}, 400)
expect("start_url ftp://", {**OK, "environment": {"type": "browser", "start_url": "ftp://example.com"}}, 400)
expect(
    "start_url javascript:",
    {**OK, "environment": {"type": "browser", "start_url": "javascript:alert(1)"}},
    400,
)
expect(
    "start_url file://", {**OK, "environment": {"type": "browser", "start_url": "file:///etc/passwd"}}, 400
)
expect("model=moss-ultra (unknown)", {**OK, "model": "moss-ultra"}, 400, "model_not_found")
expect("effort=extreme", {**OK, "effort": "extreme"}, 400)
expect(
    "max_cost_usd=0.001 (<0.01)", {**OK, "limits": {"max_runtime_seconds": 60, "max_cost_usd": 0.001}}, 400
)
expect("max_cost_usd=51 (>50)", {**OK, "limits": {"max_runtime_seconds": 60, "max_cost_usd": 51}}, 400)
expect(
    "max_runtime_seconds=59 (<60)", {**OK, "limits": {"max_runtime_seconds": 59, "max_cost_usd": 0.02}}, 400
)
expect(
    "max_runtime_seconds=7201 (>7200)",
    {**OK, "limits": {"max_runtime_seconds": 7201, "max_cost_usd": 0.02}},
    400,
)
expect("max_cost_usd as string '1'", {**OK, "limits": {"max_runtime_seconds": 60, "max_cost_usd": "1"}}, 400)
expect(
    "output_schema type=array", {**OK, "output_schema": {"type": "array", "items": {"type": "string"}}}, 400
)
expect(
    "output_schema > 20,000 bytes",
    {**OK, "output_schema": {"type": "object", "description": "d" * 20100, "properties": {}}},
    400,
)
expect("metadata > 4,000 bytes", {**OK, "metadata": {"k": "v" * 4100}}, 400)
expect("body > 256 KiB", None, 413, raw=json.dumps({**OK, "metadata": {"k": "v" * 270000}}).encode())
expect("malformed JSON", None, 400, raw=b'{"goal": ')
expect("Idempotency-Key 256 chars", OK, 400, hdrs={"Idempotency-Key": "k" * 256})
expect("Idempotency-Key with space", OK, 400, hdrs={"Idempotency-Key": "has space"})
expect("GET unknown task id", None, 404, method="GET", path="/tasks/task_" + "0" * 32)
expect("GET malformed task id", None, 404, method="GET", path="/tasks/not-a-task")
expect("cancel unknown task", None, 404, path="/tasks/task_" + "0" * 32 + "/cancel")
expect("files of unknown task", None, 404, method="GET", path="/tasks/task_" + "0" * 32 + "/files")
expect("no auth", OK, 401, hdrs={"Authorization": ""})

# Idempotency: same key + same body -> replay; same key + different body -> 422
key = f"ishan-{uuid.uuid4().hex}"
st1, d1, h1 = expect("idempotency: first create", OK, 202, hdrs={"Idempotency-Key": key})
st2, d2, h2 = expect("idempotency: same key same body", OK, 202, hdrs={"Idempotency-Key": key})
results.append(
    {
        "case": "idempotency: same id + Idempotent-Replayed header",
        "pass": isinstance(d1, dict)
        and isinstance(d2, dict)
        and d1.get("id") == d2.get("id")
        and h2.get("idempotent-replayed") == "true",
        "got": f"{d1.get('id') if isinstance(d1, dict) else d1} / {d2.get('id') if isinstance(d2, dict) else d2} replayed={h2.get('idempotent-replayed')}",
    }
)
print(results[-1])
expect(
    "idempotency: same key different body",
    {**OK, "goal": OK["goal"] + " please"},
    422,
    "idempotency_key_reused",
    hdrs={"Idempotency-Key": key},
)
if isinstance(d1, dict) and d1.get("id"):
    expect(
        "files before task finishes",
        None,
        409,
        "task_not_finished",
        method="GET",
        path=f"/tasks/{d1['id']}/files",
    )
    st, d, h = expect("cancel the idempotency task", None, 200, path=f"/tasks/{d1['id']}/cancel")
    print(
        "   after cancel:",
        d.get("status") if isinstance(d, dict) else d,
        "cancel_requested=",
        d.get("cancel_requested") if isinstance(d, dict) else None,
    )

Path(__file__).resolve().parent.parent.joinpath("results/task_validation.json").write_text(
    json.dumps(results, indent=2)
)
print(f"\n{sum(r['pass'] for r in results)}/{len(results)} passed")
