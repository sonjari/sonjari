"""답 줄을 걸음 기록 · 읽은 글과 맞대는 검사 셋 (2026-11-26 스레드 실물 — `step_claims` 설명).

1. 실패한 걸음을 ✅ 로 — 판 e657bb49 의 짜임(주제 「AI Threads」 고르기가 8초 시간 초과로 실패, 답은 「1개 ✅」).
2. 계정 오보 — 판 55d9f103 의 짜임(「채널: mondlab_dev」 — 홈 피드 맨 위 남의 글 작성자).
3. 「적지 마라」 위반 — 맥에서 돈 판이라 PC 기록에 없다. 가짜 이력서 · 공고로 만든다.
헛걸림 반례(재시도 성공 · 다른 걸음이 실제로 고름 · 이름표 없는 작성자 · 남의 채널 이름 · 공고에도 있는 값)를 같이 둔다.
"""
from __future__ import annotations

import json
from typing import Any

from alture_jarvis.agent import BrowserAgent
from alture_jarvis.step_claims import (
    documents_of,
    failed_steps_said_done,
    forbidden_copies,
    forbidden_copy_rules,
    tool_texts_of,
    ungrounded_account_lines,
)

# --- 1. 실패한 걸음을 「됐다」로 ------------------------------------------------------------------------------------

E657_ANSWER = """「스레드 2」 임시 저장이 완료되었습니다.

**끝난 상태 요약:**

- **계정 확인:** `@sonjari.dev` ✅
- **글 내용:** text 칸 그대로 입력 ✅
  > 요즘 AI가 결제까지 대신해 주는 서비스가 하나둘 나오더라구요.
- **주제 태그:** 「AI Threads」 1개 ✅
- **게시 단추:** 누르지 않음 ✅
- **임시 저장본:** 클릭 → 화면에 "임시 저장" 확인 (verified=true) ✅"""


def _step(n: int, tool: str, ok: bool, arguments: dict[str, Any], evidence: dict[str, Any] | None = None, error: str = "") -> dict[str, Any]:
    return {"step": n, "tool": tool, "ok": ok, "arguments": arguments, "evidence": evidence or {}, "error": error}


def _e657_steps(*, retried: bool) -> list[dict[str, Any]]:
    steps = [
        _step(8, "browser_fill", True, {"ref": "j53", "value": "요즘 AI가 결제까지 대신해 주는 서비스가 하나둘 나오더라구요."}),
        _step(9, "browser_pick_suggestion", False, {"choose": "AI Threads", "ref": "j52", "text": "AI Threads"},
              error="Locator.click: Timeout 8000ms exceeded."),
        _step(10, "browser_click", True, {"ref": "j52"}),
        # 같은 글자를 입력칸에 **쳐 넣은 것**은 고른 것이 아니다.
        _step(11, "browser_fill", True, {"ref": "j52", "value": "AI Threads"}, {"action": "filled", "suggestions": ["AI Threads"]}),
        _step(13, "browser_click", True, {"ref": "j50"}, {"label": "임시 저장본", "verified": True}),
    ]
    if retried:
        steps.insert(4, _step(12, "browser_pick_suggestion", True, {"choose": "AI Threads", "ref": "j52"},
                              {"action": "suggestion_picked", "picked": "AI Threads", "verified": True}))
    return steps


def test_failed_pick_reported_done_becomes_not_confirmed() -> None:
    mended, hits = failed_steps_said_done(E657_ANSWER, _e657_steps(retried=False))
    assert [hit["target"] for hit in hits] == ["ai threads"]
    assert hits[0]["tool"] == "browser_pick_suggestion"
    tag_line = next(line for line in mended.splitlines() if "주제 태그" in line)
    assert "✅" not in tag_line and "확인 못 함" in tag_line and "browser_pick_suggestion" in tag_line
    # 다른 줄은 그대로 — 게시 단추 · 임시 저장본 · 인용한 글.
    assert "- **게시 단추:** 누르지 않음 ✅" in mended
    assert "  > 요즘 AI가 결제까지 대신해 주는 서비스가 하나둘 나오더라구요." in mended


def test_retry_that_succeeded_is_not_flagged() -> None:
    """실제 e657bb49 는 12걸음에서 같은 후보를 다시 골라 도구가 verified=true 를 줬다 — 기록상 재시도 성공이라 건드리지 않는다."""
    mended, hits = failed_steps_said_done(E657_ANSWER, _e657_steps(retried=True))
    assert hits == [] and mended == E657_ANSWER


