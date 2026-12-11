"""영상 · 노래 팩도 결과를 맡긴 대화에 저절로 붙이고, 판은 기다리지 않고 접는다 (2026-11-27 · 3D 28a4754c 를 넓힘).

양방향:
- 해야 할 것: 손자리 판이 맡긴 시안 · 본판 · 곡 · 구간 다시가 끝나면 주인에게 한 번 · 글은 영수증(판 기록)에서만 ·
  상태가 「굽는 중」이면 판을 접는다(3D 와 같은 `_pack_handoff`) · 접을 때 말에 그 팩 이름.
- 하면 안 되는 것: 주인 없는 판(클로드가 MCP 로 바로 부름)에 붙임 · 같은 판에 두 번 · 결과가 안 붙는 판을 접음 · 글에 언어 모델.
"""
from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from test_gensong_1125 import R6040, REF, _runner as _song_runner, _wait as _song_wait
from test_genvideo_1116 import _board, _runner as _video_runner, _wait as _video_wait

from alture_jarvis.agent import _pack_handoff
from alture_jarvis.gensong_tools import GenSongTools, song_finish_note
from alture_jarvis.genvideo_tools import GenVideoTools, video_finish_note
from alture_jarvis.pack_attach import ResultAttach
from alture_jarvis.runtime import JarvisRuntime


class _Cfg:
    def __init__(self, root: Path) -> None:
        self.data_dir = root / "data"
        self.documents_dir = root / "docs"
        self.output_dir = root / "outputs"
        for key in ("genvideo_bin_dir", "genvideo_models_dir", "genvideo_ltx_dir", "genvideo_gpu", "genvideo_busy_cmd", "gensong_device"):
            setattr(self, key, "")


class _Packs:
    def is_enabled(self, pack_id: str) -> bool:
        return pack_id in {"genvideo", "gensong"}


def _until(check: Any, sec: float = 10.0) -> None:
    import time

    deadline = time.monotonic() + sec
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("기다린 일이 안 일어났다")


# ── 문 하나: 주인 있는 판에 한 번 ─────────────────────────────────────────
def test_result_attach_once_and_only_with_an_owner() -> None:
    got: list[tuple[str, str]] = []
    gate = ResultAttach()
    gate.on_finished = lambda owner, job_id, found: got.append((owner, job_id))
    gate.own("v1", "job_a")
    assert gate.attaches("v1") and not gate.attaches("v2")
    assert not gate.maybe_finished("v1", {"state": "running"})
    assert gate.maybe_finished("v1", {"state": "done"}) and not gate.maybe_finished("v1", {"state": "done"})
    assert not gate.maybe_finished("v2", {"state": "done"})  # 주인 없음(MCP 직접 호출)
    assert got == [("job_a", "v1")]


