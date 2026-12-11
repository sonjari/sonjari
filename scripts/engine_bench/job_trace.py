"""손자리 판 하나를 걸음별로 펼친다 — 도구 결과 크기 · 엔진 호출(새로 읽은 토큰 · 재사용 · 첫 글자 · 쓰기 속도) · 생각 한도 걸림.

쓰는 법:
    python scripts/engine_bench/job_trace.py <job_id 앞 8자 이상> [--data C:/RoboMetaFit/tools/alture-jarvis/data]

12-08 실측: 레딧 조사 판(dad1165c)이 32걸음 동안 문맥 2만 → 10만 5천 토큰, 마지막 답에서 생각 8,000자 한도에 88초 버림 +
「생각 끄고 다시」가 앞부분을 바꿔 10만 5천 토큰을 다른 칸에서 처음부터 읽음(39초). 이 판을 재현 · 전후 비교할 때 쓴다.
읽기만 한다(DB 는 읽기 전용으로 연다).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def load_job(data: Path, prefix: str) -> tuple[str, str, dict]:
    con = sqlite3.connect(f"file:{(data / 'jarvis.db').as_posix()}?mode=ro", uri=True)
    row = con.execute("select id, status, result_json from jobs where id like ? order by created_at desc limit 1",
                      (prefix + "%",)).fetchone()
    if not row:
        raise SystemExit(f"판을 못 찾음: {prefix}")
    return row[0], row[1], json.loads(row[2] or "{}")


def engine_calls(data: Path, job_id: str) -> list[dict]:
    rows = []
    path = data / "engine_calls.jsonl"
    if path.is_file():
        for line in path.open(encoding="utf-8"):
            if job_id in line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("job")
    ap.add_argument("--data", default="C:/RoboMetaFit/tools/alture-jarvis/data")
    ap.add_argument("--json", action="store_true", help="사람용 표 대신 JSON 한 덩어리")
    args = ap.parse_args()
    data = Path(args.data)
    job_id, status, result = load_job(data, args.job)
    trace = result.get("agent_trace") or {}
    steps = trace.get("steps") or []
    calls = engine_calls(data, job_id)
    hits = (trace.get("verification") or {}).get("thinking_budget_hits") or []
    if args.json:
        print(json.dumps({"job": job_id, "status": status,
                          "steps": [{"tool": s.get("tool"), "result_chars": len(json.dumps(s.get("evidence") or {}, ensure_ascii=False)),
                                     "error": str(s.get("error") or "")[:120]} for s in steps],
                          "engine_calls": [{k: c.get(k) for k in ("at", "slot", "prompt_n", "cache_n", "first_chunk_s", "total_s",
                                                                  "gen_tps", "thinking_enabled", "front_key", "status")} for c in calls],
                          "thinking_budget_hits": hits,
                          "max_prompt_tokens": max(((c.get("prompt_n") or 0) + (c.get("cache_n") or 0)) for c in calls) if calls else 0},
                         ensure_ascii=False, indent=1))
        return
    print(f"판 {job_id} · 상태 {status} · 걸음 {len(steps)} · 엔진 호출 {len(calls)}")
    total = 0
    for i, s in enumerate(steps):
        size = len(json.dumps(s.get("evidence") or {}, ensure_ascii=False))
        total += size
        err = str(s.get("error") or "")
        print(f"{i:3} {str(s.get('tool')):<24} 결과 {size:>6}자 (누적 {total:>7}) {('오류 ' + err[:60]) if err else ''}")
    print("--- 엔진 호출 ---")
    for c in calls:
        whole = (c.get("prompt_n") or 0) + (c.get("cache_n") or 0)
        print(f"{str(c.get('at'))[11:19]} 칸{c.get('slot')} 문맥 {whole:>7} (새로 {c.get('prompt_n')} · 재사용 {c.get('cache_n')}) "
              f"첫 글자 {c.get('first_chunk_s') or 0:5.1f}초 · 전체 {c.get('total_s') or 0:6.1f}초 · 쓰기 {c.get('gen_tps') or 0:4.0f}/s "
              f"· 생각 {c.get('thinking_enabled')} · {c.get('status')} · 앞부분 {str(c.get('front_key'))[:8]}")
    for h in hits:
        print("생각 한도 걸림:", json.dumps(h, ensure_ascii=False))


if __name__ == "__main__":
    main()
