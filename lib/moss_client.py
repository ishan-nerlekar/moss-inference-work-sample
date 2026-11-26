"""Small client for Moss Inference over raw HTTP and log every request/response to JSONL.

Every log line has: ts, test, method, path, status, request_id, elapsed_ms, ttft_ms (streams),
request body (truncated), response body (truncated) and selected headers. The key is never logged.
"""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://inference.moss.dev/v1"
ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


load_env()
PID = os.environ.get("MOSS_PROJECT_ID", "")
KEY = os.environ.get("MOSS_PROJECT_KEY", "")
AUTH = f"Bearer {PID}:{KEY}"

KEEP_HEADERS = (
    "x-moss-request-id",
    "retry-after",
    "x-should-retry",
    "idempotent-replayed",
    "content-type",
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-reset-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-tokens",
)


def _trunc(obj, n=4000):
    s = obj if isinstance(obj, str) else json.dumps(obj, default=str)
    return s if len(s) <= n else s[:n] + f"...[{len(s) - n} more chars]"


def _redact(s: str) -> str:
    return s.replace(KEY, "<KEY>") if KEY else s


class Logger:
    def __init__(self, name: str):
        self.path = LOG_DIR / f"{name}.jsonl"
        self.f = self.path.open("a")

    def write(self, rec: dict):
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **rec}
        self.f.write(_redact(json.dumps(rec, default=str)) + "\n")
        self.f.flush()
        return rec


def headers(extra=None, auth=True):
    h = {"Content-Type": "application/json"}
    if auth:
        h["Authorization"] = AUTH
    if extra:
        h.update(extra)
    return h


def call(
    log: Logger,
    test: str,
    method: str,
    path: str,
    body=None,
    extra_headers=None,
    auth=True,
    raw_body: bytes | None = None,
    timeout=120.0,
    client: httpx.Client | None = None,
):
    """Non-streaming call. Returns (status, parsed_json_or_text, headers, record)."""
    c = client or httpx.Client(timeout=timeout)
    t0 = time.perf_counter()
    try:
        if raw_body is not None:
            r = c.request(method, BASE + path, content=raw_body, headers=headers(extra_headers, auth))
        else:
            r = c.request(method, BASE + path, json=body, headers=headers(extra_headers, auth))
        elapsed = (time.perf_counter() - t0) * 1000
        try:
            data = r.json()
        except Exception:
            data = r.text
        rec = log.write(
            {
                "test": test,
                "method": method,
                "path": path,
                "status": r.status_code,
                "request_id": r.headers.get("x-moss-request-id"),
                "elapsed_ms": round(elapsed, 1),
                "headers": {k: v for k, v in r.headers.items() if k.lower() in KEEP_HEADERS},
                "request": _trunc(body if raw_body is None else f"<raw {len(raw_body)} bytes>", 1500),
                "response": _trunc(data),
            }
        )
        return r.status_code, data, r.headers, rec
    except Exception as e:
        rec = log.write(
            {
                "test": test,
                "method": method,
                "path": path,
                "status": None,
                "error": repr(e),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        )
        return None, None, {}, rec
    finally:
        if client is None:
            c.close()


def stream_responses(log: Logger, test: str, body: dict, extra_headers=None, timeout=120.0):
    """Streaming /responses call. Measures time to first output_text delta."""
    body = {**body, "stream": True}
    t0 = time.perf_counter()
    ttft = None
    text = []
    events = {}
    final = None
    status = None
    rid = None
    try:
        with httpx.Client(timeout=timeout) as c:
            with c.stream("POST", BASE + "/responses", json=body, headers=headers(extra_headers)) as r:
                status = r.status_code
                rid = r.headers.get("x-moss-request-id")
                if status != 200:
                    data = r.read().decode()
                    return log.write(
                        {
                            "test": test,
                            "status": status,
                            "request_id": rid,
                            "request": _trunc(body, 1500),
                            "response": _trunc(data),
                            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                        }
                    )
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        ev = json.loads(payload)
                    except Exception:
                        continue
                    et = ev.get("type", "?")
                    events[et] = events.get(et, 0) + 1
                    if et == "response.output_text.delta":
                        if ttft is None:
                            ttft = (time.perf_counter() - t0) * 1000
                        text.append(ev.get("delta", ""))
                    elif et in ("response.completed", "response.failed", "response.incomplete"):
                        final = ev.get("response", ev)
    except Exception as e:
        return log.write(
            {
                "test": test,
                "status": status,
                "request_id": rid,
                "error": repr(e),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        )
    total = (time.perf_counter() - t0) * 1000
    usage = (final or {}).get("usage") if isinstance(final, dict) else None
    return log.write(
        {
            "test": test,
            "status": status,
            "request_id": rid,
            "model": body.get("model"),
            "ttft_ms": round(ttft, 1) if ttft else None,
            "elapsed_ms": round(total, 1),
            "usage": usage,
            "final_status": (final or {}).get("status") if isinstance(final, dict) else None,
            "event_types": events,
            "output_text": _trunc("".join(text), 1500),
            "request": _trunc(body, 800),
        }
    )
