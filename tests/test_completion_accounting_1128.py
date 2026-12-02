"""「무엇을 한 것으로 세는가」 세 가지 — 맡겨 뒤에서 만드는 중 · 레시피가 끝낸 동작 · 아무것도 안 하고 예고만 (2026-11-28).

실물:
- 3D 를 맡기고 「굽기 시작」까지 한 판이 「❌ 실제 산출물 파일 만들기 · partial」 — 팩 일은 뒤에서 돌고 파일은 끝난 뒤 그 대화에 코드가 붙인다
  (pack_attach · 11-27 28a4754c). 그 순간 파일이 없는 것이 맞는 상태다.
- 맥 판 ed90b7f0: `site_run threads_draft` 가 done(임시저장까지 마침)인데 「❌ 임시저장 — 실행 안 됨」 → 호스트가 다시 시켜 같은 글을 두 번 저장.
- 팀 노트북 판 da88f3e1(281초): 게시글 데이터를 읽어 정리하는 일인데 도구 0걸음에 답이 「posts 데이터가 있는지 확인한다」 한 줄 — complete.

양방향:
- 세야 하는 것: 맡김이 성공이고 아직 안 끝난 3D · 영상 · 노래 / done 으로 돌려준 임시저장 레시피 / 실제로 읽고 정리한 답.
- 여전히 실패여야 하는 것: 맡기기 자체가 실패 · 끝내 failed 로 끝난 판 · 요구한 형식(.docx)을 그 팩이 못 주는 일 · `result_attaches` 를 안 준 맡김 /
  레시피가 실패 · unverified(확인 못 한 저장) · 읽기 전용 레시피(이름에 draft 없음) / 도구 0걸음 예고 · 도구는 썼지만 모두 실패한 예고 ·
  잡담(일을 안 시킴).
"""
from __future__ import annotations

from typing import Any

from alture_jarvis import plan
from alture_jarvis.answer_claims import _completion_state
from alture_jarvis.pack_attach import pending_handoff_for, pending_handoffs


def _step(tool: str, ok: bool = True, **evidence: Any) -> dict[str, Any]:
    return {"tool": tool, "ok": ok, "evidence": evidence}


HANDED_3D = _step("gen_3d", job_id="g3_a", result_attaches=True)
THREE_D = "귀여운 곰 3D 모델 파일로 만들어 줘"


def test_draft_path_and_prohibited_publish_buttons_are_not_publish_requests():
    prompt = (r"C:\work\발행\글.json 의 글을 임시 저장해라. "
              "마지막 단추(공유하기 · 게시 · 보내기)는 누르지 않는다.")
    def actions(text):
        return {r.target for r in plan.extract(text) if r.kind == "action"}

    assert actions(prompt) == {"naver_blog_save_draft"}
    assert "naver_blog_publish" in actions(prompt + " 그 뒤 검토한 다른 글을 발행해.")


def _artifact_ok(prompt: str, steps: list[dict[str, Any]]) -> tuple[bool, str]:
    reqs = [r for r in plan.extract(prompt) if r.kind == "artifact"]
    assert reqs, "산출물 요구가 서야 시험이 된다"
    [(_, ok, saw)] = plan.check(reqs, sources=[], steps=steps)
    return ok, saw


# ── 1. 맡겨서 뒤에서 만드는 중 ────────────────────────────────────────────
def test_a_started_3d_bake_counts_as_in_progress_not_a_failure() -> None:
    ok, saw = _artifact_ok(THREE_D, [HANDED_3D, _step("gen_3d_status", job_id="g3_a", state="running")])
    assert ok and "뒤에서 만드는 중" in saw


def test_handed_off_with_no_status_check_yet_also_counts() -> None:
    assert _artifact_ok(THREE_D, [HANDED_3D])[0]


