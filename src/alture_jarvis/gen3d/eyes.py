"""3D 영수증의 그림 확인 판정과 반환한 그림의 크기."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from typing import Any


def needs_eye(receipt: dict[str, Any] | None) -> dict[str, Any]:
    if not receipt:
        return {"needed": False, "why": ["영수증이 없어 확인할 그림이 없다."]}
    why = []
    printable = receipt.get("printable")
    print_ok = printable.get("ok") if isinstance(printable, dict) else None
    if print_ok is False:
        why.append("출력 검사를 통과하지 못했다.")
    elif print_ok is not True:
        why.append("출력 가능 여부를 아직 모른다.")
    if receipt.get("not_done"):
        why.append("영수증에 못 한 일이 남아 있다.")
    color = (receipt.get("measured") or {}).get("color") or {}
    if color.get("ok") is False:
        why.append("색 대조 검사를 통과하지 못했다.")
    if receipt.get("eye_request"):
        why.append("그림을 직접 확인해 달라는 요청이 있다.")
    return {"needed": bool(why), "why": why or ["검사를 모두 통과해 영수증만으로 확인할 수 있다."]}


def view_cost(paths: Iterable[str | Path]) -> dict[str, Any]:
    from PIL import Image

    images = px = tokens_est = 0
    for path in paths:
        try:
            with Image.open(path) as image:
                pixels = image.width * image.height
        except (OSError, Image.DecompressionBombError):
            continue
        images += 1
        px += pixels
        tokens_est += round(pixels / 750)
    return {"images": images, "px": px, "tokens_est": tokens_est,
            "basis": "그림마다 가로 × 세로 ÷ 750을 반올림해 더한 짐작값"}


def host_view_cost(data_dir: Path, job_id: str, add: dict[str, Any] | None = None) -> dict[str, int]:
    """판별 합계를 보존한다. 여러 호출이 같은 그림을 반환해도 각 호출의 비용을 더한다."""
    db_path = data_dir / "gen3d_view_cost.sqlite3"
    fields = ("images", "px", "tokens_est")
    if add is None and not db_path.exists():
        return dict.fromkeys(fields, 0)
    if add is not None:
        data_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS views "
                   "(job_id TEXT PRIMARY KEY, images INTEGER, px INTEGER, tokens_est INTEGER)")
        if add is not None:
            db.execute("INSERT INTO views VALUES (?, ?, ?, ?) ON CONFLICT(job_id) DO UPDATE SET "
                       "images = images + excluded.images, px = px + excluded.px, "
                       "tokens_est = tokens_est + excluded.tokens_est",
                       (job_id, add["images"], add["px"], add["tokens_est"]))
        row = db.execute("SELECT images, px, tokens_est FROM views WHERE job_id = ?", (job_id,)).fetchone()
    return dict(zip(fields, row or (0, 0, 0)))
