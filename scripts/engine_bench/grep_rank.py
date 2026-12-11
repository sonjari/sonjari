"""과제 글의 낱말로 코드 파일 후보를 줄 세운다 — 「서로 다른 낱말이 몇 종류 걸렸나」 → 같으면 최근 커밋 순.

쓰는 법:
    python scripts/engine_bench/grep_rank.py "llama-server" "ollama" "gguf" "n-cpu-moe" "vram" [--top 8] [--root src]

12-08 실측(대표 「grep 으로 바로 찾을 수 있지 않나」): 걸린 **횟수** 순이면 지금 엔진 engine_runtime.py 가 8위 밖
(옛 Ollama 파일이 길어서 유리) · 걸린 **낱말 종류 수** 순이면 2위. 색인(local_index_codebase)은 16.1초 · 2,231개에서 멈춤, 이것은 1.1초.
"""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path


def last_commit(path: Path, cwd: Path) -> str:
    try:
        return subprocess.run(["git", "log", "-1", "--format=%cs", "--", str(path)], cwd=cwd, capture_output=True,
                              text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("terms", nargs="+")
    ap.add_argument("--root", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--min-kinds", type=int, default=2)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    terms = [t.lower() for t in args.terms]
    rows = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        kinds = sum(1 for t in terms if t in text)
        if kinds >= args.min_kinds:
            rows.append((kinds, sum(text.count(t) for t in terms), path))
    rows.sort(key=lambda r: (r[0], last_commit(r[2], root)), reverse=True)
    for kinds, count, path in rows[: args.top]:
        print(f"{kinds:2}종 · {count:4}번 · 마지막 커밋 {last_commit(path, root) or '?'} · {path.relative_to(root)}")


if __name__ == "__main__":
    main()
