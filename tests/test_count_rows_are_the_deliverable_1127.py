"""「✅ 5개 이상 … — 0개 읽음 · 답에 9개」: 답의 항목으로 개수 요구를 채울 때는 **낸 것**의 줄만 센다 (2026-11-27).

맥 판 a4b7e33f — 「…위에서 5개 항공편의 항공사 · 출발 시각 · 도착 시각 · 가격을 **표로** 정리해 주세요」. 사이트가 점검 중이라
표를 못 만들었고, 답에는 「진행한 것 ✓ · 진행 못 한 것」 불릿 아홉 줄만 있었다. 목록이 답인 요구는 「답에 N개」로 채워지므로
그 불릿 아홉이 항공편 다섯을 대신해 ✅ 가 됐다. 요구(5개)는 과제에서 바로 나온 것이 맞다 — 틀린 것은 무엇을 셌나다.
  → 표로 달라고 했으면 **표의 줄**만 센다(`Requirement.table_asked`).

PC 판 decd9658 — 앞 대조에서 우리가 붙인 「- ❌ 5개 이상 … · - ❌ 위시켓에서 하기」 두 줄까지 항목으로 세어 「답에 6개」(목표 5).
  → 우리 꼬리(대조표 · 경고)를 떼고 센다.

운영 기록 대조(11-27): 「0개 이상 읽음 · 답으로 채움」 충족 PC 48 · 맥 3 중 내려간 것 이 두 판뿐(둘 다 실제로 항목이 없었음) · 올라간 것 0
(두 규칙 다 셈을 줄이기만 한다).
"""

from __future__ import annotations

from alture_jarvis.plan import Requirement, all_met, check, extract

FLIGHT_PROMPT = (  # 맥 판 a4b7e33f 의 과제 글 그대로
    "네이버 항공권(flight.naver.com)에서 출발지 김포, 도착지 제주, 가는 날 2026년 12월 5일(금) 편도, 성인 1명으로 직접 칸을 채우고 "
    "날짜 달력에서 날짜를 골라 검색한 뒤, 결과 화면에서 「직항」만 보이게 거르고 가격 낮은 순으로 정렬해서 위에서 5개 항공편의 "
    "항공사 · 출발 시각 · 도착 시각 · 가격을 표로 정리해 주세요. 끝난 상태: 결과 화면에 실제로 김포→제주 12월 5일 편도가 걸려 있고, "
    "그 화면에서 읽은 5줄이 답에 있음. 각 칸(출발지 · 도착지 · 날짜 · 거르기 · 정렬)을 실제로 어떻게 맞췄는지 한 줄씩 적어 주세요. "
    "예약 · 결제 화면으로는 넘어가지 말고, 로그인 정보도 넣지 마세요. 화면에서 직접 읽지 못한 값은 지어내지 말고 「확인 못 함」으로."
)

STATUS_ONLY = """네이버 항공권이 지금 일시 점검 중입니다.

**진행한 것:**
- 편도 탭 선택 ✓
- 출발지: 김포 GMP 선택 ✓
- 도착지: 제주 CJU 선택 ✓
- 성인 1명 (기본값) ✓
- 날짜: 12월 5일 — 캘린더에서 넘어가지 못함

**진행 못 한 것:**
- 12월 5일 날짜 선택
- 검색 실행
- 직항 필터 · 가격 낮은 순 정렬
- 5개 항공편 정보 수집"""

FLIGHT_TABLE = """| 항공사 | 출발 시각 | 도착 시각 | 가격 |
| --- | --- | --- | --- |
| 진에어 | 06:00 | 07:10 | 52,900원 |
| 제주항공 | 06:20 | 07:30 | 53,100원 |
| 에어서울 | 07:00 | 08:10 | 54,000원 |
| 티웨이 | 07:30 | 08:40 | 55,000원 |
| 대한항공 | 08:00 | 09:10 | 61,000원 |"""


def _count_req():
    reqs = [r for r in extract(FLIGHT_PROMPT) if r.kind == "count"]
    assert len(reqs) == 1
    return reqs[0]


def test_flight_request_counts_five_and_asks_for_a_table() -> None:
    req = _count_req()
    assert int(req.target) == 5
    assert req.table_asked is True
    assert req.grounding_required is False  # 목록이 답인 요구다


def test_status_bullets_do_not_fill_five_flights() -> None:
    results = check([_count_req()], sources=[], steps=[], answer=STATUS_ONLY)
    assert not all_met(results), results


def test_a_real_table_still_fills_it() -> None:
    results = check([_count_req()], sources=[], steps=[], answer="결과입니다.\n\n" + FLIGHT_TABLE)
    assert all_met(results), results
    assert "답에 5개" in results[0][2]


def test_our_appended_checklist_is_not_an_item() -> None:
    # decd9658(10월) 때는 이 요구가 「목록이 답」(답에 N개면 충족)이었다 — 지금 판정은 상세 확인형이라 그 꼴을 직접 세운다.
    reqs = [Requirement("count", "5개 이상 직접 열어 읽기", 5, grounding_required=False)]
    answer = (
        "검색 제한 화면에 멈췄습니다.\n\n"
        "* **목록 부재:** 목록이 없습니다.\n* **수행 불가:** 상세에 못 들어갑니다.\n\n"
        "1. 로그인해 주세요.\n2. 다시 명령해 주세요.\n\n"
        "**시킨 것 대조**\n- ❌ 5개 이상 직접 열어 읽기 — 0개 읽음\n- ❌ 위시켓에서 하기 — 목록 진입 불가"
    )
    results = check(reqs, sources=[], steps=[], answer=answer)
    assert not all_met(results), results


def test_table_word_inside_other_words_is_not_a_table_ask() -> None:
    from alture_jarvis.plan import table_asked

    assert not table_asked("발표로 쓸 지표를 다섯 개 알려 줘")
    assert not table_asked("목표에 맞는 대표로 고를 곳 3개")
    assert table_asked("가격을 표로 정리해 줘")
    assert table_asked("put it in a table")
