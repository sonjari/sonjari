"""본문 접기 켬/끔 맞대기(12-08) 채점 — 판 하나를 같은 잣대로 센다.

쓰기:  python scripts/engine_bench/fold_ab_score.py <job_id 앞부분> [...]  [--arm on|off]

세는 것(전부 기록에서 · 모델에게 묻지 않는다):
  - 걸린 초(started→finished) · 걸음 수 · 엔진 호출 수 · 문맥 최대(토큰) · 생각 한도 걸림
  - 접기 횟수(audit `agent_transcript_append_folded`)
  - 만든 문서가 있나 · 문서의 표 줄 수 · 문서에 붙은 원문 주소 수(reddit 댓글 · github)
  - 답이 「진행할까요?」류 되묻기로 끝났나
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

DB = Path(r"C:\RoboMetaFit\tools\alture-jarvis\data\jarvis.db")
HERE = Path(__file__).resolve().parent
ASK_BACK = re.compile(r"(진행할까요|시도할까요|할까요\?|하시겠습니까)")
DOC = re.compile(r"[A-Za-z]:\\[^\s`'\"<>|]+?\.(?:md|docx|xlsx|hwpx)")
URL = re.compile(r"https?://(?:www\.|old\.)?(?:reddit\.com|github\.com)/[^\s)\]|>`]+")


def trace(job: str) -> dict:
    out = subprocess.run([sys.executable, str(HERE / "job_trace.py"), job, "--json"],
                         capture_output=True, text=True, encoding="utf-8")
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return {}


def score(job: str) -> dict:
    db = sqlite3.connect(DB)
    row = db.execute("select id, status, result_json, started_at, finished_at from jobs where id like ?",
                     (job + "%",)).fetchone()
    if not row:
        return {"job": job, "error": "없음"}
    full, status, raw, started, finished = row
    res = json.loads(raw or "{}")
    answer = str(res.get("answer") or "")
    folds = db.execute("select count(*) from audit_log where subject_id = ? and event = 'agent_transcript_append_folded'",
                       (full,)).fetchone()[0]
    docs = [Path(p) for p in dict.fromkeys(DOC.findall(answer))]
    doc = next((p for p in docs if p.exists()), None)
    rows = urls = 0
    if doc and doc.suffix == ".md":
        text = doc.read_text(encoding="utf-8", errors="replace")
        rows = sum(1 for line in text.splitlines()
                   if line.startswith("|") and not re.match(r"^\|[\s:|-]+\|?$", line) and URL.search(line))
        urls = len(set(URL.findall(text)))
    t = trace(full[:8])
    tail = answer.strip()[-200:]
    raw_steps = ((res.get("agent_trace") or {}).get("steps") or []) if isinstance(res.get("agent_trace"), dict) else []
    opened = [str((s.get("arguments") or {}).get("url") or "").rstrip("/") for s in raw_steps if s.get("tool") == "browser_open"]
    archive_reads = [s for s in raw_steps if s.get("tool") == "local_read_text_file"
                     and "result://" in json.dumps(s.get("arguments") or {}, ensure_ascii=False)]
    return {
        "job": full[:8], "status": status,
        "sec": round(float(finished) - float(started)) if started and finished else None,
        "steps": len(t.get("steps") or []), "engine_calls": len(t.get("engine_calls") or []),
        "cold_rereads": [c.get("prompt_n") for c in t.get("engine_calls") or []
                         if c.get("cache_n") == 0 and (c.get("prompt_n") or 0) > 25000],
        "max_prompt_tokens": t.get("max_prompt_tokens"), "thinking_hits": len(t.get("thinking_budget_hits") or []),
        "folds": folds, "reopened": len(opened) - len(set(opened)), "archive_reads": len(archive_reads), "doc": str(doc) if doc else None, "rows_with_url": rows, "distinct_urls": urls,
        "asked_back": bool(ASK_BACK.search(tail)),
        "completion": (res.get("completion_state") or {}).get("state") if isinstance(res.get("completion_state"), dict)
        else res.get("completion_state"),
    }


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    arm = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--arm=")), "")
    for job in args:
        print(json.dumps({"arm": arm, **score(job)}, ensure_ascii=False))
