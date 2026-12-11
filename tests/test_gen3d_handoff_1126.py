"""3D 를 맡긴 판은 기다리지 않고 접고, 결과는 끝나면 그 대화에 코드가 붙인다 (2026-11-26 대표 결정 (가)).

실물(맥 0.4.57 · 판 c2811fcf · 3D g3_20261126_230650_d6cefd): gen_3d 뒤 gen_3d_status 를 거듭 묻고, 앞 일에서 남은 사람인 탭에
browser_wait 를 「잠자기」로 걸어(청한 30~120초가 한 번에 10초로 잘림) 걸음 12개를 태우고 step_cap partial 로 끝났다. 답은 청한 대기 합
(5분)을 기다린 시간으로 적었고(판은 92초), 「끝나면 알려드릴게요」는 지킬 수 없는 약속이었다. 3D 는 477초 뒤 끝났지만 대화엔 아무것도
안 왔다. 같은 판 입력은 「캐릭터로 그려 줘」로 그린 스티커 그림(purpose=plain)이라 판 붙은 스탠드가 나왔다(판 검사 0.71).

양방향:
- 해야 할 것: 상태가 「굽는 중」이면 판을 접는다 · 맡긴 뒤 브라우저 일 없는 browser_wait 도 접는다 · 끝나면 주인 대화에 한 번 붙인다
  (주인 판이 끝난 뒤에) · 글은 영수증에서만 · 보통 그림이면 굽기 전에 꼴(입체 · 판)을 가른다 · 상태와 무대가 같은 단계 이름.
- 하면 안 되는 것: 진짜 브라우저 일의 browser_wait 를 접음 · 결과가 안 붙는 판(MCP 직접 호출)을 접음 · 주인 없는 판에 글을 붙임 ·
  같은 판에 두 번 붙임 · 판 모양을 원한 사람에게 결함이라 말함 · 사람이 준 사진을 막음 · 「붙어요」를 예고로 잡아 「실행 안 됨」을 붙임.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from test_gen3d_1114 import _Config, _Packs, _runner, _wait

from alture_jarvis.agent import BrowserAgent, _pack_handoff
from alture_jarvis.answer_claims import _completion_state
from alture_jarvis.config import JarvisConfig
from alture_jarvis.events import EventBus
from alture_jarvis.gen3d_tools import STAGE_LABELS, Gen3DTools, finish_note, stage_label
from alture_jarvis.jobs import JobStore
from alture_jarvis.models import ToolResult
from alture_jarvis.runtime import JarvisRuntime

UI_STATE = Path(__file__).resolve().parents[1] / "ui" / "src" / "workspace" / "gen3dState.ts"


# ── 상태 이름: 무대와 같은 줄 ─────────────────────────────────────────────
def test_stage_labels_are_the_same_line_as_the_3d_stage_on_screen() -> None:
    text = UI_STATE.read_text(encoding="utf-8")
    found = re.search(r"GEN3D_STEP_NAMES\s*=\s*\[([^\]]*)\]", text)
    assert found, "화면 단계 이름 줄을 못 찾았다"
    ui_names = tuple(json.loads("[" + found.group(1) + "]"))
    assert ui_names == STAGE_LABELS
    assert stage_label(3) == "큰 모양" and stage_label(0) == "" and stage_label(8) == "" and stage_label("x") == ""


# ── 걸음 기록으로 접을지 가르기 ───────────────────────────────────────────
def _step(tool: str, ok: bool = True, **evidence: Any) -> dict[str, Any]:
    return {"tool": tool, "ok": ok, "evidence": evidence}


HANDED = _step("gen_3d", job_id="g3_a", result_attaches=True)


def test_the_mac_run_is_wrapped_at_the_first_still_baking_status() -> None:
    steps = [_step("gen_3d_blender", found=True), HANDED, _step("gen_3d_status", job_id="g3_a", state="running", stage_label="배경 지우기 (1/7)")]
    found = _pack_handoff(steps)
    assert found == {"job_id": "g3_a", "why": "status_running", "stage": "배경 지우기 (1/7)", "tool": "gen_3d"}


def test_browser_wait_as_sleep_after_handing_off_is_wrapped() -> None:
    assert _pack_handoff([HANDED, _step("browser_wait", action="waited")])["why"] == "browser_wait_as_sleep"


def test_a_real_browser_wait_is_left_alone() -> None:
    # 맡긴 뒤 진짜 페이지 일을 하다 기다림 — 페이지 일이다
    assert _pack_handoff([HANDED, _step("browser_open", url="https://x.test"), _step("browser_wait")]) is None
    # 팩을 맡기지 않은 판의 browser_wait 는 늘 그대로
    assert _pack_handoff([_step("browser_open"), _step("browser_wait")]) is None
    assert _pack_handoff([_step("browser_wait")]) is None


def test_a_job_whose_result_does_not_come_back_by_itself_is_not_wrapped() -> None:
    # MCP 로 바로 부른 판 · 붙이는 문이 없는 판 — 접으면 결과가 아무 데도 안 온다
    no_attach = _step("gen_3d", job_id="g3_a")
    assert _pack_handoff([no_attach, _step("gen_3d_status", job_id="g3_a", state="running")]) is None
    assert _pack_handoff([no_attach, _step("browser_wait")]) is None


def test_done_failed_or_another_jobs_status_does_not_wrap() -> None:
    assert _pack_handoff([HANDED, _step("gen_3d_status", job_id="g3_a", state="done")]) is None
    assert _pack_handoff([HANDED, _step("gen_3d_status", job_id="g3_b", state="running")]) is None
    assert _pack_handoff([_step("gen_3d", ok=False, job_id="g3_a", result_attaches=True),
                          _step("gen_3d_status", job_id="g3_a", state="running")]) is None


def test_handed_off_is_not_partial_and_not_complete() -> None:
    assert _completion_state("wrapped_up:pack_handed_off", [(object(), False, "")], "고양이 3D 로 만들어줘") == "unmeasured"


# ── 판 전체(가짜 모델 · 가짜 도구) ─────────────────────────────────────────
class _Browser:
    def status(self) -> dict[str, Any]:
        return {"started": True}


class _Tools:
    names = {"gen_3d", "gen_3d_status", "browser_wait", "browser_open"}
    ollama_tools = [{"type": "function", "function": {"name": name, "description": name, "parameters": {"type": "object", "properties": {}}}}
                    for name in sorted(names)]


class _Gateway:
    def __init__(self, attaches: bool) -> None:
        self.attaches = attaches
        self.calls: list[str] = []

    def execute(self, name: str, arguments: dict[str, Any], *, job_id: str = "") -> ToolResult:
        self.calls.append(name)
        if name == "gen_3d":
            result: dict[str, Any] = {"ok": True, "job_id": "g3_20261126_230650_d6cefd"}
            if self.attaches:
                result["result_attaches"] = True
            return ToolResult(True, name, result=result)
        if name == "gen_3d_status":
            return ToolResult(True, name, result={"ok": True, "job_id": "g3_20261126_230650_d6cefd", "state": "running",
                                                  "stage_label": "배경 지우기 (1/7)"})
        return ToolResult(True, name, result={"action": "waited", "milliseconds": 10000, "url": "https://www.saramin.co.kr/x"})


class _Model:
    """맥 실물 순서를 그대로: 상태 셋 → (기다림 · 상태) 되풀이. 도구 없이 부르면 답."""

    SCRIPT = ["gen_3d", "gen_3d_status", "gen_3d_status", "gen_3d_status"] + ["browser_wait", "gen_3d_status"] * 6

    def __init__(self) -> None:
        self.turn = 0
        self.final_prompts: list[str] = []

    def chat_messages(self, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        if kwargs.get("tools") and self.turn < len(self.SCRIPT):
            name = self.SCRIPT[self.turn]
            self.turn += 1
            args = {"image_path": "/tmp/cat.png"} if name == "gen_3d" else {"job_id": "g3_20261126_230650_d6cefd"}
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}
        self.final_prompts.append(str(messages[-1].get("content") or ""))
        # 예고 그물(`_only_a_promise`)에 걸리는 꼴 — 일부러
        return {"role": "assistant", "content": "3D 굽기를 맡겼습니다. 끝나면 결과를 이 대화에 알려드리겠습니다."}


def _run(tmp_path: Path, attaches: bool) -> tuple[Any, _Gateway, _Model]:
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          browser_enabled=True, browser_task_timeout_sec=60)
    store = JobStore(tmp_path / "jarvis.db")
    gateway, model = _Gateway(attaches), _Model()
    agent = BrowserAgent(config, model, gateway, _Browser(), _Tools(), store, EventBus())
    job = store.create_job("chat", "agent", {"prompt": "이 그림 3D 로 만들어줘"})
    store.claim_next()
    return agent.run("이 그림 3D 로 만들어줘", job_id=job["id"], origin="chat"), gateway, model


def test_the_whole_run_hands_off_after_one_status_and_never_sleeps_on_a_tab(tmp_path: Path) -> None:
    result, gateway, model = _run(tmp_path, attaches=True)
    assert result.verification["stop_reason"] == "wrapped_up:pack_handed_off"
    assert gateway.calls == ["gen_3d", "gen_3d_status"], gateway.calls
    assert "browser_wait" not in gateway.calls
    assert result.verification["completion_state"] == "unmeasured"
    # 「붙을게요」는 예고가 아니다 — 런타임이 실제로 붙인다
    assert "실행되지 않았습니다" not in result.answer


def test_without_an_attaching_result_the_old_path_is_unchanged(tmp_path: Path) -> None:
    result, gateway, _ = _run(tmp_path, attaches=False)
    assert result.verification["stop_reason"] != "wrapped_up:pack_handed_off"
    assert len(gateway.calls) > 2


# ── 3D 도구: 주인 판에 한 번 · 글은 영수증에서 ─────────────────────────────
def _tools(tmp_path: Path) -> tuple[Gen3DTools, list[tuple[str, str, dict[str, Any], str]]]:
    tools = Gen3DTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs(True))
    runner = _runner(tmp_path)
    tools._runner = runner
    runner.on_change = tools._emit
    finished: list[tuple[str, str, dict[str, Any], str]] = []
    tools.on_finished = lambda owner, gen_id, found, intent: finished.append((owner, gen_id, found, intent))
    return tools, finished


def _image(tmp_path: Path, name: str = "cat.png") -> Path:
    image = tmp_path / "pics" / name
    image.parent.mkdir(exist_ok=True)
    image.write_bytes(b"\x89PNG fake")
    return image


def _until(check: Any, sec: float = 10.0) -> None:
    deadline = time.monotonic() + sec
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("기다린 일이 안 일어났다")


def test_a_finished_job_is_handed_to_its_owner_once(tmp_path: Path) -> None:
    tools, finished = _tools(tmp_path)
    out = tools.gen_3d({"image_path": str(_image(tmp_path)), "__job_id": "job_abc"})
    assert out["ok"] and out["result_attaches"] is True
    _wait(tools.runner, out["job_id"])
    _until(lambda: finished)
    # 끝난 뒤에 알림이 몇 번 더 나가도 한 번만
    tools._emit(out["job_id"])
    tools._emit(out["job_id"])
    assert len(finished) == 1
    owner, gen_id, found, _ = finished[0]
    assert (owner, gen_id, found["state"]) == ("job_abc", out["job_id"], "done")
    status = tools.gen_3d_status({"job_id": out["job_id"]})
    assert "result_attaches" not in status  # 끝난 판은 더 기다릴 것이 없다


def test_a_direct_mcp_call_attaches_nothing(tmp_path: Path) -> None:
    tools, finished = _tools(tmp_path)
    out = tools.gen_3d({"image_path": str(_image(tmp_path))})
    assert "result_attaches" not in out
    _wait(tools.runner, out["job_id"])
    time.sleep(0.2)
    assert finished == []


def test_status_while_baking_carries_the_screen_name_and_the_attach_promise(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path)
    out = tools.gen_3d({"image_path": str(_image(tmp_path)), "__job_id": "job_abc"})
    seen: list[dict[str, Any]] = []
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status = tools.gen_3d_status({"job_id": out["job_id"]})
        if status.get("state") == "running" and status.get("stage"):
            seen.append(status)
        if status.get("state") in {"done", "failed"}:
            break
        time.sleep(0.005)
    assert seen, "굽는 중 상태를 한 번도 못 봤다"
    for status in seen:
        assert status["result_attaches"] is True
        assert status["stage"]["label"] == STAGE_LABELS[status["stage"]["index"] - 1]
        assert status["stage_label"].startswith(status["stage"]["label"])


# ── 보통 그림이면 굽기 전에 꼴을 가른다 ───────────────────────────────────
def _drawn(tmp_path: Path, purpose: str, *, same_image: bool = True) -> Path:
    image = _image(tmp_path, "cat_character_s41628.png")
    other = image.with_name("other.png")
    (image.parent / "receipt.json").write_text(json.dumps({
        "ok": True, "image": str(image if same_image else other), "purpose": purpose,
        "prompt_given": "Cute chibi brown tabby kitten, sticker style",
    }), encoding="utf-8")
    return image


def test_a_plain_drawing_asks_which_shape_before_baking(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path)
    out = tools.gen_3d({"image_path": str(_drawn(tmp_path, "plain")), "__job_id": "job_abc"})
    assert out["ok"] is False and out["error"] == "needs_intent"
    tools_named = [row.get("tool") for row in out["next"]]
    assert tools_named == ["gen_image", "gen_3d", "ask_user"]
    assert out["next"][0]["arguments"]["purpose"] == "for_3d"
    assert out["next"][0]["arguments"]["prompt"] == "Cute chibi brown tabby kitten, sticker style"
    assert out["next"][1]["arguments"]["intent"] == "flat"
    assert tools.runner.get("g3_none") is None and not list((tmp_path / "out").glob("g3_*"))  # 굽지 않았다


def test_figure_on_a_plain_drawing_returns_the_redraw_call(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path)
    out = tools.gen_3d({"image_path": str(_drawn(tmp_path, "plain")), "intent": "figure"})
    assert out["error"] == "redraw_for_3d"
    assert out["next"][0]["tool"] == "gen_image" and out["next"][0]["arguments"]["purpose"] == "for_3d"


def test_flat_or_for_3d_or_a_users_own_picture_bakes_as_is(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path)
    flat = tools.gen_3d({"image_path": str(_drawn(tmp_path, "plain")), "intent": "flat"})
    assert flat["ok"], flat
    _wait(tools.runner, flat["job_id"])
    assert tools.gen_3d_status({"job_id": flat["job_id"]})["intent"] == "flat"
    for_3d = tools.gen_3d({"image_path": str(_drawn(tmp_path, "for_3d"))})
    assert for_3d["ok"], for_3d
    _wait(tools.runner, for_3d["job_id"])
    # 같은 폴더 영수증이 다른 그림 것이면 이 그림의 출처가 아니다
    moved = tools.gen_3d({"image_path": str(_drawn(tmp_path, "plain", same_image=False))})
    assert moved["ok"], moved
    _wait(tools.runner, moved["job_id"])
    own = tools.gen_3d({"image_path": str(_image(tmp_path, "photo.png"))})
    assert own["ok"], own
    _wait(tools.runner, own["job_id"])
    assert tools.gen_3d({"image_path": str(_image(tmp_path, "x.png")), "intent": "statue"})["ok"] is False


# ── 붙는 글: 영수증에서만 · 판 모양은 의도에 따라 ───────────────────────────
MAC_DONE = {
    "state": "done", "error": None,
    "receipt": {
        "files": {"glb": "/Users/u/Documents/Sonjari/gen3d/g3_x/cat.glb", "views": "/Users/u/Documents/Sonjari/gen3d/g3_x/cat_views.png"},
        "measured": {"sec": 477.1, "defects": {"flags": []},
                     "backing": {"share": {"x": 0.144, "z": 0.714}, "axis": "z", "flag": "뒤에 얇은 판이 붙었다(0.71배씩) — 스탠드 · 키링 · 받침대로 쓸 거면 그대로"}},
        "printable": {"ok": False, "why": ["비다양체 가장자리 9개"]},
    },
}


def test_the_note_is_built_from_the_receipt_only() -> None:
    text = finish_note("g3_x", MAC_DONE)
    assert "477.1초" in text and "cat.glb" in text and "cat_views.png" in text
    assert "뒤에 얇은 판이 붙었다" in text and "비다양체 가장자리 9개" in text
    numbers = set(re.findall(r"\d+(?:\.\d+)?", text))
    allowed = set(re.findall(r"\d+(?:\.\d+)?", json.dumps(MAC_DONE, ensure_ascii=False))) | {"3"}  # 「3D」
    assert numbers <= allowed, numbers - allowed


def test_a_wanted_plate_is_not_called_a_defect() -> None:
    text = finish_note("g3_x", MAC_DONE, intent="flat")
    assert "말씀하신 스탠드" in text and "뒤에 얇은 판이 붙었다" not in text


def test_english_note_has_no_korean_and_failures_say_why() -> None:
    text = finish_note("g3_x", MAC_DONE, lang="en")
    assert not re.search(r"[가-힣]", text) and "cat.glb" in text and "stand or keyring" in text
    assert "취소" in finish_note("g3_x", {"state": "failed", "error": "cancelled"})
    assert "out of memory" in finish_note("g3_x", {"state": "failed", "error": "out of memory"})


# ── 런타임: 주인 판이 끝난 뒤 그 대화에 ──────────────────────────────────
def test_runtime_attaches_after_the_owner_turn_is_saved(tmp_path: Path) -> None:
    statuses = iter(["running", "running", "completed"])
    added: list[tuple[str, str, str, str, dict[str, Any]]] = []
    published: list[tuple[str, dict[str, Any]]] = []
    done = threading.Event()

    def add_message(session_id: str, role: str, content: str, *, kind: str, metadata: dict[str, Any]) -> int:
        added.append((session_id, role, content, kind, metadata))
        return 7

    fake = SimpleNamespace(
        PACK_RESULT_OWNER_WAIT_SEC=30.0,
        store=SimpleNamespace(get_job=lambda job_id: {"status": next(statuses, "completed"), "payload": {"session_id": "room-1"}}),
        memory=SimpleNamespace(add_message=add_message),
        events=SimpleNamespace(publish=lambda event, payload: (published.append((event, payload)), done.set())),
        _session_id=lambda payload: payload["session_id"],
    )
    output = tmp_path / "cat.glb"
    output.touch()
    found = {**MAC_DONE, "receipt": {**MAC_DONE["receipt"], "files": {"glb": str(output)}}}
    JarvisRuntime._attach_pack_result(fake, "job_abc", "g3_x", found, "")
    assert done.wait(10), "붙이지 않았다"
    assert len(added) == 1
    session_id, role, content, kind, metadata = added[0]
    assert (session_id, role, kind) == ("room-1", "assistant", "pack_result")
    assert "cat.glb" in content and metadata["gen_id"] == "g3_x" and metadata["job_id"] == "job_abc"
    assert published[0][0] == "conversation_appended" and published[0][1]["session_id"] == "room-1"
