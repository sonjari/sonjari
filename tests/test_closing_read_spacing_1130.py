"""마무리 읽기는 요청의 낱말을 띄어쓰기와 상관없이 알아본다 (11-30 큐넷 원기록 재생 · 클로드 깨기).

요청 「…시험 일정을…」에서 모델이 「시험일정」으로 찾으면, 글자 그대로 대조하던 옛 코드는 다른 낱말로 보고 거절했다.
"""
from alture_jarvis.closing_read import closing_read

REQUEST = "큐넷에서 2026년 정보처리기사 시험 일정을 회차별로 원서접수, 필기시험, 합격 발표 날짜까지 엑셀로 정리해 줘"
STEPS = [{"step": 1, "tool": "browser_open", "ok": True, "evidence": {"url": "https://www.q-net.or.kr/man001.do"}}]


def test_spacing_variant_of_a_requested_word_is_allowed():
    found = closing_read(REQUEST, "browser_find", {"query": "시험일정"}, STEPS)
    assert found and found["subject"] == "시험일정"


def test_word_not_in_the_request_is_still_refused():
    assert closing_read(REQUEST, "browser_find", {"query": "연간"}, STEPS) is None
