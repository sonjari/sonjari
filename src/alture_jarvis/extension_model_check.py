"""그 PC 모델로 N번 — 허용된 확장을 손자리 모델이 실제로 써서 맞는 답을 내는지 센다 (ADR-SDK-1 · 12-03).

보증이 아니라 「이 PC · 이 모델에서 5번 중 몇 번」이다. 한 판의 성공 = ① 그 일에서 본체 도구 `extension_call` 이 실제로
실행됐고(감사 기록 `tool_executed`) ② 답에 견본 검사의 기대 글자가 들어 있음. 모델 이름 · 판을 같이 적는다.
판마다 손자리 일(job)로 넣어 기다린다 — 오래 걸리므로 API 는 뒤에서 돌리고 결과 파일을 남긴다.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .models import RiskLevel

_DONE = {"completed", "failed", "cancelled"}


def result_path(data_dir: Path, extension_id: str, version: str) -> Path:
    return Path(data_dir) / "ext_model_checks" / f"{extension_id}@{version}.json"


def last_result(data_dir: Path, extension_id: str, version: str) -> dict[str, Any] | None:
    try:
        return json.loads(result_path(data_dir, extension_id, version).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _extension_called(db: Path, job_id: str) -> bool:
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT payload_json FROM audit_log WHERE event = 'tool_executed' AND subject_id = ?",
                            (job_id,)).fetchall()
    for (raw,) in rows:
        try:
            payload = json.loads(raw or "{}")
        except ValueError:
            continue
        if isinstance(payload, dict) and (payload.get("tool") or payload.get("name")) == "extension_call":
            return True
    return False


def prompt_for(extension_id: str, version: str, tool: str, arguments: dict[str, Any]) -> str:
    return (f"손자리 확장 {extension_id} {version} 의 {tool} 도구를 extension_call 로 불러서, "
            f"arguments {json.dumps(arguments, ensure_ascii=False)} 로 나온 결과를 그대로 알려 줘.")


def run(runtime: Any, *, extension_id: str, version: str, digest: str, tool: str, arguments: dict[str, Any],
        expected: str, n: int = 5, per_job_seconds: float = 420.0) -> dict[str, Any]:
    started = time.time()
    runs: list[dict[str, Any]] = []
    prompt = prompt_for(extension_id, version, tool, arguments)
    for i in range(n):
        job = runtime.enqueue("chat", f"확장 모델 확인 {extension_id} {i + 1}/{n}", {"prompt": prompt}, RiskLevel.L1)
        job_id = str(job.get("id") or job.get("job_id") or "")
        deadline = time.time() + per_job_seconds
        found: dict[str, Any] | None = None
        while time.time() < deadline:
            found = runtime.store.get_job(job_id)
            if found and found.get("status") in _DONE:
                break
            time.sleep(2)
        status = (found or {}).get("status", "timeout")
        if status not in _DONE:
            try:
                runtime.store.cancel(job_id)
            except Exception:  # noqa: BLE001 — 취소 실패는 기록만
                pass
            status = "timeout"
        answer = str(((found or {}).get("result") or {}).get("answer") or "")
        called = bool(job_id) and _extension_called(runtime.store.path, job_id)
        runs.append({"job_id": job_id, "status": status, "called_extension": called,
                     "answer_has_expected": expected in answer, "success": called and expected in answer})
    model = str(getattr(runtime.config, "ollama_model", "") or getattr(runtime.config, "model", "") or "")
    return {"extension": f"{extension_id}@{version}", "digest": digest, "n": n,
            "successes": sum(1 for r in runs if r["success"]), "runs": runs, "model": model,
            "seconds": round(time.time() - started, 1), "at": time.time()}
