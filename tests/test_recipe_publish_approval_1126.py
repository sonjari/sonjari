"""레시피의 마지막 발행 단추는 사람이 완성 화면 사진을 보고 승인한 뒤에만 누른다 (2026-11-26 대표).

설계: docs/설계_레시피_발행승인_2026-11-26.ko.md. 양방향 — 막아야 할 것(누름 0)과 통과해야 할 것(누름 1 · 확인)을 둘 다 본다.
가짜 워커 + **진짜** 게이트웨이 · 승인 장부(JobStore)로 돈다 — 승인 · 재개 · 지문 비교는 운영과 같은 코드다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.events import EventBus
from alture_jarvis.jobs import JobStore
from alture_jarvis.permissions import ALWAYS_ASK, NEVER_BYPASS, WRITE_TOOL_NAMES
from alture_jarvis.site_recipes import PUBLISH_TOOL, RecipeError, SiteRecipe, SiteRecipeTools, read_only_reason
from alture_jarvis.tool_gateway import ToolGateway
from alture_jarvis.transcript_policy import _forced_publish_call

SHARE = 'role=button[name="공유하기"]'


class Worker:
    """화면 하나. `state` 를 바꾸면 화면이 바뀐 것이다. 누른 것은 `pressed` 에 남는다."""

    def __init__(self) -> None:
        self.state = {"url": "https://www.instagram.com/create/", "scope": "캡션: 손자리 새 기능", "name": "공유하기",
                      "disabled": False, "ref": "j901"}
        self.pressed: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.verified = True
        self.shots = 0

    # 레시피 걸음용
    def execute(self, action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        arguments = dict(arguments or {})
        self.calls.append((action, arguments))
        if action == "browser_find_selector":
            return {"ref": "j902", "selector": arguments["selectors"][0]}
        if action in {"browser_click", "browser_press"}:
            return {"verified": True, "verification": {"status": "verified", "evidence": "ok"}}
        if action == "browser_verify":
            return {"verification": {"status": "verified", "evidence": "ok"}}
        if action == "browser_open":
            return {"url": arguments.get("url", "")}
        if action == "browser_click_confirmed":
            self.pressed.append(arguments)
            return {"verified": self.verified,
                    "verification": {"status": "verified" if self.verified else "unknown",
                                     "evidence": "게시물이 공유되었습니다" if self.verified else ""}}
        return {}

    def execute_trusted(self, action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.execute(action, arguments)

    # site_publish 증거용
    def capture_publish_proof(self, selectors: list[str], *, screenshot: bool) -> dict[str, Any]:
        material = {"url": self.state["url"], "selector": selectors[0],
                    "target": {"name": self.state["name"], "disabled": self.state["disabled"]},
                    "scope_sha": self.state["scope"]}
        proof = {**material, "ref": self.state["ref"], "fingerprint": json.dumps(material, ensure_ascii=False, sort_keys=True)}
        if screenshot:
            self.shots += 1
            proof["screenshot"] = "C:/evidence/publish_before.png"
        return proof

    def capture_confirmed_click_after(self, arguments: dict[str, Any], result: Any) -> dict[str, Any]:
        return {"url": "https://www.instagram.com/p/ABC123/", "screenshot": "C:/evidence/l3_after.png"}


def _recipe(**overrides: Any) -> dict[str, Any]:
    action = {
        "risk": "L2",
        "steps": [
            {"do": "open", "url": "https://www.instagram.com/"},
            {"do": "fill", "target": "caption", "value": "{text}"},
            {"do": "publish", "target": "share", "expect": {"kind": "text_appears", "value": "게시물이 공유되었습니다"}},
        ],
    }
    action.update(overrides)
    return {
        "name": "instagram_post",
        "description": "인스타그램 새 게시물",
        "hosts": ["instagram.com", "www.instagram.com"],
        "targets": {"caption": ['div[aria-label="캡션 추가..."]'], "share": [SHARE]},
        "actions": {"run": action},
    }


def _tools(tmp_path: Path, data: dict[str, Any] | None = None, worker: Worker | None = None) -> tuple[SiteRecipeTools, Worker]:
    directory = tmp_path / "recipes"
    directory.mkdir(parents=True, exist_ok=True)
    data = data or _recipe()
    (directory / f"{data['name']}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                          site_recipe_dir=directory)
    worker = worker or Worker()
    return SiteRecipeTools(config, worker), worker


def _gateway(tmp_path: Path, tools: SiteRecipeTools, **gateway_options: Any) -> ToolGateway:
    gateway = ToolGateway(JobStore(tmp_path / "j.db"), EventBus(), **gateway_options)
    tools.register(gateway)
    gateway._tools[PUBLISH_TOOL].enabled = True  # 시험 환경은 브라우저 꺼짐 설정 — 문 검사만 보려고 켠다
    return gateway


ARGS = {"site": "instagram_post", "action": "run"}


# ── 레시피를 불러올 때 ─────────────────────────────────────────────────────────

def test_publish_must_be_the_last_step(tmp_path: Path) -> None:
    data = _recipe()
    steps = data["actions"]["run"]["steps"]
    steps.insert(2, steps.pop())  # publish 를 가운데로
    steps.append({"do": "verify", "expect": {"kind": "text_appears", "value": "x"}})
    with pytest.raises(RecipeError, match="마지막 걸음"):
        SiteRecipe(tmp_path / "x.json", data)


def test_publish_in_an_l1_procedure_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RecipeError, match="L2"):
        SiteRecipe(tmp_path / "x.json", _recipe(risk="L1"))


@pytest.mark.parametrize("drop", ["target", "expect"])
def test_publish_needs_a_target_and_evidence(tmp_path: Path, drop: str) -> None:
    data = _recipe()
    data["actions"]["run"]["steps"][-1].pop(drop)
    with pytest.raises(RecipeError):
        SiteRecipe(tmp_path / "x.json", data)


def test_a_last_publish_in_l2_loads_and_makes_promotion_need_a_person(tmp_path: Path) -> None:
    SiteRecipe(tmp_path / "x.json", _recipe())
    assert "publish" in read_only_reason(_recipe())


def test_publish_is_always_asked_even_when_permissions_are_bypassed() -> None:
    assert PUBLISH_TOOL in ALWAYS_ASK and PUBLISH_TOOL in NEVER_BYPASS and PUBLISH_TOOL in WRITE_TOOL_NAMES


# ── site_run 은 발행 앞에서 멈춘다 ─────────────────────────────────────────────

def test_site_run_stops_before_publish_and_presses_nothing(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    result = tools.run({**ARGS, "params": {"text": "안녕"}})
    assert result["status"] == "awaiting_publish"
    assert result["next_tool"] == PUBLISH_TOOL and result["next_arguments"] == ARGS
    assert worker.pressed == []
    assert not any(action in {"browser_click", "browser_click_confirmed"} for action, _ in worker.calls)


def test_the_step_runner_itself_cannot_press_publish(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    recipe = tools.recipes["instagram_post"]
    with pytest.raises(RecipeError, match="site_publish"):
        tools._run_step(recipe, recipe.actions["run"]["steps"][-1], {}, {})
    assert worker.pressed == []


def test_trying_a_recipe_before_saving_never_presses_publish(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    data = {**_recipe(), "_slots": {"text": "안녕"}}
    outcome = tools.replay_unsaved(data, "run")
    assert outcome["ok"] is True
    assert worker.pressed == []
    assert not any(action == "browser_click" for action, _ in worker.calls)


# ── site_publish 게이트 (막아야 할 것) ─────────────────────────────────────────

def test_no_approval_presses_nothing_and_shows_a_card_with_a_picture(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    gateway = _gateway(tmp_path, tools)
    first = gateway.execute(PUBLISH_TOOL, ARGS)
    assert first.status == "approval_required"
    approval = gateway.store.get_approval(first.approval_nonce)
    assert approval["proof"]["screenshot"].endswith(".png")
    assert approval["proof"]["button"] == "공유하기"
    assert gateway.describe_approval(approval)["target"]["site"] == "instagram_post"
    assert worker.pressed == []


def test_denied_presses_nothing(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    gateway = _gateway(tmp_path, tools)
    first = gateway.execute(PUBLISH_TOOL, ARGS)
    gateway.decide(first.approval_nonce, False)
    again = gateway.execute(PUBLISH_TOOL, ARGS)
    assert again.status == "approval_required", "거절은 승인이 아니다 — 다시 부르면 새 카드"
    assert worker.pressed == []


def test_screen_changed_after_approval_presses_nothing(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    gateway = _gateway(tmp_path, tools)
    first = gateway.execute(PUBLISH_TOOL, ARGS)
    gateway.decide(first.approval_nonce, True)
    worker.state["scope"] = "캡션: 누가 고친 다른 글"  # 승인 뒤 작성 창 글이 바뀌었다
    result = gateway.execute(PUBLISH_TOOL, ARGS)
    assert result.status == "proof_target_drifted"
    assert worker.pressed == []


def test_a_redrawn_button_with_a_new_ref_is_still_the_same_screen(tmp_path: Path) -> None:
    """지문에 ref 를 넣지 않는다 — 사이트가 단추를 다시 그려 번호만 바뀐 것은 같은 화면이다(설계 §8-①)."""
    tools, worker = _tools(tmp_path)
    gateway = _gateway(tmp_path, tools)
    first = gateway.execute(PUBLISH_TOOL, ARGS)
    gateway.decide(first.approval_nonce, True)
    worker.state["ref"] = "j955"
    result = gateway.execute(PUBLISH_TOOL, ARGS)
    assert result.ok and worker.pressed[0]["ref"] == "j955", "누르는 것은 방금 다시 확인한 단추다"


def test_a_recipe_that_writes_approved_true_still_asks(tmp_path: Path) -> None:
    data = _recipe()
    data["actions"]["run"]["approved"] = True
    data["actions"]["run"]["steps"][-1]["approved"] = True
    data["actions"]["run"]["steps"][-1]["confirmed"] = True
    tools, worker = _tools(tmp_path, data)
    gateway = _gateway(tmp_path, tools)
    assert gateway.execute(PUBLISH_TOOL, ARGS).status == "approval_required"
    assert worker.pressed == []


def test_an_approved_argument_from_the_model_still_asks(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    gateway = _gateway(tmp_path, tools)
    first = gateway.execute(PUBLISH_TOOL, ARGS)
    gateway.decide(first.approval_nonce, True)
    # 승인된 것과 인자가 다르다 — 승인을 물려받지 못하고 새 카드가 뜬다.
    sneaky = gateway.execute(PUBLISH_TOOL, {**ARGS, "_approved": True, "approved": True})
    assert sneaky.status == "approval_required"
    assert worker.pressed == []


def test_bypass_mode_and_auto_reversible_still_ask(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    gateway = _gateway(tmp_path, tools, auto_approve_all=True, auto_approve_reversible=True)
    assert gateway.execute(PUBLISH_TOOL, ARGS).status == "approval_required"
    assert worker.pressed == []


def test_calling_the_handler_without_the_gateway_presses_nothing(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    with pytest.raises(RecipeError, match="누르지 않는다"):
        tools.publish(ARGS)
    assert worker.pressed == []


def test_a_page_outside_the_recipe_hosts_gets_no_card(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    worker.state["url"] = "https://evil.example/create"
    gateway = _gateway(tmp_path, tools)
    result = gateway.execute(PUBLISH_TOOL, ARGS)
    assert result.status == "proof_capture_failed" and "hosts" in str(result.error)
    assert gateway.store.list_approvals(10, "pending") == []
    assert worker.pressed == []


def test_a_disabled_button_gets_no_card(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    worker.state["disabled"] = True
    gateway = _gateway(tmp_path, tools)
    assert gateway.execute(PUBLISH_TOOL, ARGS).status == "proof_capture_failed"
    assert worker.pressed == []


def test_a_procedure_without_publish_gets_no_card(tmp_path: Path) -> None:
    data = _recipe()
    data["actions"]["run"]["steps"][-1] = {"do": "verify", "expect": {"kind": "appears", "selector": SHARE}}
    tools, worker = _tools(tmp_path, data)
    gateway = _gateway(tmp_path, tools)
    result = gateway.execute(PUBLISH_TOOL, ARGS)
    assert result.status == "failed" and "publish" in str(result.error)
    assert gateway.store.list_approvals(10, "pending") == []


def _approve_and_press(gateway: ToolGateway) -> Any:
    first = gateway.execute(PUBLISH_TOOL, ARGS)
    gateway.decide(first.approval_nonce, True)
    return gateway.execute(PUBLISH_TOOL, ARGS)


def test_publishing_twice_within_thirty_minutes_is_refused_before_a_card(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    worker.verified = False
    gateway = _gateway(tmp_path, tools)
    _approve_and_press(gateway)
    again = gateway.execute(PUBLISH_TOOL, ARGS)
    assert again.status == "failed" and "다시 누르지 않는다" in str(again.error)
    assert len(worker.pressed) == 1


# ── 통과해야 할 것 ─────────────────────────────────────────────────────────────

def test_approved_presses_once_and_reports_the_post(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    gateway = _gateway(tmp_path, tools)
    result = _approve_and_press(gateway)
    assert result.ok
    assert len(worker.pressed) == 1
    assert worker.pressed[0]["expect"] == {"kind": "text_appears", "value": "게시물이 공유되었습니다"}
    body = result.result
    assert body["status"] == "published" and body["verified"] is True
    assert body["url"] == "https://www.instagram.com/p/ABC123/"
    assert body["irreversible"] is True and "되돌릴 수 없다" in body["instruction"]
    assert body["proof"]["approval"]["consumed"] is True


def test_pressed_but_unconfirmed_says_do_not_press_again(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)
    worker.verified = False
    gateway = _gateway(tmp_path, tools)
    result = _approve_and_press(gateway)
    assert result.result["status"] == "clicked_unverified"
    assert "다시 누르지 마라" in result.result["instruction"]
    assert len(worker.pressed) == 1


# ── 손자리가 발행을 안 부르고 답하려 할 때 ─────────────────────────────────────

def _run_step(status: str = "awaiting_publish") -> dict[str, Any]:
    return {"tool": "site_run", "arguments": dict(ARGS, params={"text": "x"}), "ok": True,
            "evidence": {"status": status, "site": "instagram_post", "action": "run"}}


def test_forced_publish_call_raises_the_card_after_awaiting_publish() -> None:
    assert _forced_publish_call("인스타 2번 올려", [_run_step()]) == (PUBLISH_TOOL, ARGS)


@pytest.mark.parametrize("prompt", ["인스타 공유하기 직전까지만 채워", "올리지 마 초안만", "draft only, don't post"])
def test_forced_publish_call_respects_hold_requests(prompt: str) -> None:
    assert _forced_publish_call(prompt, [_run_step()]) is None


def test_forced_publish_call_does_not_repeat_or_invent() -> None:
    tried = {"tool": PUBLISH_TOOL, "arguments": ARGS, "ok": False, "evidence": {}}
    assert _forced_publish_call("올려", [_run_step(), tried]) is None
    assert _forced_publish_call("올려", [_run_step("done")]) is None
    assert _forced_publish_call("올려", []) is None


# ── 승인 사진 문 (GET /v1/approvals/{nonce}/shot) ──────────────────────────────

def _app(tmp_path: Path):
    from alture_jarvis.api import create_app

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="test-token", camera_enabled=False, vision_enabled=False,
                          voice_enabled=False, tts_enabled=False)
    return create_app(config, start_services=False)


def _approval_with_shot(runtime, path: Path) -> str:
    nonce = "nonce-shot-1"
    runtime.store.create_approval(nonce=nonce, job_id="", tool_name=PUBLISH_TOOL, arguments=ARGS,
                                  proof={"screenshot": str(path), "fingerprint": "f"}, expires_at=9e9)
    return nonce


def test_the_approval_picture_comes_only_from_the_evidence_folder(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    app = _app(tmp_path)
    runtime = app.state.jarvis
    inside = Path(runtime.config.browser_evidence_dir) / "20261126_publish_before.png"
    inside.parent.mkdir(parents=True, exist_ok=True)
    inside.write_bytes(b"\x89PNG-fake")
    nonce = _approval_with_shot(runtime, inside)
    with TestClient(app) as client:
        got = client.get(f"/v1/approvals/{nonce}/shot", headers={"X-JARVIS-TOKEN": "test-token"})
        no_token = client.get(f"/v1/approvals/{nonce}/shot")
        unknown = client.get("/v1/approvals/nope/shot", headers={"X-JARVIS-TOKEN": "test-token"})
    assert got.status_code == 200 and got.content == b"\x89PNG-fake" and got.headers["content-type"] == "image/png"
    assert no_token.status_code == 401
    assert unknown.status_code == 404


def test_a_picture_path_outside_the_evidence_folder_never_leaves(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    app = _app(tmp_path)
    runtime = app.state.jarvis
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"\x89PNG-secret")
    not_png = Path(runtime.config.browser_evidence_dir) / "notes.txt"
    not_png.parent.mkdir(parents=True, exist_ok=True)
    not_png.write_text("x", encoding="utf-8")
    runtime.store.create_approval(nonce="n-out", job_id="", tool_name=PUBLISH_TOOL, arguments=ARGS,
                                  proof={"screenshot": str(outside)}, expires_at=9e9)
    runtime.store.create_approval(nonce="n-txt", job_id="", tool_name=PUBLISH_TOOL, arguments=ARGS,
                                  proof={"screenshot": str(not_png)}, expires_at=9e9)
    with TestClient(app) as client:
        for nonce in ("n-out", "n-txt"):
            got = client.get(f"/v1/approvals/{nonce}/shot", headers={"X-JARVIS-TOKEN": "test-token"})
            assert got.status_code == 404 and b"secret" not in got.content


def test_a_click_that_blows_up_says_it_may_have_been_pressed(tmp_path: Path) -> None:
    tools, worker = _tools(tmp_path)

    def boom(action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        if action == "browser_click_confirmed":
            raise RuntimeError("target closed")
        return Worker.execute(worker, action, arguments)

    worker.execute_trusted = boom  # type: ignore[method-assign]
    gateway = _gateway(tmp_path, tools)
    result = _approve_and_press(gateway)
    assert result.result["status"] == "click_error"
    assert "다시 누르지 마라" in result.result["instruction"]
    again = gateway.execute(PUBLISH_TOOL, ARGS)
    assert again.status == "failed", "눌렸을 수 있으니 30분 동안은 카드도 안 띄운다"
