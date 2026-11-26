"""OpenAI SDK + Moss SDK compatibility, tool calling, structured output, retrieval, and error contract.

Every case prints PASS/FAIL against what the docs say should happen. Raw records: logs/compatibility.jsonl
"""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from moss_client import BASE, KEY, PID, Logger, call  # noqa: E402

log = Logger("compatibility")
NC = {"X-Moss-Cache": "off"}
results = []


def check(name, ok, detail=""):
    results.append({"case": name, "pass": bool(ok), "detail": str(detail)[:300]})
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:200]}")


def err(d):
    e = (d or {}).get("error") if isinstance(d, dict) else None
    return e if isinstance(e, dict) else {"message": str(e if e is not None else d)[:200]}


# ---------- OpenAI SDK ----------
from openai import OpenAI  # noqa: E402

oa = OpenAI(base_url=BASE, api_key=f"{PID}:{KEY}", default_headers=NC)
try:
    r = oa.chat.completions.create(
        model="moss/fastlane-1", messages=[{"role": "user", "content": "Say hi in 3 words."}], max_tokens=20
    )
    check("openai sdk chat.completions", r.choices[0].message.content, r.choices[0].message.content)
except Exception as e:
    check("openai sdk chat.completions", False, repr(e))
try:
    r = oa.responses.create(
        model="anthropic/claude-haiku-5.5", input="Say hi in 3 words.", max_output_tokens=20
    )
    check("openai sdk responses (haiku)", r.output_text, r.output_text)
except Exception as e:
    check("openai sdk responses (haiku)", False, repr(e))
try:
    chunks = [
        c
        for c in oa.chat.completions.create(
            model="moss/fastlane-1",
            stream=True,
            max_tokens=40,
            messages=[{"role": "user", "content": "Count from 1 to 15 separated by spaces."}],
        )
    ]
    text = "".join((c.choices[0].delta.content or "") for c in chunks if c.choices)
    check("openai sdk chat stream", len(chunks) > 3 and "15" in text, f"{len(chunks)} chunks: {text!r}")
except Exception as e:
    check("openai sdk chat stream", False, repr(e))

# ---------- Moss SDK ----------
try:
    from moss import MossInference

    async def moss_sdk():
        c = MossInference(PID, KEY)
        r = await c.responses.create(input="Name one prime number above 100. Only the number.")
        return r.output_text

    out = asyncio.run(moss_sdk())
    check("moss sdk MossInference.responses.create", out, out)
except Exception as e:
    check("moss sdk MossInference.responses.create", False, repr(e))

# ---------- Tool calling (manual loop) ----------
tools = [
    {
        "type": "function",
        "function": {
            "name": "get_order_status",
            "description": "Look up an order",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    }
]
for m in ["moss/fastlane-1", "anthropic/claude-haiku-5.5"]:
    msgs = [{"role": "user", "content": "Where is my order A-1042?"}]
    st, d, h, rec = call(
        log,
        f"tool_call_1 {m}",
        "POST",
        "/chat/completions",
        {"model": m, "messages": msgs, "tools": tools, "max_tokens": 200},
        extra_headers=NC,
    )
    tc = (d.get("choices") or [{}])[0].get("message", {}).get("tool_calls") if isinstance(d, dict) else None
    ok1 = bool(tc) and json.loads(tc[0]["function"]["arguments"]).get("order_id") == "A-1042"
    check(f"tool call emitted ({m})", ok1, tc)
    if ok1:
        msgs += [
            d["choices"][0]["message"],
            {
                "role": "tool",
                "tool_call_id": tc[0]["id"],
                "content": json.dumps({"status": "out for delivery", "eta": "6pm today"}),
            },
        ]
        st, d, h, rec = call(
            log,
            f"tool_call_2 {m}",
            "POST",
            "/chat/completions",
            {"model": m, "messages": msgs, "tools": tools, "max_tokens": 200},
            extra_headers=NC,
        )
        txt = d["choices"][0]["message"].get("content") if st == 200 else d
        check(f"tool result used in answer ({m})", st == 200 and "6" in str(txt), txt)

# ---------- Structured output ----------
schema = {
    "type": "json_schema",
    "json_schema": {
        "name": "city",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["city", "country", "population_millions"],
            "properties": {
                "city": {"type": "string"},
                "country": {"type": "string"},
                "population_millions": {"type": "number"},
            },
        },
    },
}
for m in ["moss/fastlane-1", "anthropic/claude-haiku-5.5"]:
    st, d, h, rec = call(
        log,
        f"structured {m}",
        "POST",
        "/chat/completions",
        {
            "model": m,
            "messages": [{"role": "user", "content": "Tell me about Pune."}],
            "response_format": schema,
            "max_tokens": 200,
        },
        extra_headers=NC,
    )
    try:
        obj = json.loads(d["choices"][0]["message"]["content"])
        check(
            f"structured output valid JSON w/ keys ({m})",
            set(obj) == {"city", "country", "population_millions"},
            obj,
        )
    except Exception as e:
        check(f"structured output valid JSON w/ keys ({m})", False, f"{st} {str(d)[:200]} {e!r}")

