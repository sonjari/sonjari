"""개발 PC 실기용. 실행 예: python scripts/smoke_llama_engine.py --data D:/models/qwen4/engine-smoke
앱과 Strata가 GPU를 사용하지 않을 때 실행한다. 지정 폴더에 전용 슬롯·영수증을 남긴다.
"""

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from alture_jarvis.engine_runtime import BRIDGE_URL, EngineService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    data = parser.parse_args().data.resolve()
    data.mkdir(parents=True, exist_ok=True)
    service = EngineService(SimpleNamespace(data_dir=data, ollama_num_ctx=131072, model_num_ctx={}))
    receipt = data / "engine_calls.jsonl"
    offset = receipt.stat().st_size if receipt.exists() else 0
    service.start()
    try:
        deadline = time.monotonic() + 600
        while not service.ready.wait(0.5):
            if service.error or time.monotonic() >= deadline:
                raise RuntimeError(service.error or "engine readiness timeout")
        for turn in range(3):
            for key in ("A", "B"):
                body = {
                    "messages": [
                        {"role": "system", "content": key + " 다음 자료를 읽어라. " * 700},
                        {"role": "user", "content": f"{turn + 1}을 그대로 답해."},
                    ],
                    "stream": True,
                    "think": False,
                    "options": {"num_predict": 16},
                }
                req = urllib.request.Request(
                    BRIDGE_URL + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}
                )
                with urllib.request.urlopen(req, timeout=180) as res:
                    chunks = [json.loads(line) for line in res if line.strip()]
                if not chunks or not chunks[-1].get("done"):
                    raise RuntimeError("incomplete Ollama stream")
                deadline = time.monotonic() + 3
                while not receipt.exists() or receipt.stat().st_size <= offset:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("missing engine receipt")
                    time.sleep(0.05)
                with receipt.open("rb") as rows:
                    rows.seek(offset)
                    row = json.loads(rows.readline())
                    offset = rows.tell()
                print(
                    f"{key} {turn + 1}/3  slot={row['slot']}  cache_n={row['cache_n']}  "
                    f"first_chunk_s={row['first_chunk_s']}  restored={row['restored']}",
                    flush=True,
                )
                if row["status"] != "ok":
                    raise RuntimeError("unsuccessful engine call")
    finally:
        service.stop()


if __name__ == "__main__":
    main()
