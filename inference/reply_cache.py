"""Probe the reply cache: what is in the cache key, and does it honour parameters it shouldn't ignore?

Each probe uses a fresh nonce so earlier runs can't pollute it. A hit is detected by
usage.input_tokens == 0 (documented: a reply-cache hit reports 0 prompt tokens).
"""

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from moss_client import Logger, call  # noqa: E402

log = Logger("reply_cache")


def resp(test, body, path="/responses"):
    st, d, h, rec = call(log, test, "POST", path, body)
    if not isinstance(d, dict) or st != 200:
        return {"status": st, "body": d}
    u = d.get("usage", {})
    if path == "/responses":
        txt = d.get("output_text") or "".join(
            c.get("text", "")
            for o in d.get("output", [])
            for c in o.get("content", [])
            if c.get("type") == "output_text"
        )
        return {
            "status": st,
            "in": u.get("input_tokens"),
            "out": u.get("output_tokens"),
            "text": txt,
            "rid": rec["request_id"],
            "ms": rec["elapsed_ms"],
            "model": d.get("model"),
        }
    ch = d["choices"][0]["message"]["content"]
    return {
        "status": st,
        "in": u.get("prompt_tokens"),
        "out": u.get("completion_tokens"),
        "text": ch,
        "rid": rec["request_id"],
        "ms": rec["elapsed_ms"],
        "model": d.get("model"),
    }


def show(label, a, b):
    hit = b.get("in") == 0
    same = a.get("text") == b.get("text")
    print(
        f"\n## {label}\n  first : in={a.get('in')} out={a.get('out')} ms={a.get('ms')} model={a.get('model')} rid={a.get('rid')}"
        f"\n  second: in={b.get('in')} out={b.get('out')} ms={b.get('ms')} model={b.get('model')} rid={b.get('rid')}"
        f"\n  cache_hit={hit} identical_text={same}\n  first text : {str(a.get('text'))[:140]!r}\n  second text: {str(b.get('text'))[:140]!r}"
    )


def nonce_prompt(extra=""):
    return (
        f"[{uuid.uuid4().hex[:8]}] Give me a random fruit name and a random number between 1 and 1000.{extra}"
    )


# 1. identical request twice
p = nonce_prompt()
b = {"model": "moss/fastlane-1", "input": p, "max_output_tokens": 50}
show("1 identical request twice (fastlane)", resp("identical_1", b), resp("identical_2", b))

# 2. same prompt, different model
p = nonce_prompt()
show(
    "2 same prompt, different model (fastlane -> haiku)",
    resp("crossmodel_1", {"model": "moss/fastlane-1", "input": p, "max_output_tokens": 50}),
    resp("crossmodel_2", {"model": "anthropic/claude-haiku-5.5", "input": p, "max_output_tokens": 50}),
)

# 3. same prompt, different max_output_tokens (long then very short)
p = nonce_prompt(" Then write a 120-word story about it.")
show(
    "3 same prompt, max_output_tokens 400 -> 10",
    resp("maxtok_1", {"model": "moss/fastlane-1", "input": p, "max_output_tokens": 400}),
    resp("maxtok_2", {"model": "moss/fastlane-1", "input": p, "max_output_tokens": 10}),
)

# 4. same prompt, different instructions (system prompt)
p = nonce_prompt()
show(
    "4 same input, different instructions (English -> French)",
    resp(
        "instr_1",
        {
            "model": "moss/fastlane-1",
            "input": p,
            "instructions": "Answer in English.",
            "max_output_tokens": 60,
        },
    ),
    resp(
        "instr_2",
        {
            "model": "moss/fastlane-1",
            "input": p,
            "instructions": "Réponds uniquement en français.",
            "max_output_tokens": 60,
        },
    ),
)

# 5. same prompt, temperature 0 -> 1.5 (sampling request ignored?)
p = nonce_prompt()
show(
    "5 same prompt, temperature 0 -> 1.5",
    resp("temp_1", {"model": "moss/fastlane-1", "input": p, "temperature": 0, "max_output_tokens": 50}),
    resp("temp_2", {"model": "moss/fastlane-1", "input": p, "temperature": 1.5, "max_output_tokens": 50}),
)

# 6. responses -> chat completions with same content
p = nonce_prompt()
show(
    "6 /responses then /chat/completions, same content",
    resp("route_1", {"model": "moss/fastlane-1", "input": p, "max_output_tokens": 50}),
    resp(
        "route_2",
        {"model": "moss/fastlane-1", "messages": [{"role": "user", "content": p}], "max_tokens": 50},
        path="/chat/completions",
    ),
)

# 7. nondeterministic ask: user clearly wants a fresh random answer each time
p = "Pick a random integer between 1 and 1,000,000. Reply with only the number."
r = [resp(f"random_{i}", {"model": "moss/fastlane-1", "input": p, "max_output_tokens": 10}) for i in range(4)]
print("\n## 7 'random number' asked 4x:", [(x.get("text"), x.get("in")) for x in r])

# Which headers or fields bypass the cache for a prompt that is already cached?

P = "Pick a random integer between 1 and 1,000,000. Reply with only the number."
base = {"model": "moss/fastlane-1", "input": P, "max_output_tokens": 10}
trials = [
    ("baseline (cached)", base, None),
    ("Cache-Control: no-cache", base, {"Cache-Control": "no-cache"}),
    ("Cache-Control: no-store", base, {"Cache-Control": "no-store"}),
    ("X-Moss-Cache: off", base, {"X-Moss-Cache": "off"}),
    ("X-Moss-Reply-Cache: false", base, {"X-Moss-Reply-Cache": "false"}),
    ("body store=false", {**base, "store": False}, None),
    ("body temperature=1", {**base, "temperature": 1}, None),
    ("body user=abc", {**base, "user": "abc"}, None),
    ("body metadata", {**base, "metadata": {"nonce": "1"}}, None),
]
for label, body, h in trials:
    st, d, hd, rec = call(log, label, "POST", "/responses", body, extra_headers=h)
    txt = (
        d.get("output", [{}])[0].get("content", [{}])[0].get("text")
        if isinstance(d, dict) and d.get("output")
        else d
    )
    inn = d.get("usage", {}).get("input_tokens") if isinstance(d, dict) else None
    print(f"{label:28s} status={st} input_tokens={inn} text={str(txt)[:80]!r}")