def test_video_and_song_handoffs_count_for_their_own_formats() -> None:
    video = _step("gen_video_batch", job_id="v1", result_attaches=True)
    song = _step("gen_song_batch", job_id="s1", result_attaches=True)
    assert plan.check([plan.Requirement("artifact", "실제 산출물 파일 만들기", (".webm",))], sources=[], steps=[video])[0][1]
    assert plan.check([plan.Requirement("artifact", "실제 산출물 파일 만들기", (".wav",))], sources=[], steps=[song])[0][1]


def test_a_failed_handoff_is_still_a_failure() -> None:
    assert not _artifact_ok(THREE_D, [_step("gen_3d", ok=False, error="no_gpu")])[0]
    # 맡겼다고 답했지만 도구가 `result_attaches`(저절로 붙는다)를 안 준 판 — 뒤에서 만들어 붙일 약속이 없다.
    assert not _artifact_ok(THREE_D, [_step("gen_3d", job_id="g3_a")])[0]
    # 판 id 가 없으면 무엇을 기다리는지 알 수 없다.
    assert not _artifact_ok(THREE_D, [_step("gen_3d", result_attaches=True)])[0]


def test_a_job_that_ended_failed_or_empty_is_not_in_progress() -> None:
    for state in ("failed", "cancelled", "done"):  # done 인데 파일이 없으면(영수증 files 비어 있음) 이것도 진짜 미달이다
        steps = [HANDED_3D, _step("gen_3d_status", job_id="g3_a", state=state)]
        assert pending_handoffs(steps) == []
        assert not _artifact_ok(THREE_D, steps)[0], state


def test_a_done_job_with_its_file_is_counted_by_the_file_not_the_handoff(tmp_path) -> None:
    glb = tmp_path / "bear.glb"
    glb.write_bytes(b"glTF")
    done = _step("gen_3d_status", job_id="g3_a", state="done", receipt={"files": {"glb": str(glb)}}, output_paths=[str(glb)])
    ok, saw = _artifact_ok(THREE_D, [HANDED_3D, done])
    assert ok and "맡겨서" not in saw


def test_a_handoff_cannot_fill_a_format_the_pack_never_returns() -> None:
    steps = [HANDED_3D]
    assert pending_handoff_for(steps, (".docx",)) is None
    assert pending_handoff_for(steps, (".glb",)) == ("gen_3d", "g3_a")
    assert not _artifact_ok("3D 모델 만들고 보고서.docx 도 만들어 줘", steps)[0]


def test_another_job_ending_does_not_hide_a_job_still_running() -> None:
    steps = [HANDED_3D, _step("gen_3d", job_id="g3_b", result_attaches=True), _step("gen_3d_status", job_id="g3_a", state="done")]
    assert pending_handoffs(steps) == [("gen_3d", "g3_b")]


# ── 2. 레시피가 끝낸 동작은 그 동작을 시킨 요구의 이행 ─────────────────────
SAVE = "이 글을 스레드에 임시 저장해 줘: 오늘 만든 앱 이야기"


def _action(prompt: str, steps: list[dict[str, Any]]) -> tuple[bool, str]:
    reqs = [r for r in plan.extract(prompt) if r.kind == "action"]
    assert reqs and reqs[0].label == "임시저장"
    [(_, ok, saw)] = plan.check(reqs, sources=[], steps=steps)
    return ok, saw


def test_a_done_draft_recipe_fulfils_the_draft_requirement() -> None:
    ok, saw = _action(SAVE, [_step("site_run", site="threads_draft", action="run", status="done")])
    assert ok and "threads_draft" in saw


