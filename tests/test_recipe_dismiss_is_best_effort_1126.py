"""레시피의 「창 닫기(dismiss)」는 보조 걸음 — 못 닫는 창이 있어도 판을 멈추지 않는다 (2026-11-26 저녁).

인스타 레시피가 두 번 연속 `browser_popup_blocking:(문구 없음)` 로 둘째 걸음에서 멈췄다.
같은 화면에서 레시피 없이 맡기니 손자리가 「공유하기」 앞까지 갔다 — 막힌 건 화면이 아니라 이 걸음이었다.
정말 가려져 있으면 다음 걸음(누르기 · 채우기)이 제 확인에서 걸리므로, 닫기 걸음이 판을 끝낼 까닭이 없다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.site_recipes import SiteRecipeTools

BLOCK = "browser_popup_blocking:(문구 없음) — 닫기 버튼도 Esc 도 안 먹는 창이다."


class Worker:
    def __init__(self, dismiss_error: Exception | None) -> None:
        self.dismiss_error = dismiss_error
        self.calls: list[str] = []

    def execute(self, action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append(action)
        if action == "browser_dismiss_dialog":
            if self.dismiss_error is not None:
                raise self.dismiss_error
            return {"dialog_count": 0}
        if action == "browser_find_selector":
            return {"ref": "j1", "selector": arguments["selectors"][0]}
        if action in {"browser_click", "browser_press"}:
            return {"verified": True, "verification": {"status": "verified", "evidence": "ok"}}
        if action == "browser_verify":
            return {"verification": {"status": "verified", "evidence": "ok"}}
        return {}

    execute_trusted = execute


def _run(tmp_path: Path, worker: Worker) -> dict[str, Any]:
    data = {
        "name": "demo_dismiss",
        "hosts": ["example.test"],
        "targets": {"new": ["role=button[name=\"새 게시물\"]"]},
        "actions": {"run": {"risk": "L2", "steps": [
            {"do": "open", "url": "https://example.test/"},
            {"do": "dismiss"},
            {"do": "click", "target": "new", "expect": {"kind": "appears", "selector": "div[role=dialog]"}},
        ]}},
    }
    directory = tmp_path / "recipes"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "demo_dismiss.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out", site_recipe_dir=directory)
    return SiteRecipeTools(config, worker).run({"site": "demo_dismiss", "action": "run", "params": {}})


def test_an_undismissable_popup_does_not_end_the_run(tmp_path: Path) -> None:
    worker = Worker(RuntimeError(BLOCK))
    result = _run(tmp_path, worker)
    assert result["status"] == "done", result
    assert "browser_click" in worker.calls, "닫기 걸음 다음 걸음까지 가야 한다"
    assert result["steps"][1].get("left_popup"), "못 닫은 창은 기록에 남긴다"


def test_other_errors_from_dismiss_still_stop(tmp_path: Path) -> None:
    """팝업 막힘만 넘긴다 — 브라우저가 죽은 것 같은 다른 고장은 그대로 멈춘다."""
    worker = Worker(RuntimeError("browser_not_connected"))
    with pytest.raises(RuntimeError, match="browser_not_connected"):
        _run(tmp_path, worker)
    assert "browser_click" not in worker.calls


def test_a_clean_dismiss_is_unchanged(tmp_path: Path) -> None:
    worker = Worker(None)
    result = _run(tmp_path, worker)
    assert result["status"] == "done"
    assert not result["steps"][1].get("left_popup")
