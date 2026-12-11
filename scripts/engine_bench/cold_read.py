"""엔진에 「처음 보는 글」을 읽혀 읽기 · 쓰기 속도를 잰다(llama-server /completion · 캐시 없이).

쓰는 법:
    python scripts/engine_bench/cold_read.py [--port 8099] [--slot 2] [--chars 20000] [--repeat 2] [--predict 16]

- 글은 이 저장소의 큰 .py 파일들에서 2만 자씩 자른다(파일 · 위치를 바꿔 가며 → 「처음 보는 글」).
  12-08: 같은 단어를 되풀이한 글은 낱말 표를 덜 건드려 빠르게 나온다(초당 3,500) — 실제 글로 재야 한다.
- 다른 칸이 일하는 중이면 끝날 때까지 기다린다(겹치면 숫자가 오염된다).
- 운영 엔진(8099)에 쓰면 그 칸에 데워 둔 앞부분이 지워진다 — 쉬는 때만.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "alture_jarvis")


def slots(port: int) -> list[dict]:
    return json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/slots", timeout=5))


def texts(chars: int, count: int, skip: int = 0) -> list[str]:
    files = sorted(glob.glob(os.path.join(ROOT, "*.py")), key=os.path.getsize, reverse=True)
    out = []
    for path in files[skip:]:
        body = open(path, encoding="utf-8").read()
        for start in range(5000, len(body) - chars, chars * 3):
            out.append(body[start:start + chars])
            if len(out) >= count:
                return out
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--slot", type=int, default=2)
    ap.add_argument("--chars", type=int, default=20000)
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--predict", type=int, default=16)
    ap.add_argument("--skip-files", type=int, default=0, help="큰 파일 몇 개를 건너뛰고 자를지(매번 다른 글)")
    args = ap.parse_args()
    for _ in range(120):
        if not any(s.get("is_processing") for s in slots(args.port)):
            break
        time.sleep(2)
    for text in texts(args.chars, args.repeat, args.skip_files):
        body = json.dumps({"prompt": text + f"\n#{time.time()}", "n_predict": args.predict, "cache_prompt": False,
                           "id_slot": args.slot}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{args.port}/completion", body, {"Content-Type": "application/json"})
        t = json.load(urllib.request.urlopen(req, timeout=1800))["timings"]
        busy = [s["id"] for s in slots(args.port) if s.get("is_processing")]
        print(f"{len(text)}자 → {t['prompt_n']}토큰 · 읽기 초당 {t['prompt_per_second']:.0f} · 쓰기 초당 {t['predicted_per_second']:.0f}"
              f" · 끝날 때 다른 칸 일함 {busy}", flush=True)


if __name__ == "__main__":
    main()
