"""라우터의 자기 진단 판별도 「하지 말 것 · 절대 안 되는 것」 목록을 빼고 읽는다(11-28 · r/LLMDevs 댓글 · 대표 「빼라」).
계획 단계는 9f978e01 에서 이미 뺐다 — 같은 함수(plan._without_prohibition_lists)를 쓴다."""
from __future__ import annotations

from alture_jarvis.runtime import _asks_about_own_health


def test_ban_list_words_do_not_make_a_health_question():
    p = "쿠팡 · 네이버 · 11번가에서 스위치 2 가격을 비교해 엑셀로 저장해 줘. 절대 안 되는 것: 네가 결제하는 것, 장바구니 담기, 게시."
    assert not _asks_about_own_health(p)


def test_dont_list_head_also_masked():
    p = "블로그 초안 써 줘. 하지 말 것: 너 마음대로 발행 안 되고 댓글도 안 됨."
    assert not _asks_about_own_health(p)


def test_real_health_question_still_caught():
    assert _asks_about_own_health("너 왜 안 돼? 상태 좀 봐 줘")
    assert _asks_about_own_health("네 상태 점검해 줘")


def test_health_question_before_ban_list_still_caught():
    assert _asks_about_own_health("너 고장났어? 확인해 줘. 절대 하지 말 것: 파일 삭제")
