"""판정 자가 틀려 일한 판이 「일부」가 되던 것 셋 (2026-12-09 판독 n=20 · 판 56cf6437).

운영 요청 3,758개(PC + 맥)에 옛 · 새를 나란히 대 봤다 — 계산 1건 · 산출물 9건 · 한 페이지 개수 11건이 바뀌었고 전부 진짜, 잘못 바뀐 것 0.
"""

from __future__ import annotations

import pytest

from alture_jarvis import plan as P

AIO = ("구글 검색 「AI 개요(AI Overview)」에 대해 웹에서 조사해 마크다운 문서 하나로 정리해 줘. 항목 네 가지: "
       "1) 검색어 중 AI 개요가 뜨는 비율(조사 기관 수치 · 한국어 검색 자료가 있으면 같이) 2) 읽어 오는 방법. 항목마다 출처 주소를 붙여라.")


def test_a_rate_named_after_a_sentence_end_is_not_a_computation() -> None:
    """「정리해 줘. … 비율(조사 기관 수치)」 — 마침표 너머의 「정리해」와 「비율」은 짝이 아니다."""
    assert P.wants_a_computation(AIO) is False


@pytest.mark.parametrize("prompt", [
    "수강료가 30만원이었다. 3월에 10% 올렸고, 9월에 15% 할인 행사를 했다. 최종 수강료는 얼마인가? 숫자만 답해라.",
    "강사 A는 6시간, B는 9시간이 걸린다. 같이 하면 효율이 10% 떨어진다. 몇 시간이 걸리는가? 숫자만 답해라.",
    "두 도시 인구 비율을 계산해 줘",
])
def test_word_problems_still_ask_for_a_computation(prompt: str) -> None:
    """셈 문제는 조건이 앞 문장 · 묻는 말이 뒤 문장이다 — 문장 끝만 막았을 때 이 둘이 빠졌다(역검증)."""
    assert P.wants_a_computation(prompt) is True


@pytest.mark.parametrize("prompt", [
    AIO,
    "dev.to 사이트를 조사해 .md 파일 하나로 정리해라",
    "AI 에이전트 다섯 곳의 공식 페이지를 직접 열어 읽고 엑셀 파일 하나로 비교해 줘",
    "공식 문서에서 직접 확인해서 표가 있는 마크다운 문서 하나로 정리해 주세요.",
])
def test_one_copy_word_between_format_and_ro_still_asks_for_a_file(prompt: str) -> None:
    assert P.wants_an_artifact(prompt) is True


@pytest.mark.parametrize("prompt", ["이 문서를 정리해줘", "문서 세 개를 읽고 요약해 줘"])
def test_reading_a_document_is_not_making_one(prompt: str) -> None:
    assert P.wants_an_artifact(prompt) is False


def _labels(prompt: str) -> list[str]:
    return [req.label for req in P._requirement_candidates(prompt)]


@pytest.mark.parametrize("prompt", [
    "영어 위키백과에서 「Linux kernel」 문서를 열어 정보 상자의 값 3개를 이름과 함께 답 본문에 표로 적어 줘",
    "위키백과에서 「대한민국의 국립공원」 문서를 열어 읽고, 국립공원 5곳의 이름과 지정 연도를 표로 정리해 줘.",
])
def test_values_from_one_named_page_are_not_pages_to_open(prompt: str) -> None:
    assert not [label for label in _labels(prompt) if "직접 열어 읽기" in label]


def test_count_followed_by_open_is_still_pages_to_open() -> None:
    labels = _labels("위키백과에서 「대한민국의 국립공원」 문서를 열고, 거기 링크된 국립공원 글 3개를 열어 읽고 지정 연도를 정리해 줘")
    assert any("3개 이상" in label for label in labels)
