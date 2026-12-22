import os
import json, pathlib, urllib.request, time, sys
r = pathlib.Path(__file__).resolve().parent
label = sys.argv[1]
out = pathlib.Path(os.environ["VAL_OUT"]) / label / "quality"
out.mkdir(parents=True, exist_ok=True)
cases = json.loads((r / "quality-cases.json").read_text())
rows = []
for c in cases:
    body = dict(
        model=os.environ["VAL_MODEL"],
        messages=[dict(role="user", content=c["prompt"])],
        temperature=0,
        seed=360035,
        max_tokens=int(os.environ.get("QUALITY_MAX_TOKENS", "2048")),
        cache_prompt=False,
        chat_template_kwargs={"enable_thinking": os.environ.get("ENABLE_THINKING", "1") == "1"},
    )
    req = urllib.request.Request(
        os.environ.get("VAL_URL", "http://127.0.0.1:8080") + "/v1/chat/completions",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    start = time.monotonic()
    with urllib.request.urlopen(req, timeout=600) as f:
        d = json.load(f)
    text = d["choices"][0]["message"]["content"].strip()
    value = text
    if text.startswith("```") and text.endswith("```"):
        value = "\n".join(text.splitlines()[1:-1]).strip()
    if c["kind"] == "json":
        try:
            passed = json.loads(value) == c["expected"]
        except Exception:
            passed = False
    else:
        passed = value == c["expected"]
    row = dict(
        id=c["id"],
        kind=c["kind"],
        passed=passed,
        response=text,
        expected=c["expected"],
        elapsed_s=time.monotonic() - start,
        finish_reason=d["choices"][0]["finish_reason"],
        strict_no_code_fence=not text.startswith("```"),
        completion_tokens=d.get("usage", {}).get("completion_tokens"),
        reasoning_chars=len(d["choices"][0]["message"].get("reasoning_content") or ""),
    )
    (out / (c["id"] + ".json")).write_text(json.dumps(dict(case=c, request=body, response=d), indent=2, ensure_ascii=False))
    rows.append(row)
    (out / "summary.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    print(json.dumps(row, ensure_ascii=False), flush=True)
print("score", sum(x["passed"] for x in rows), "/", len(rows), flush=True)
