"""생각 방식별 쓰기 속도 통제 시험(12-08) — 같은 긴 대화 · 같은 칸 · 칸 비우고 재기.

쓰기:  python scripts/engine_bench/think_mode_decode.py [--tokens 38000] [--reps 3] [--predict 300]

  가) 진짜 끔(enable_thinking False)
  나) 켬 템플릿 + 생각 예산 0 (12-08 「앞부분 하나」 방식)
  다) 켬(생각 허용)
매 판 전에 엔진 칸을 모두 비운다(다른 칸 기록이 어텐션에 끼는 것 · `--kv-unified` 를 빼고 잰다).
엔진 직접(127.0.0.1:8099) — 손자리 본체가 쉬는 중에만 돌린다(본체 /health 가 idle 이 아니면 멈춘다).
"""
from __future__ import annotations

import argparse
import json
import statistics
import urllib.request

ENGINE = "http://127.0.0.1:8099"
BODY = "http://127.0.0.1:8091/health"


def _post(path, body, timeout=600):
    req = urllib.request.Request(ENGINE + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def _erase():
    for slot in json.load(urllib.request.urlopen(ENGINE + "/slots", timeout=10)):
        _post(f"/slots/{slot['id']}?action=erase", {})


def _messages(tokens):
    para = ("The engine reads a long transcript of browser observations, tool results and notes about "
            "graphics cards, quantization levels, context lengths and offloading. ")
    text = para * max(1, int(tokens * 4 / len(para)))
    return [{"role": "system", "content": "You are a careful research assistant."},
            {"role": "user", "content": text + "\n\nWrite a detailed multi-paragraph summary of the notes above."}]


VARIANTS = {
    "가_진짜끔": {"chat_template_kwargs": {"enable_thinking": False}},
    "나_켬+예산0": {"chat_template_kwargs": {"reasoning_effort": "high", "preserve_thinking": True},
                  "reasoning_budget_tokens": 0, "reasoning_budget_message": "\n"},
    "다_켬": {"chat_template_kwargs": {"reasoning_effort": "high", "preserve_thinking": True}},
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", type=int, default=38000)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--predict", type=int, default=300)
    args = ap.parse_args()
    state = json.load(urllib.request.urlopen(BODY, timeout=6)).get("state")
    if state != "idle":
        raise SystemExit(f"본체가 쉬는 중이 아님({state}) — 멈춘다")
    msgs = _messages(args.tokens)
    out = {}
    for name, extra in VARIANTS.items():
        speeds = []
        for _ in range(args.reps):
            _erase()
            d = _post("/v1/chat/completions", {"model": "x", "messages": msgs, "max_tokens": args.predict,
                                               "temperature": 0.7, "stream": False, **extra})
            t = d.get("timings") or {}
            speeds.append(t.get("predicted_per_second") or 0)
            prompt_n = t.get("prompt_n")
        out[name] = speeds
        print(f"{name}: 쓰기 {[round(s, 1) for s in speeds]} 가운데 {statistics.median(speeds):.1f}/초 · 읽은 토큰 {prompt_n}")
    _erase()
    return out


if __name__ == "__main__":
    main()