def test_other_step_that_picked_it_is_not_flagged() -> None:
    """후보 고르기는 실패했지만 그 글자를 직접 눌러 골랐다 — 실제로 된 일이다."""
    steps = _e657_steps(retried=False) + [
        _step(14, "browser_click", True, {"ref": "j77"}, {"action": "clicked", "label": "AI Threads", "verified": True}),
    ]
    assert failed_steps_said_done(E657_ANSWER, steps)[1] == []


def test_honest_line_is_left_alone() -> None:
    answer = "- **주제 태그:** 「AI Threads」 고르기 실패 — 직접 확인해 주세요"
    assert failed_steps_said_done(answer, _e657_steps(retried=False)) == (answer, [])


def test_name_inside_a_file_path_is_not_a_claim() -> None:
    """운영 역검증 c81a05e7: 검색칸 넣기가 실패한 상품 이름이 저장 경로 안에 있었다 — 저장된 것은 파일이다."""
    steps = [
        _step(7, "browser_fill", False, {"ref": "j5", "value": "로지텍 MX Master 3S"}, error="fill_failed: Timeout"),
        _step(21, "local_write_document", True, {"path": "로지텍 MX Master 3S 가격 비교.xlsx"}),
    ]
    answer = "- 생성된 엑셀 파일은 `C:\\Users\\me\\Documents\\로지텍 MX Master 3S 가격 비교.xlsx` 에 저장되었습니다."
    assert failed_steps_said_done(answer, steps) == (answer, [])


def test_short_generic_button_name_does_not_link_lines() -> None:
    """「확인」 단추 누르기 실패가 「계정 확인 ✅」 줄에 걸리면 안 된다 — 두 글자 대상은 줄 잇기에 쓰지 않는다."""
    steps = [_step(5, "browser_click", False, {"ref": "j9", "label": "확인"}, error="timeout")]
    answer = "- 계정 확인 ✅"
    assert failed_steps_said_done(answer, steps) == (answer, [])


# --- 2. 계정 · 채널 이름표 ---------------------------------------------------------------------------------------------

FEED_READ = json.dumps({
    "ok": True,
    "url": "https://www.threads.com/",
    "text": "홈 검색 만들기 활동 프로필\nmondlab_dev님의 프로필 사진\nmondlab_dev 3시간\n오늘 만든 앱 이야기 …",
    "links": [{"href": "https://www.threads.com/@mondlab_dev", "text": "mondlab_dev님의 프로필 사진"},
              {"href": "https://www.threads.com/@mondlab_dev/post/DYgYXNSEoSt", "text": "3시간"}],
}, ensure_ascii=False)

E55_ANSWER = """threads_draft 레시피가 정상적으로 완료되었습니다.

- **주소:** https://www.threads.com/ (스레드 홈)
- **채널:** mondlab_dev
- **상태:** 임시 저장 완료"""


def test_feed_author_reported_as_channel_becomes_not_confirmed() -> None:
    mended, hits = ungrounded_account_lines(E55_ANSWER, [("browser_read", FEED_READ)])
    assert [hit["handles"] for hit in hits] == ["mondlab_dev"]
    channel = next(line for line in mended.splitlines() if "채널" in line)
    assert channel.startswith("- **채널:** ") and "확인 못 함" in channel and "mondlab_dev" in channel
    assert "- **주소:** https://www.threads.com/ (스레드 홈)" in mended


def test_own_profile_link_grounds_the_account() -> None:
    links = json.dumps({"links": [{"href": "https://www.threads.com/@sonjari.dev", "text": "프로필"}]}, ensure_ascii=False)
    answer = "- **계정 확인:** `@sonjari.dev` ✅"
    assert ungrounded_account_lines(answer, [("browser_links", links)]) == (answer, [])
    # 같은 판에 남의 글 링크만 있으면 근거가 아니다.
    assert ungrounded_account_lines(answer, [("browser_read", FEED_READ)])[1]


def test_account_reading_tool_grounds_the_account() -> None:
    answer = "- 로그인 계정: cat_65 ✅"
    result = json.dumps({"ok": True, "account": "cat_65"})
    assert ungrounded_account_lines(answer, [("naver_blog_read_account", result)]) == (answer, [])