def test_manual_draft_save_reports_the_click_and_checks_its_effect():
    previous = _step("site_run", ok=False)
    previous["arguments"] = {"site": "threads_draft", "action": "run", "params": {"text": "fixture text"}}
    fill = _step("browser_fill", action="filled", url="https://www.threads.com/")
    fill["arguments"] = {"value": "fixture text"}
    click = _step("browser_click", action="clicked", url="https://www.threads.com/", label="저장", verified=False)
    assert _action(SAVE, [previous, fill, click]) == (False, "저장 누름 · 임시 저장본 확인 필요")
    click["evidence"]["verified"] = True
    click["arguments"] = {"expect": {"kind": "text_disappears", "value": "임시 저장하시겠어요?"}}
    assert _action(SAVE, [previous, fill, click]) == (True, "저장 후 임시 저장 확인창 닫힘")
    assert _action(SAVE, [previous, click]) == (False, "실행 안 됨")
    click["evidence"]["url"] = "https://example.test/"
    assert _action(SAVE, [previous, fill, click]) == (False, "실행 안 됨")


def test_the_naver_tool_still_fulfils_it_the_old_way() -> None:
    assert _action(SAVE, [_step("naver_blog_save_draft")])[0]


def test_recipe_failure_unverified_or_unrelated_recipes_do_not_count() -> None:
    assert not _action(SAVE, [_step("site_run", ok=False, site="threads_draft", status="failed")])[0]
    # 「화면에서 증거를 못 읽었습니다. 클릭이 먹었을 수 있다」 — 걸음은 ok 여도 저장을 확인 못 했다.
    assert not _action(SAVE, [_step("site_run", site="threads_draft", status="unverified")])[0]
    assert not _action(SAVE, [_step("site_run", site="threads_draft", status="done", verified=False)])[0]
    # draft 절차가 아닌 레시피(검색 · 읽기) 가 done 이라고 저장을 한 것이 아니다.
    assert not _action(SAVE, [_step("site_run", site="yes24_learned", action="search", status="done")])[0]
    # 도구 이름이 같아도 걸음이 없으면 없다.
    assert not _action(SAVE, [])[0]


def test_the_recipe_name_comes_from_the_tool_not_the_models_arguments() -> None:
    step = _step("site_run", site="yes24_learned", status="done")
    step["arguments"] = {"site": "threads_draft"}
    assert not _action(SAVE, [step])[0]


# ── 3. 아무것도 안 읽고 예고 한 줄이면 완료가 아니다 ───────────────────────
READ_TASK = "posts 데이터를 읽어서 표로 정리해 줘"


def _state(answer: str, steps: list[dict[str, Any]], prompt: str = READ_TASK, stop: str = "model_done") -> str:
    return _completion_state(stop, [], prompt, steps=steps, answer=answer)


def test_zero_tool_calls_and_a_one_line_promise_is_partial() -> None:
    assert _state("posts 데이터가 있는지 확인한다.", []) == "partial"
    assert _state("먼저 데이터를 읽겠습니다.", [], stop="model_answered") == "partial"


def test_a_promise_after_only_failed_tools_is_partial_too() -> None:
    assert _state("posts 데이터가 있는지 확인한다.", [_step("local_read_text_file", ok=False)]) == "partial"


def test_a_real_answer_after_reading_stays_complete() -> None:
    answer = "posts 데이터에서 3건을 읽어 정리했습니다.\n| 제목 | 조회 |\n|---|---|\n| 가 | 10 |\n| 나 | 20 |\n| 다 | 30 |"
    assert _state(answer, [_step("local_read_text_file")]) == "complete"
    assert _state("posts 데이터가 있는지 확인한다.", [_step("local_read_text_file")]) == "complete"  # 읽은 판은 기존 `ended_on_promise` 가 맡는다


def test_a_factual_answer_without_tools_and_small_talk_are_untouched() -> None:
    assert _state("posts 는 모두 12건입니다. 가장 오래된 글은 3월 것입니다.", []) == "complete"
    assert _completion_state("model_answered", [], "안녕 반가워", steps=[], answer="안녕하세요. 확인하겠습니다.") == "answered"


def test_handoff_wrap_up_is_still_unmeasured() -> None:
    assert _completion_state("wrapped_up:pack_handed_off", [], THREE_D, steps=[HANDED_3D], answer="맡겼습니다. 끝나면 붙습니다.") == "unmeasured"
