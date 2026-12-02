"""레시피 파일 올리기 걸음 · 사이트가 바뀌었을 때 이름으로 다시 찾기 · 그래도 없으면 그 자리부터 손으로 (2026-11-26 대표).

대표: 「그림까지 지금 다 해 보고 · 웹사이트가 바뀔 수 있으니 동적으로도 손자리가 할 수 있게」.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.site_recipes import RecipeError, SiteRecipe, SiteRecipeTools, loose_selectors


class Worker:
    """`live` 에 든 셀렉터만 화면에 있다고 친다."""

    def __init__(self, live: set[str]) -> None:
        self.live = live
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        arguments = dict(arguments or {})
        self.calls.append((action, arguments))
        if action == "browser_find_selector":
            for selector in arguments["selectors"]:
                if selector in self.live:
                    return {"ref": "j901", "selector": selector}
            raise RuntimeError("selector_not_found:" + " | ".join(f"main:{s}=0" for s in arguments["selectors"]))
        if action in {"browser_click", "browser_press"}:
            return {"verified": True, "verification": {"status": "verified", "evidence": "ok"}}
        if action == "browser_verify":
            return {"verification": {"status": "verified", "evidence": "ok"}}
        if action == "browser_file_upload":
            return {"files": [Path(p).name for p in arguments["paths"]]}
        if action == "browser_open":
            return {"url": arguments.get("url", "")}
        return {}

    execute_trusted = execute


def _post_recipe(**action_overrides: Any) -> dict[str, Any]:
    action = {
        "risk": "L2",
        "steps": [
            {"do": "open", "url": "https://example.test/"},
            {"do": "click", "target": "new", "expect": {"kind": "text_appears", "value": "새 게시물"}},
            {"do": "upload", "target": "file", "files": "{image}"},
            {"do": "fill", "target": "caption", "value": "{text}"},
            {"do": "verify", "expect": {"kind": "appears", "selector": "role=button[name=\"공유하기\"]"}},
        ],
    }
    action.update(action_overrides)
    return {
        "name": "demo_post",
        "hosts": ["example.test"],
        "targets": {
            "new": ["#ember16", "role=link[name=\"새로운 게시물\"]"],
            "file": ["input[type=file][accept=\"image/png\"]"],
            "caption": ["div[aria-label=\"캡션 추가...\"]"],
        },
        "actions": {"run": action},
    }


def _tools(tmp_path: Path, worker: Worker, data: dict[str, Any]) -> SiteRecipeTools:
    directory = tmp_path / "recipes"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{data['name']}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out", site_recipe_dir=directory)
    return SiteRecipeTools(config, worker)


LIVE = {"#ember16", "input[type=file][accept=\"image/png\"]", "div[aria-label=\"캡션 추가...\"]"}


# ── 파일 올리기 걸음 ─────────────────────────────────────────────────────────
def test_upload_step_runs_through_the_browser_upload_door_with_a_hidden_input(tmp_path: Path) -> None:
    worker = Worker(set(LIVE))
    result = _tools(tmp_path, worker, _post_recipe()).run(
        {"site": "demo_post", "action": "run", "params": {"image": "C:/Users/x/Documents/a.png", "text": "안녕"}})
    assert result["status"] == "done"
    finds = [args for name, args in worker.calls if name == "browser_find_selector"]
    assert finds[1]["visible"] is False, "숨은 파일 칸은 안 보여도 찾아야 한다"
    assert finds[0]["visible"] is True and finds[2]["visible"] is True, "누르기 · 채우기는 보이는 것만"
    uploads = [args for name, args in worker.calls if name == "browser_file_upload"]
    assert uploads == [{"ref": "j901", "paths": ["C:/Users/x/Documents/a.png"]}]
    assert result["steps"][2]["files"] == ["a.png"]


def test_several_files_are_split_on_the_bar(tmp_path: Path) -> None:
    worker = Worker(set(LIVE))
    _tools(tmp_path, worker, _post_recipe()).run(
        {"site": "demo_post", "action": "run", "params": {"image": "a.png | b.png", "text": "x"}})
    assert [a for n, a in worker.calls if n == "browser_file_upload"][0]["paths"] == ["a.png", "b.png"]


@pytest.mark.parametrize("image", [None, "", "cover.png"])
def test_threads_draft_optional_image(tmp_path: Path, image) -> None:
    data = _post_recipe()
    data["name"] = "threads_draft"
    data["hosts"] = ["threads.com"]
    steps = data["actions"]["run"]["steps"]
    steps[0]["url"] = "https://www.threads.com/"
    steps.append({"do": "click", "target": "save", "expect": {"kind": "text_disappears", "value": "Save draft?"}})
    data["targets"]["save"] = ["#save"]
    worker = Worker({*LIVE, "#save"})
    params = {"text": "draft"}
    if image is not None:
        params["image"] = image
    result = _tools(tmp_path, worker, data).run({"site": "threads_draft", "action": "run", "params": params})
    assert result["status"] == "done" and result["steps"][-1]["verified"]
    assert [a["paths"] for n, a in worker.calls if n == "browser_file_upload"] == ([["cover.png"]] if image else [])
    if not image:
        assert result["steps"][2]["skipped"] == "no_image"
        assert not any(a.get("visible") is False for n, a in worker.calls if n == "browser_find_selector")


def test_upload_without_the_file_value_does_not_run(tmp_path: Path) -> None:
    worker = Worker(set(LIVE))
    with pytest.raises(RecipeError, match="값이 없다"):
        _tools(tmp_path, worker, _post_recipe()).run({"site": "demo_post", "action": "run", "params": {"text": "x"}})
    assert not any(n == "browser_file_upload" for n, _ in worker.calls)


def test_threads_draft_uses_supplied_body_without_guessing_text(tmp_path: Path) -> None:
    data = _post_recipe()
    data.update(name="threads_draft", hosts=["threads.com"])
    data["actions"]["run"]["steps"][0]["url"] = "https://www.threads.com/"
    worker = Worker(set(LIVE))
    tools = _tools(tmp_path, worker, data)
    def run(params):
        return tools.run({"site": "threads_draft", "action": "run", "params": params})

    for params, expected in (({"body": "draft body"}, "draft body"),
                             ({"body": "second", "text": "first"}, "first")):
        worker.calls.clear()
        run(params)
        assert [a["value"] for n, a in worker.calls if n == "browser_fill"] == [expected]
    for params in ({}, {"body": " "}, {"body": ["unexpected"]}):
        worker.calls.clear()
        with pytest.raises(RecipeError, match="text"):
            run(params)
        assert not worker.calls


def test_upload_in_a_procedure_that_is_not_l2_is_refused_at_load(tmp_path: Path) -> None:
    with pytest.raises(RecipeError, match="L2"):
        SiteRecipe(tmp_path / "x.json", _post_recipe(risk="L1"))


def test_upload_needs_files_and_target(tmp_path: Path) -> None:
    data = _post_recipe()
    data["actions"]["run"]["steps"][2].pop("files")
    with pytest.raises(RecipeError, match="files"):
        SiteRecipe(tmp_path / "x.json", data)


def test_an_upload_recipe_is_never_auto_promoted_as_read_only() -> None:
    from alture_jarvis.site_recipes import read_only_reason
    data = _post_recipe()
    data["actions"]["run"]["steps"] = [s for s in data["actions"]["run"]["steps"] if s["do"] in {"open", "upload", "verify"}]
    assert "upload" in read_only_reason(data)


# ── 사이트가 바뀌었을 때 ─────────────────────────────────────────────────────
def test_a_changed_id_is_found_again_by_the_name_already_in_the_recipe(tmp_path: Path) -> None:
    live = set(LIVE) - {"#ember16"} | {"role=button[name=\"새로운 게시물\"]"}  # 링크가 단추로 바뀌고 번호도 바뀜
    worker = Worker(live)
    result = _tools(tmp_path, worker, _post_recipe()).run(
        {"site": "demo_post", "action": "run", "params": {"image": "a.png", "text": "x"}})
    assert result["status"] == "done"
    assert result["healed"] == [{"target": "new", "selector": "role=button[name=\"새로운 게시물\"]",
                                 "was": ["#ember16", "role=link[name=\"새로운 게시물\"]"]}]
    assert result["steps"][1]["healed"]["target"] == "new"


def test_wider_selectors_come_only_from_names_written_in_the_recipe() -> None:
    assert loose_selectors(["#ember16"]) == [], "이름이 없으면 지어내지 않는다"
    wider = loose_selectors(["role=link[name=\"다음\"]", "text=\"다음\""])
    assert "role=button[name=\"다음\"]" in wider and "role=link[name=\"다음\"]" not in wider, "원래 것은 빼고"
    assert all("다음" in s for s in wider)
    assert loose_selectors(["input[type=file][accept=\"image/png\"]"], "upload") == ["input[type=file]"]
    assert loose_selectors(["div.x"], "upload") == []
    fill = loose_selectors(["div[aria-label=\"캡션 추가...\"]"], "fill")
    assert "role=textbox[name=\"캡션 추가...\"]" in fill and not any(s.startswith("text=") for s in fill), "채우기는 글자만 맞는 아무 요소에 넣지 않는다"


def test_when_even_the_name_is_gone_it_hands_over_from_that_step_not_from_the_start(tmp_path: Path) -> None:
    live = set(LIVE) - {"div[aria-label=\"캡션 추가...\"]"}
    worker = Worker(live)
    result = _tools(tmp_path, worker, _post_recipe()).run(
        {"site": "demo_post", "action": "run", "params": {"image": "a.png", "text": "안녕"}})
    assert result["status"] == "drift"
    assert result["stuck_at"] == 3 and result["stuck_target"] == "caption"
    assert [s["step"] for s in result["steps"]] == [0, 1, 2], "앞 걸음은 했다"
    assert result["steps_left"][0] == {"step": 3, "do": "fill", "target": "caption", "value": "안녕"}
    assert result["steps_left"][-1]["do"] == "verify"
    assert "처음부터 다시 돌리지 마라" in result["instruction"] and "site_draft_recipe" in result["instruction"]
    assert "role=textbox[name=\"캡션 추가...\"]" in result["tried"]


def test_a_drift_leaves_no_undo_handle(tmp_path: Path) -> None:
    live = set(LIVE) - {"div[aria-label=\"캡션 추가...\"]"}
    tools = _tools(tmp_path, Worker(live), _post_recipe())
    result = tools.run({"site": "demo_post", "action": "run", "params": {"image": "a.png", "text": "x"}})
    assert SiteRecipeTools._run_handle(result) is None, "어디까지 갔는지 모르는 판은 되돌리겠다고 나서지 않는다"


def test_the_replay_before_saving_does_not_heal(tmp_path: Path) -> None:
    """저장 전 「한 번 해 보기」는 적힌 그대로 맞는지 보는 자리다 — 넓혀 찾아 「맞았다」고 하면 틀린 레시피가 저장된다."""
    live = set(LIVE) - {"#ember16"} | {"role=button[name=\"새로운 게시물\"]"}
    tools = _tools(tmp_path, Worker(live), _post_recipe())
    data = _post_recipe()
    data["_slots"] = {"image": "a.png", "text": "x"}
    result = tools.replay_unsaved(data, "run")
    assert not result["ok"] and result["failed_at"] == 2
    # 해 보기가 끝나면 다시 켜진다
    again = tools.run({"site": "demo_post", "action": "run", "params": {"image": "a.png", "text": "x"}})
    assert again["status"] == "done" and again.get("healed")


def test_a_page_still_drawing_is_waited_for_before_calling_it_missing(tmp_path: Path) -> None:
    """정부24 실측: 연 지 3.2초에 링크가 없었고 4초 뒤에는 있었다 — 한 번 찾고 포기하면 멀쩡한 레시피가 틀린 것으로 남는다."""
    class Late(Worker):
        def __init__(self) -> None:
            super().__init__(set(LIVE))
            self.misses = 2

        def execute(self, action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
            if action == "browser_find_selector" and self.misses:
                self.misses -= 1
                self.calls.append((action, dict(arguments or {})))
                raise RuntimeError("selector_not_found:아직 안 그려짐")
            return super().execute(action, arguments)

        execute_trusted = execute

    worker = Late()
    result = _tools(tmp_path, worker, _post_recipe()).run(
        {"site": "demo_post", "action": "run", "params": {"image": "a.png", "text": "x"}})
    assert result["status"] == "done" and not result.get("healed"), "기다려서 찾은 것은 넓혀 찾기가 아니다"
    assert sum(1 for n, _ in worker.calls if n == "browser_wait") == 2
