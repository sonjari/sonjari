"""추측 생성(--spec-type) 켬/끔 쓰기 속도 재기(12-08) — 떠 있는 엔진 하나에 같은 질문을 넣어 쓰기 속도 · 수락 수를 본다.

쓰기:  python scripts/engine_bench/spec_probe.py <포트> <이름표> [반복=2]
질문 둘: 짧은 문맥(문서 쓰기) · 긴 문맥(약 3만 토큰 노트 뒤 표 문서 쓰기). 각 500토큰 쓰기 · 생각 끔.
"""
from __future__ import annotations

import json
import sys
import urllib.request

PORT = int(sys.argv[1])
LABEL = sys.argv[2] if len(sys.argv) > 2 else "?"
REPS = int(sys.argv[3]) if len(sys.argv) > 3 else 2

ASK = ("Write a markdown report with a table of 15 graphics cards (name, VRAM, bandwidth, typical tokens per second "
       "for a 35B MoE model) and three paragraphs of analysis.")
NOTES = ("Note: a user ran a 35B mixture-of-experts model on a 16GB card with partial offloading and reported read and "
         "write speeds, context length and quantization. ")


def ask(content: str) -> dict:
    body = {"model": "x", "max_tokens": 500, "temperature": 0.7, "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": content}]}
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=900)).get("timings") or {}


for name, content in (("짧은 문맥", ASK), ("긴 문맥", NOTES * 1100 + "\n\n" + ASK)):
    for i in range(REPS):
        t = ask(content)
        drafted, accepted = t.get("draft_n"), t.get("draft_n_accepted")
        rate = f"{accepted}/{drafted}" if drafted else "-"
        print(json.dumps({"설정": LABEL, "시험": name, "회": i + 1, "읽은 토큰": t.get("prompt_n"),
                          "쓰기/초": round(t.get("predicted_per_second") or 0, 1), "쓴 토큰": t.get("predicted_n"),
                          "추측 수락": rate}, ensure_ascii=False), flush=True)
