#!/usr/bin/env python3
"""jp_sample.py <out.json> [max_tokens] : 3 Japanese chat prompts with room for reasoning; keeps reasoning + answer."""
import json, os, sys, time, urllib.request
prompts = [
    "DHCPの仕組みを初心者向けに3段落で説明してください。",
    "取引先へ納期遅延をお詫びするメールの文面を作成してください。",
    "機械学習の過学習とは何か、防ぐ方法と合わせて説明してください。",
]
mt = int(sys.argv[2]) if len(sys.argv) > 2 else 1500
model = os.environ.get("VAL_MODEL", "mistral-5-nano-iq2_xxs")
rows = []
for p in prompts:
    body = dict(model=model, messages=[dict(role="user", content=p)], temperature=0, seed=360035, max_tokens=mt, cache_prompt=False)
    t = time.monotonic()
    d = json.load(
        urllib.request.urlopen(
            urllib.request.Request(
                os.environ.get("VAL_URL", "http://127.0.0.1:8080") + "/v1/chat/completions",
                json.dumps(body).encode(),
                {"Content-Type": "application/json"},
            ),
            timeout=1800,
        )
    )
    m = d["choices"][0]["message"]
    rows.append(
        dict(
            prompt=p,
            reasoning=m.get("reasoning_content"),
            answer=m.get("content"),
            finish=d["choices"][0]["finish_reason"],
            usage=d["usage"],
            tps=d["timings"]["predicted_per_second"],
            elapsed_s=round(time.monotonic() - t, 1),
        )
    )
    print(json.dumps({k: v for k, v in rows[-1].items() if k not in ("reasoning", "answer")}, ensure_ascii=False), flush=True)
json.dump(rows, open(sys.argv[1], "w"), ensure_ascii=False, indent=1)