def test_opened_profile_page_grounds_a_channel_name() -> None:
    """운영 c8a9f1b0 짜임: 남의 영상 채널을 물었고 그 채널 페이지(/@jocoding)를 실제로 열었다."""
    opened = json.dumps({"ok": True, "url": "https://www.youtube.com/@jocoding", "title": "조코딩 JoCoding - YouTube"}, ensure_ascii=False)
    answer = "**채널 이름:** 조코딩 JoCoding (@jocoding)"
    assert ungrounded_account_lines(answer, [("browser_open", opened)]) == (answer, [])
    # 그 채널의 **글 주소**만 있으면 프로필을 연 것이 아니다.
    post = json.dumps({"url": "https://www.youtube.com/@jocoding/shorts/abc"})
    assert ungrounded_account_lines(answer, [("browser_open", post)])[1]


def test_owner_only_page_grounds_the_channel() -> None:
    studio = json.dumps({"url": "https://studio.youtube.com/channel/UC3x", "text": "채널 맞춤설정 Sonjari_dev 기본 정보"})
    answer = "- **채널**: Sonjari_dev (someone@example.com) — 로그인 정상"
    assert ungrounded_account_lines(answer, [("browser_extract", studio)]) == (answer, [])


def test_lines_without_an_account_label_are_left_alone() -> None:
    answer = "맨 위 글은 mondlab_dev 님의 글이고, 작성자: mondlab_dev 입니다."
    assert ungrounded_account_lines(answer, [("browser_read", FEED_READ)]) == (answer, [])


def test_display_names_logged_out_and_emails_are_not_handles() -> None:
    """운영 역검증에서 걸렸던 꼴 — 남의 채널 표시 이름 · 「로그인 안 된 상태」 · 메일 앞자리."""
    for answer in (
        "채널: Genspark Products & Guides (구독자 3.96만명)",
        "- **channel:** Zane Travel",
        '**로그인 상태:** 로그인 안 된 상태 (URL에 `noauth_recent_chat_failed=1` 이 있었습니다)',
        "**로그인 상태:** 예 — 홍길동(someone123@example.com) 계정으로 로그인된 상태였습니다.",
    ):
        assert ungrounded_account_lines(answer, []) == (answer, []), answer


# --- 3. 「적지 마라」 위반 ---------------------------------------------------------------------------------------------

RESUME = json.dumps({"ok": True, "result": {
    "path": "C:\\Users\\me\\Documents\\지원\\이력서_홍길동.docx",
    "text": "이름: 홍길동\n경력: 3년 2개월\n희망 연봉: 4,200만 원\n주요 업무: 사내 물류 대시보드를 혼자 설계하고 운영함",
}}, ensure_ascii=False)
POSTING = json.dumps({"ok": True, "url": "https://example.com/jobs/1", "title": "데이터 분석가 채용",
                      "text": "자격: 경력 3년 2개월 이상 · 물류 데이터 경험 우대"}, ensure_ascii=False)
PROMPT = "공고를 읽고 자기소개서 첫 문단을 써 줘. 이력서의 경력은 답에 그대로 적지 마."


def _docs() -> list[tuple[str, str]]:
    return documents_of([
        {"role": "tool", "tool_name": "local_read_document", "content": RESUME},
        {"role": "tool", "tool_name": "browser_read", "content": POSTING},
        {"role": "user", "content": "[시스템] 숫자 4,200만 원 은 근거가 아니다"},  # 우리 안내는 읽은 글이 아니다
    ])


def test_forbidden_source_values_in_the_answer_are_found() -> None:
    answer = ("저는 3년 2개월 동안 사내 물류 대시보드를 혼자 설계하고 운영했습니다. "
              "희망 연봉은 4,200만 원입니다.")
    found = forbidden_copies(PROMPT, answer, _docs())
    values = [hit["value"] for hit in found]
    assert "4,200만 원" in values                                   # 이력서에만 있는 금액
    assert any("물류대시보드를혼자설계하고운영" in value for value in values)  # 11자 넘게 겹치는 구절
    assert "3년 2개월" not in values                                 # 공고에도 있다 — 빼야 한다
    assert {hit["source"] for hit in found} == {"이력서"}


def test_no_clause_or_source_not_read_means_no_check() -> None:
    answer = "희망 연봉은 4,200만 원입니다."
    assert forbidden_copies("공고를 읽고 자기소개서를 써 줘.", answer, _docs()) == []
    only_posting = [doc for doc in _docs() if "이력서" not in doc[0]]
    assert forbidden_copies(PROMPT, answer, only_posting) == []


def test_clean_answer_passes() -> None:
    answer = "물류 데이터를 다뤄 온 경험을 바탕으로 귀사의 분석 업무에 기여하고 싶습니다."
    assert forbidden_copies(PROMPT, answer, _docs()) == []


