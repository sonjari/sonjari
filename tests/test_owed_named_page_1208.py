"""요청에 이름이 있는 한글 주소 페이지는 「파일 만들 차례」에도 연다 (2026-12-08 맥 판 4bf4aada).

「부산광역시와 대구광역시의 인구」 — 부산을 읽은 뒤 쓸 차례가 걸려 `ko.wikipedia.org/wiki/%EB%8C%80…`(대구광역시) 열기가 7번 막혔고
엑셀을 못 만들었다. 주소 끝 이름을 풀지 않고 요청 글과 맞대서 한글 주소는 늘 「안 댔다」였다.
역검증: PC 막힌 열기 155번 중 새로 통과 0 · 맥 58번 중 3번(전부 이 대구 페이지) — 헛통과 0.
"""
from alture_jarvis.plan_nudges import _page_named_in

_ASK = "한국어 위키백과에서 부산광역시와 대구광역시의 인구를 찾아 엑셀 파일 하나로 정리해 줘(도시 · 인구 · 기준 시점 · 출처 주소)."


def test_encoded_korean_page_name_counts_as_named() -> None:
    assert _page_named_in(_ASK, "https://ko.wikipedia.org/wiki/%EB%8C%80%EA%B5%AC%EA%B4%91%EC%97%AD%EC%8B%9C")


def test_a_page_the_request_never_named_still_does_not() -> None:
    assert not _page_named_in(_ASK, "https://ko.wikipedia.org/wiki/%EC%9D%B8%EC%B2%9C%EA%B4%91%EC%97%AD%EC%8B%9C")  # 인천
    assert not _page_named_in(_ASK, "https://ko.wikipedia.org/wiki/%EC%9D%B8%EA%B5%AC")  # 「인구」 — 네 글자 미만


def test_wiki_underscores_are_spaces() -> None:
    assert _page_named_in("Read the Mind2Web paper page and the New York City article",
                          "https://en.wikipedia.org/wiki/New_York_City")
