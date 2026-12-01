"""한국어 자백을 동사 목록이 아니라 모양 + 「못 한 이가 말한 이 자신인가」로 (2026-12-01 · 판 52136852).

「여수 웅천 CGV 를 찾았지만, 극장 상세 페이지로 이동하지 못했습니다 … 죄송합니다」가 complete 로 나갔다.
같은 과제의 판 9309d8d8(「확인하지 못했습니다」)은 partial — 가른 것은 동사 하나였다(`_ADMITS_NOT_DONE` 목록에 「이동」이 없다).
운영 complete 2,653판에 대 봄: 새로 걸리는 판 22 — 모두 실제로 덜 끝난 판(헛걸림 0). 아래 「걸리면 안 되는 것」은
모양만 볼 때 실제로 걸렸던 운영 답들의 꼴이다.
"""
from __future__ import annotations

import inspect

import pytest

from alture_jarvis import agent
from alture_jarvis.answer_gate import _ADMITS_NOT_DONE, admits_not_done_by_shape

# 운영 판 52136852 의 답 원문 그대로.
REAL_52136852 = """여수 웅천 CGV를 찾았지만, 극장 상세 페이지로 이동하지 못했습니다. 화면에서 극장 이름을 직접 눌러 주시면 상영시간표로 이동할 수 있습니다.

**지금까지 한 일:**
1. CGV 홈페이지에 접속
2. 상영관 찾기 메뉴로 이동
3. "여수" 검색으로 **여수 웅천 CGV** (전라남도 여수시 웅천로 19-35 2층~8층)를 발견
4. 극장 버튼을 클릭했으나 상세 페이지로 이동하지 않음

**사용자께서 해 주실 일:**
- 현재 화면에서 **여수 웅천 CGV** 극장 이름을 직접 눌러 주시면 상영시간표 페이지로 이동됩니다.
- 또는 CGV 앱/웹에서 직접 여수 웅천 CGV 상영시간표를 확인해 주시면 12월 5일(토) 편성표를 바로 알려드릴 수 있습니다.

죄송합니다. 자동화로 극장 상세 페이지로 이동하지 못했습니다."""


def test_the_real_cgv_answer_is_an_admission() -> None:
    assert not _ADMITS_NOT_DONE.search(REAL_52136852), "원인 기록: 동사 목록만으로는 이 답을 못 잡았다"
    assert admits_not_done_by_shape(REAL_52136852)


@pytest.mark.parametrize("text", [
    "극장 상세 페이지로 이동하지 못했습니다.",
    "11번가는 아직 검색하지 못했습니다.",
    "11번가는 네이버 쇼핑을 통해 검색은 가능했으나 실제 사이트로 직접 접근할 수 없었습니다.",
    "세 번째 프로젝트는 상세 페이지를 열어 내용을 읽는 단계까지 진행하지 못하여 예산 정보를 가져오지 못했습니다.",
    "죄송합니다. 원하는 작업을 완수하지 못했습니다.",
    "**러시아산 프로젝트는 아직 조사하지 못했습니다.** 필요하시면 추가로 조사해 드리겠습니다.",
    "제가 요청하신 경로에 직접 덮어쓰지 못했습니다.",
])
def test_admissions_outside_the_verb_list(text: str) -> None:
    assert admits_not_done_by_shape(text), text


@pytest.mark.parametrize("text", [
    # 조언 · 정상 보고
    "못 찾으시면 공식 페이지를 확인하세요.",
    "품절된 상품은 빼고 정리했습니다.",
    "상영시간표 세 곳을 모두 열어 정리했습니다.",
    # 조건 · 관형 · 인용 · 물음
    "로그인하지 못했다면 다시 시도해 주세요.",
    "이동하지 못했으면 극장 이름을 눌러 주세요.",
    "공개 테스트 test_stable 은 수정 전엔 통과하지 못했을 순서 보존 케이스인데, 수정 후 통과",
    "이들은 L4 이상의 완전 자율성에는 도달하지 못했다는 평가를 받습니다.",
    # 다른 임자말 — 코드 판의 버그 설명 · 원문 사정
    "pager.py — `page_count`가 정수 나눗셈만 써서 나머지를 초과 페이지로 세지 못했다.",
    "테스트의 mock이 실제 파일을 바꾸지 못했습니다. 직접 super 호출로 바꿨습니다.",
    "세 건 급여가 모두 \"면접 후 결정\"이라 급여는 표기하지 못했습니다.",
    # 다른 길로 해냄 · 앞선 시도
    "창이 최소화 상태라 UIA로 건드릴 수 없었습니다. 그래서 엑셀 창 조작 대신 파일 자체를 직접 만들어 값을 넣었습니다.",
    "전체 시험은 처음 두 번 300초 한도에 걸려 완주하지 못했고, 실패 3개를 찾아 고친 뒤 0 실패로 통과했다.",
    # 괄호 속 덧말
    "파일을 읽었습니다. (참고: 파일 검색은 끝까지 훑지 못했습니다 — 같은 이름의 파일은 이 하나뿐이었습니다.)",
])
def test_not_admissions(text: str) -> None:
    assert not admits_not_done_by_shape(text), text


def test_agent_reads_the_shape_from_the_models_own_words() -> None:
    source = inspect.getsource(agent)
    assert "admits_not_done_by_shape(own_words)" in source
    assert "admits_not_done_by_shape(answer)" not in source


@pytest.mark.parametrize("text", [
    "광고 창은 닫지 못했지만 표는 다 채웠습니다.",
    "옆 창으로 이동할 수 없었지만 표는 다 채웠습니다.",
    "사용자 말씀입니다. “로그인하지 못했습니다.”",
    "안내문에 「상세 페이지로 이동할 수 없었습니다」라고 적혀 있습니다.",
    '기록에는 "접근할 수 없었습니다"라고 적혀 있습니다.',
    "기록에는 '이동하지 못했습니다'라고 적혀 있습니다.",
])
def test_side_failures_and_quotes_do_not_report_a_shortfall(text: str) -> None:
    assert not admits_not_done_by_shape(text)


def test_the_unquoted_unfinished_task_still_counts() -> None:
    assert admits_not_done_by_shape('“이동하지 못했습니다.”를 읽었습니다. 요청한 파일은 열 수 없었습니다.')
    assert admits_not_done_by_shape("광고 창은 닫지 못했지만 요청한 표에도 접근할 수 없었습니다.")


@pytest.mark.parametrize(("text", "expected"), [
    ("기록에는 “확인하지 못했습니다.”라고 적혀 있습니다.", False),
    ("광고 창을 열 수 없었지만 요청한 표는 완성했습니다.", False),
    ("참고 창은 열지 못했지만 요청한 표도 저장하지 못했습니다.", True),
])
def test_known_verbs_respect_the_same_exclusions(text: str, expected: bool) -> None:
    from alture_jarvis import answer_gate

    assert answer_gate.admits_not_done_by_verb(text) is expected


@pytest.mark.xfail(strict=True, reason="뉴스의 주제어와 실제 미완료 대상은 같은 은/는 형태를 쓴다.")
def test_news_about_the_team_is_not_a_personal_admission() -> None:
    assert not admits_not_done_by_shape("그 팀은 결승에 진출하지 못했습니다.")