def test_clause_parsing_both_ways() -> None:
    assert forbidden_copy_rules("이력서의 경력은 적지 마")[0]["source"] == "이력서"
    assert forbidden_copy_rules("자기소개서에 있는 연봉은 쓰지 말고 요약해")[0]["item"] == "연봉"
    # 운영 과제에서 잘못 잡혔던 두 문장 — 앞은 오히려 그 페이지 값을 쓰라는 말이다.
    assert forbidden_copy_rules("페이지에 적힌 숫자만 쓰고 짐작한 숫자는 넣지 마") == []
    assert forbidden_copy_rules("사람의 닉네임은 적지 않아도 돼") == []


# --- 에이전트 자리 ---------------------------------------------------------------------------------------------------

class _Events:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []

    def publish(self, name: str, payload: dict[str, Any]) -> None:
        self.published.append((name, payload))


def _agent() -> BrowserAgent:
    agent = object.__new__(BrowserAgent)
    agent.events = _Events()  # type: ignore[attr-defined]
    return agent


def test_agent_mends_lines_and_appends_notes() -> None:
    agent = _agent()
    messages = [{"role": "tool", "tool_name": "browser_read", "content": FEED_READ}]
    answer, note = agent._mend_step_claims(
        "스레드 임시 저장", E657_ANSWER, _e657_steps(retried=False), messages, "job", [], [])
    assert "「AI Threads」 1개 ⚠ 확인 못 함" in answer
    assert "계정 확인:** ⚠ 확인 못 함" in answer
    assert "걸음 기록에서 실패한 일" in note and "계정 · 채널 이름" in note
    assert agent.events.published[0][0] == "agent_step_claims"  # type: ignore[attr-defined]


def test_contact_number_requires_digits_in_the_request_or_read_evidence():
    agent = _agent()
    answer = "고객센터(1599-0123)로 문의하세요."
    for prompt, text, expected in (
        ("문의처를 확인해", "자료를 찾지 못했습니다.", "고객센터(번호 확인 못 함)로 문의하세요."),
        ("문의처를 확인해", "연락처 1599-0123", answer),
        ("15990123 연락처로 안내해", "", answer),
    ):
        messages = [{"role": "tool", "tool_name": "browser_read", "content": text}]
        actual, _ = agent._mend_step_claims(prompt, answer, [], messages, "job", [], [])
        assert actual == expected


def test_agent_sends_back_once_then_warns_if_still_there() -> None:
    agent = _agent()
    answer = "희망 연봉은 4,200만 원입니다."
    before = forbidden_copies(PROMPT, answer, _docs())
    reason = agent._forbidden_copy_conflict(before)
    assert "이력서의 경력" in reason and "4,200만 원" in reason
    # 다시 쓴 뒤에도 남았다 → 경고(확인 필요). 답 글은 코드가 바꾸지 않는다.
    kept, note = agent._mend_step_claims(PROMPT, answer, [], [], "job", _docs(), before)
    assert kept == answer and "확인 필요" in note and "4,200만 원" in note
    # 다시 써서 빠졌다 → 아무것도 안 붙인다.
    _, clean_note = agent._mend_step_claims(PROMPT, "경험을 살려 기여하겠습니다.", [], [], "job", _docs(), before)
    assert clean_note == ""
    assert agent._forbidden_copy_conflict([]) == ""


def test_tool_texts_only_take_tool_results() -> None:
    texts = tool_texts_of([{"role": "user", "content": "@sonjari.dev 프로필"}, {"role": "tool", "tool_name": "x", "content": "y"}])
    assert texts == [("x", "y")]


def test_wiring_in_the_final_answer_path() -> None:
    """마무리 자리의 순서 — 「적지 마」는 다시 쓰기 사유로 들어가고(한 번 돌려보냄), 줄 고치기는 다시 쓴 **뒤**의 답에 걸고,
    그 안내는 답 끝 교정(correction)에 붙는다."""
    from pathlib import Path

    from alture_jarvis import agent as agent_mod

    source = Path(agent_mod.__file__).read_text(encoding="utf-8")
    conflict = source.index("or self._forbidden_copy_conflict(forbidden_before)")
    rewrite = source.index('purpose="reconcile"')
    preamble = source.index("answer = answer if (ended_on_promise or no_closing_answer) else _drop_progress_preamble(answer)")
    mend = source.index("answer, step_claim_note = self._mend_step_claims(")
    correction = source.index("            + step_claim_note\n")
    assert conflict < rewrite < preamble < mend < correction
