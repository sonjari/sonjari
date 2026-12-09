"""16GB 카드 설정을 3090 에서 흉내 내 재기(12-08) — 제품 코드(`engine_argv`)가 만드는 실행 인자 그대로 띄운다.

쓰기:  python scripts/engine_bench/sim_16gb.py [--tokens 85000] [--kv q8_0,f16]

재는 것(후보마다):
  - 모델을 올린 직후 · 긴 대화(약 6만 토큰)를 읽고 300토큰 쓴 뒤의 **그래픽카드 사용량 최대**(nvidia-smi · 0.5초 간격)
  - 그 긴 대화의 읽기 · 쓰기 속도(초당) — 3090 대역폭이라 손님 16GB 카드 속도로 옮기지 말 것(비율만 본다)
손자리 본체 · 엔진을 내린 상태에서만 돌린다(포트 8199 · 3090 만).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from alture_jarvis import engine_runtime as er  # noqa: E402

EXE = r"D:\tools\llama.cpp-b12973\llama-server.exe"
MODEL = r"D:\models\qwen4\Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf"
PORT = 8199


def vram_mib() -> int:
    out = subprocess.run(["nvidia-smi", "-i", "0", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.strip()
    return int(out or 0)


def post(path, body, timeout=900):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def ready(timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=3)
            return True
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return False


def run(profile, tokens):
    argv = [str(a) for a in er.engine_argv(EXE, MODEL, profile, str(Path(os.environ["TEMP"]) / "sim16_slots"),
                                         projector=None, port=PORT, ram_gib=64)]
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": "0"}
    base = vram_mib()
    proc = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=0x08000000)
    peak = [0]
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            peak[0] = max(peak[0], vram_mib())
            time.sleep(0.5)

    threading.Thread(target=watch, daemon=True).start()
    try:
        if not ready():
            return {"error": "엔진이 안 떴다(넘침 · 램 부족일 수 있음)"}
        loaded = vram_mib()
        para = ("The engine reads a long transcript of browser observations, tool results and notes about "
                "graphics cards, quantization levels, context lengths and offloading. ")
        text = para * max(1, int(tokens * 4 / len(para)))
        d = post("/v1/chat/completions", {"model": "x", "max_tokens": 300, "temperature": 0.7, "stream": False,
                                          "chat_template_kwargs": {"enable_thinking": False},
                                          "messages": [{"role": "user", "content": text + "\n\nSummarize the notes above."}]})
        t = d.get("timings") or {}
        time.sleep(1)
        return {"cpu_layers": profile.cpu_layers, "moe_cache": profile.moe_cache, "kv": profile.kv,
                "context": profile.context, "base_mib": base, "loaded_mib": loaded, "peak_mib": peak[0],
                "engine_peak_mib": peak[0] - base, "prompt_n": t.get("prompt_n"),
                "read_tps": round(t.get("prompt_per_second") or 0), "write_tps": round(t.get("predicted_per_second") or 0, 1)}
    finally:
        stop.set()
        proc.kill()
        proc.wait(timeout=30)
        time.sleep(3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", type=int, default=85000)
    ap.add_argument("--kv", default="q8_0,f16")
    args = ap.parse_args()
    for kv in args.kv.split(","):
        prof = replace(er.MEDIUM, kv=kv)
        print(json.dumps({"후보": "MEDIUM", **run(prof, args.tokens)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