# ── 영상 ─────────────────────────────────────────────────────────────────
def _video_tools(tmp_path: Path) -> tuple[GenVideoTools, list[tuple[str, str, dict[str, Any]]]]:
    tools = GenVideoTools(_Cfg(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    runner = _video_runner(tmp_path)
    tools._runner = runner
    runner.on_change = tools._emit
    finished: list[tuple[str, str, dict[str, Any]]] = []
    tools.attach.on_finished = lambda owner, job_id, found: finished.append((owner, job_id, found))
    return tools, finished


def test_a_video_batch_from_a_sonjari_run_attaches_its_result_once(tmp_path: Path) -> None:
    tools, finished = _video_tools(tmp_path)
    out = tools.gen_video_batch({"storyboard": _board(), "__job_id": "job_v"})
    assert out["ok"] and out["result_attaches"] is True and "저절로 붙는다" in out["instruction"]
    _video_wait(tools.runner, out["job_id"])
    _until(lambda: finished)
    assert [(o, j) for o, j, _ in finished] == [("job_v", out["job_id"])]
    tools._emit(out["job_id"])  # 끝난 뒤 알림이 또 와도 두 번 안 붙는다
    assert len(finished) == 1
    note = video_finish_note(out["job_id"], finished[0][2], folder="C:/x/genvideo/" + out["job_id"])
    assert "영상 시안 굽기가 끝났어요" in note and "만든 컷: 2개" in note and "pick_sheet.png" in note and "본판" in note


def test_a_direct_mcp_video_batch_attaches_nothing_and_keeps_the_old_instruction(tmp_path: Path) -> None:
    tools, finished = _video_tools(tmp_path)
    out = tools.gen_video_batch({"storyboard": _board()})
    assert out["ok"] and "result_attaches" not in out and "gen_video_status" in out["instruction"]
    _video_wait(tools.runner, out["job_id"])
    assert finished == []


def test_video_status_while_baking_carries_the_attach_promise(tmp_path: Path) -> None:
    tools, _ = _video_tools(tmp_path)
    tools.attach.own("vid_x", "job_v")
    tools._runner.get = lambda job_id: {"job_id": job_id, "state": "running", "kind": "batch"}  # type: ignore[method-assign]
    assert tools.gen_video_status({"job_id": "vid_x"})["result_attaches"] is True
    tools._runner.get = lambda job_id: {"job_id": job_id, "state": "done", "kind": "batch"}  # type: ignore[method-assign]
    assert "result_attaches" not in tools.gen_video_status({"job_id": "vid_x"})


def test_video_failed_note_says_why() -> None:
    assert "끝나지 못했어요 — all_failed" in video_finish_note("v1", {"state": "failed", "error": "all_failed: x"})
    assert video_finish_note("v1", {"state": "failed", "error": "cancelled", "kind": "finish"}) == "영상 본판 굽기(판 v1)를 취소했어요."
    en = video_finish_note("v1", {"state": "done", "kind": "batch", "receipt": {"files": {"clips": ["a.mp4"], "pick_sheet": "p.png"},
                                                                               "measured": {"sec": 61.0, "done": 1, "failed": 0}}}, lang="en")
    assert en.isascii() or all(ord(ch) < 0x3130 or ord(ch) > 0xD7A3 for ch in en)  # 한글 없음


# ── 노래 ─────────────────────────────────────────────────────────────────
def _song_tools(tmp_path: Path, **runner_kw: Any) -> tuple[GenSongTools, list[tuple[str, str, dict[str, Any]]], str]:
    tools = GenSongTools(_Cfg(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    tools._runner = _song_runner(tmp_path, **runner_kw)
    tools._runner.on_finished = tools._song_done
    finished: list[tuple[str, str, dict[str, Any]]] = []
    tools.attach.on_finished = lambda owner, job_id, found: finished.append((owner, job_id, found))
    plan = tools.gen_song_plan({"reference": REF, "bpm": 98, "sections": [
        {"name": "Intro", "bars": 4, "sing": False, "mood": "shimmering guitar arpeggio, slow swell"},
        {"name": "Verse 1", "bars": 2, "mood": "soft intimate"}]})
    assert plan["ok"], plan
    return tools, finished, plan["plan_id"]


def _song(plan_id: str) -> dict[str, Any]:
    return {"plan_id": plan_id, "caption": R6040["caption"], "lyrics": "[Intro]\n\n[Verse 1]\n불 꺼진 창가에 기대어\n\n[End]"}


def test_a_song_batch_from_a_sonjari_run_attaches_once_with_each_seed(tmp_path: Path) -> None:
    tools, finished, plan_id = _song_tools(tmp_path, fail={605})
    out = tools.gen_song_batch({**_song(plan_id), "seeds": [604, 605], "__job_id": "job_s"})
    assert out["ok"] and out["result_attaches"] is True
    _song_wait(tools.runner, out["job_id"])
    _until(lambda: finished)
    assert [(o, j) for o, j, _ in finished] == [("job_s", out["job_id"])]
    note = song_finish_note(out["job_id"], finished[0][2])
    assert "2곡 중 1곡 나옴" in note and "씨앗 604" in note and "씨앗 605: 실패 — ace_synth_failed" in note
    assert "마음에 드는 곡" in note


def test_a_direct_mcp_song_batch_attaches_nothing(tmp_path: Path) -> None:
    tools, finished, plan_id = _song_tools(tmp_path)
    out = tools.gen_song_batch({**_song(plan_id), "seeds": [604]})
    assert out["ok"] and "result_attaches" not in out
    _song_wait(tools.runner, out["job_id"])
    assert finished == []


# ── 판 접기: 영상 · 노래 상태도 3D 와 같이 ──────────────────────────────────
def _step(tool: str, ok: bool = True, **evidence: Any) -> dict[str, Any]:
    return {"tool": tool, "ok": ok, "evidence": evidence}


def test_video_and_song_runs_are_wrapped_at_the_first_still_baking_status() -> None:
    video = [_step("gen_video_batch", job_id="v1", result_attaches=True), _step("gen_video_status", job_id="v1", state="queued")]
    assert _pack_handoff(video) == {"job_id": "v1", "why": "status_running", "stage": "", "tool": "gen_video_batch"}
    song = [_step("gen_song_batch", job_id="s1", result_attaches=True), _step("gen_song_status", job_id="s1", state="running")]
    assert _pack_handoff(song)["tool"] == "gen_song_batch"
    # 결과가 안 붙는 판(MCP) · 끝난 판은 접지 않는다
    assert _pack_handoff([_step("gen_song_batch", job_id="s1"), _step("gen_song_status", job_id="s1", state="running")]) is None
    assert _pack_handoff([song[0], _step("gen_song_status", job_id="s1", state="done")]) is None


# ── 런타임: 셋이 한 길 ──────────────────────────────────────────────────────
def test_runtime_note_path_is_shared_and_never_calls_a_model(tmp_path: Path) -> None:
    added: list[tuple[str, str, str, str, dict[str, Any]]] = []
    published: list[tuple[str, dict[str, Any]]] = []
    done = threading.Event()
    fake = SimpleNamespace(
        PACK_RESULT_OWNER_WAIT_SEC=5.0,
        store=SimpleNamespace(get_job=lambda job_id: {"status": "completed", "payload": {"session_id": "room-2"}}),
        memory=SimpleNamespace(add_message=lambda s, r, c, *, kind, metadata: (added.append((s, r, c, kind, metadata)), 9)[1]),
        events=SimpleNamespace(publish=lambda event, payload: (published.append((event, payload)), done.set())),
        _session_id=lambda payload: payload["session_id"],
        ollama=None,  # 글 모델을 부르면 여기서 터진다
    )
    JarvisRuntime._attach_pack_note(fake, "job_s", "gs_1", "gensong", "done", lambda lang: f"노래 생성 완료: {tmp_path / 'missing.wav'}",
                                   outputs=[str(tmp_path / "missing.wav")])
    assert done.wait(10)
    assert added[0][0] == "room-2" and added[0][3] == "pack_result" and added[0][4]["pack"] == "gensong"
    assert "missing.wav" not in added[0][2] and "못했습니다" in added[0][2]
    assert published[0][0] == "conversation_appended" and published[0][1]["pack"] == "gensong"