# ---------- Retrieval ----------
st, d, h, rec = call(
    log,
    "retrieval index",
    "POST",
    "/chat/completions",
    {
        "model": "moss/fastlane-1",
        "max_tokens": 200,
        "messages": [{"role": "user", "content": "What products do you have? Name two, briefly."}],
    },
    extra_headers={**NC, "X-Moss-Indexes": "product-search-context"},
)
check(
    "retrieval with project index",
    st == 200 and h.get("x-moss-retrieve-ms") is not None,
    f"{st} retrieve_ms={h.get('x-moss-retrieve-ms')} prompt_tokens={(d.get('usage') or {}).get('prompt_tokens') if isinstance(d, dict) else ''} "
    f"{(d['choices'][0]['message']['content'] if st == 200 else d)}",
)


# ---------- Error contract ----------
def expect(name, body, want_status, want_code=None, path="/responses", hdrs=None, raw=None):
    st, d, h, rec = call(
        log,
        f"err {name}",
        "POST",
        path,
        body,
        extra_headers={**NC, **(hdrs or {})},
        raw_body=raw,
        timeout=180,
    )
    e = err(d)
    ok = st == want_status and (want_code is None or e.get("code") == want_code)
    check(
        f"error: {name} -> {want_status} {want_code or ''}",
        ok,
        f"got {st} code={e.get('code')} type={e.get('type')} msg={e.get('message')} rid={rec.get('request_id')}",
    )


expect("unknown model", {"model": "moss/does-not-exist", "input": "hi"}, 400, "model_not_found")
expect(
    "temperature on anthropic (refused field)",
    {"model": "anthropic/claude-haiku-5.5", "input": "hi", "temperature": 0.2},
    400,
    "unsupported_parameter",
)
expect(
    "index not in project",
    {"model": "moss/fastlane-1", "input": "hi"},
    403,
    None,
    hdrs={"X-Moss-Indexes": "someone-elses-index"},
)
expect(
    "33 unknown indexes (>32)",
    {"model": "moss/fastlane-1", "input": "hi"},
    400,
    None,
    hdrs={"X-Moss-Indexes": ",".join(f"i{i}" for i in range(33))},
)
expect(
    "33 x real index name (>32)",
    {"model": "moss/fastlane-1", "input": "hi"},
    400,
    None,
    hdrs={"X-Moss-Indexes": ",".join(["product-search-context"] * 33)},
)
expect("malformed JSON", None, 400, None, raw=b'{"model": "moss/fastlane-1", "input": ')
expect("empty input string", {"model": "moss/fastlane-1", "input": ""}, 400)
expect(
    "negative max_output_tokens", {"model": "moss/fastlane-1", "input": "hi", "max_output_tokens": -5}, 400
)
expect(
    "haiku prompt > 64k on Moss key",
    {"model": "anthropic/claude-haiku-5.5", "input": "word " * 70000, "max_output_tokens": 5},
    400,
    "context_length_exceeded",
)
expect("body > 4 MB", {"model": "moss/fastlane-1", "input": "x" * (4 * 1024 * 1024 + 10)}, 413)
expect(
    "fastlane prompt > 262,144 tokens",
    {"model": "moss/fastlane-1", "input": "word " * 300000, "max_output_tokens": 5},
    400,
    "context_length_exceeded",
)

Path(__file__).resolve().parent.parent.joinpath("results/compatibility.json").write_text(
    json.dumps(results, indent=2)
)
print(f"\n{sum(r['pass'] for r in results)}/{len(results)} passed")
