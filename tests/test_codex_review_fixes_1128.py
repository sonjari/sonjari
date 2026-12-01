"""11-28 교차 검토(GPT-6.2 아스트라)가 오늘 고친 완료 판정에서 찾은 구멍들 — 양방향으로 막는다.

2. 3D 를 맡기기만 하고 접히지 않은 판이 complete — 맡김은 「다 됨」이 아니다(all_met 이 맡김 줄을 빼고 센다).
3. 읽기형 절차(list · read …)가 「임시 저장」으로 세짐 — 실제 레시피는 절차 이름이 `run` 이라 그건 그대로 세야 한다.
4. 상태 도구가 job_not_found 를 돌려준 사라진 판이 계속 「만드는 중」.
5. .mp3 요구를 노래 팩 맡김이 채움 — 노래 팩은 .wav 만 만든다.
6. 「모름 (조회 실패)」처럼 괄호 단서가 붙은 「없다는 말」이 채움(met)으로 세짐.
7. 글머리표로 쓴 예고(「- 확인하겠습니다.」)는 예고 검사를 빠져나감.
8. 배운 레시피 폴더에 깨진 파일 하나가 생기면 다시 읽기가 직전까지 쓰던 배운 레시피를 다 지움.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alture_jarvis import plan
from alture_jarvis.answer_claims import _completion_state
from alture_jarvis.config import JarvisConfig
from alture_jarvis.outbound import check_needs
from alture_jarvis.pack_attach import pending_handoffs
from alture_jarvis.recipe_from_run import draft_from_run, learned_search_recipe
from alture_jarvis.site_recipes import SiteRecipeTools


def _step(tool: str, ok: bool = True, **evidence: Any) -> dict[str, Any]:
    return {"tool": tool, "ok": ok, "evidence": evidence}


HANDED_3D = _step("gen_3d", job_id="g3_a", result_attaches=True)
THREE_D = "귀여운 곰 3D 모델 파일로 만들어 줘"
SAVE = "이 글을 스레드에 임시 저장해 줘: 오늘 만든 앱 이야기"


def _checked(prompt: str, kind: str, steps: list[dict[str, Any]]):
    reqs = [r for r in plan.extract(prompt) if r.kind == kind]
    assert reqs
    return plan.check(reqs, sources=[], steps=steps)


# ── 2 ────────────────────────────────────────────────────────────────────
def test_a_handoff_alone_is_in_progress_but_not_all_met() -> None:
    results = _checked(THREE_D, "artifact", [HANDED_3D])
    assert results[0][1]  # 대조표에는 「맡겨서 만드는 중」으로 선다(실패 아님)
    assert not plan.all_met(results)  # 그러나 다 끝난 것은 아니다
    assert _completion_state("model_done", results, THREE_D, steps=[HANDED_3D], answer="맡겼습니다.") != "complete"


def test_a_real_file_still_makes_it_all_met(tmp_path: Path) -> None:
    glb = tmp_path / "bear.glb"
    glb.write_bytes(b"glTF")
    done = _step("gen_3d_status", job_id="g3_a", state="done", receipt={"files": {"glb": str(glb)}}, output_paths=[str(glb)])
    assert plan.all_met(_checked(THREE_D, "artifact", [HANDED_3D, done]))


def test_the_pack_handoff_wrap_up_stays_unmeasured() -> None:
    results = _checked(THREE_D, "artifact", [HANDED_3D])
    assert _completion_state("wrapped_up:pack_handed_off", results, THREE_D, steps=[HANDED_3D], answer="맡겼습니다.") == "unmeasured"


# ── 3 ────────────────────────────────────────────────────────────────────
def test_a_read_type_recipe_action_is_not_a_save() -> None:
    for action in ("list", "list_drafts", "read", "search", "view_drafts", "status"):
        steps = [_step("site_run", site="threads_draft", action=action, status="done")]
        assert not _checked(SAVE, "action", steps)[0][1], action


def test_the_real_threads_recipe_action_run_still_counts() -> None:
    # 실제 레시피(recipes_1126 threads_draft.json)의 절차는 `run` 하나뿐 — 이것을 못 세면 같은 글을 두 번 저장한다(맥 ed90b7f0).
    assert _checked(SAVE, "action", [_step("site_run", site="threads_draft", action="run", status="done")])[0][1]
    assert _checked(SAVE, "action", [_step("site_run", site="threads_draft", action="save_draft", status="done")])[0][1]


# ── 4 ────────────────────────────────────────────────────────────────────
def test_a_job_the_status_tool_says_is_gone_is_not_pending() -> None:
    gone = _step("gen_3d_status", ok=False, error="job_not_found: g3_a")
    assert pending_handoffs([HANDED_3D, gone]) == []
    assert not _checked(THREE_D, "artifact", [HANDED_3D, gone])[0][1]


def test_a_status_call_that_just_failed_to_reach_keeps_it_pending() -> None:
    flaky = _step("gen_3d_status", ok=False, error="timeout")
    assert pending_handoffs([HANDED_3D, flaky]) == [("gen_3d", "g3_a")]


# ── 5 ────────────────────────────────────────────────────────────────────
def test_a_song_handoff_does_not_fill_an_mp3_requirement() -> None:
    song = _step("gen_song_batch", job_id="s1", result_attaches=True)
    mp3 = plan.Requirement("artifact", "실제 산출물 파일 만들기", (".mp3",))
    wav = plan.Requirement("artifact", "실제 산출물 파일 만들기", (".wav",))
    assert not plan.check([mp3], sources=[], steps=[song])[0][1]
    assert plan.check([wav], sources=[], steps=[song])[0][1]


# ── 6 ────────────────────────────────────────────────────────────────────
def _met(answer: str, label: str) -> Any:
    return check_needs([label], answer)[0]["met"]


def test_unknown_with_a_parenthetical_note_is_not_met() -> None:
    assert _met("**관세율:** 모름 (공식 자료 조회 실패)", "관세율") is not True
    assert _met("- 환율: unknown (rate page blocked)", "환율") is not True


def test_real_values_with_notes_and_a_bare_none_stay_as_before() -> None:
    assert _met("**가격:** 689,000원(할인 제외)", "가격") is True
    table = "| 도구 | 미리 색인 여부 |\n|---|---|\n| A | 없음 — 코드베이스 색인은 없고 컨텍스트 파일만 읽는다 |\n"
    assert _met(table, "미리 색인 여부") is True  # 「없음」이 그 자체로 답인 칸은 그대로(test_needs_unobtained_and_partial_1102 와 같은 표본)


# ── 7 ────────────────────────────────────────────────────────────────────
READ_TASK = "posts 데이터를 읽어서 표로 정리해 줘"


def test_a_bulleted_promise_with_no_tools_is_partial() -> None:
    for answer in ("- 데이터를 확인하겠습니다.", "1. posts 를 열어 보겠습니다.\n2. 정리해 드리겠습니다."):
        assert _completion_state("model_done", [], READ_TASK, steps=[], answer=answer) == "partial", answer


def test_a_bulleted_real_answer_is_not_mistaken_for_a_promise() -> None:
    answer = "- 게시글 12개를 읽었습니다.\n- 가장 많이 본 글은 「첫 출시」(조회 340)입니다."
    assert _completion_state("model_done", [], READ_TASK, steps=[_step("file_read")], answer=answer) != "partial"


# ── 8 ────────────────────────────────────────────────────────────────────
def _learned_recipe() -> dict[str, Any]:
    url = "https://www.yes24.com/Product/Search?domain=ALL&query=%ED%8C%8C%EC%9D%B4%EC%8D%AC"
    steps = [
        {"tool": "browser_open", "ok": True, "arguments": {"url": "https://www.yes24.com/"}, "evidence": {"url": "https://www.yes24.com/"}},
        {"tool": "browser_open", "ok": True, "arguments": {"url": url}, "evidence": {"url": url}},
    ]
    recipe = learned_search_recipe(draft_from_run("예스24 에서 파이썬 책 찾아 줘", steps, job_id="j-1"))
    assert recipe is not None
    return recipe


def test_a_broken_learned_file_does_not_erase_the_working_learned_recipes(tmp_path: Path) -> None:
    shipped = tmp_path / "recipes"
    shipped.mkdir()
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                       site_recipe_dir=shipped, documents_dir=tmp_path / "documents")
    tools = SiteRecipeTools(cfg, worker=None)
    learned_dir = Path(cfg.user_recipes_dir)
    learned_dir.mkdir(parents=True, exist_ok=True)
    recipe = _learned_recipe()
    (learned_dir / f"{recipe['name']}.json").write_text(json.dumps(recipe, ensure_ascii=False), encoding="utf-8")
    assert recipe["name"] in tools.recipes
    (learned_dir / "broken.json").write_text("{ not json", encoding="utf-8")
    assert recipe["name"] in tools.recipes  # 깨진 파일 하나가 돌던 배운 레시피를 지우지 않는다
