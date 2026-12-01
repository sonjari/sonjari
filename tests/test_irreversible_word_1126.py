"""누르기 안전장치 판정 (2026-11-26 대표 허락) — 메뉴 · 목록 이름은 풀고, 되돌릴 수 없는 단추는 그대로 막는다.

운영 기록(jarvis.db)의 막힌 이름 39가지를 옛 · 새로 대 봤다: 새로 풀린 19가지는 전부 메일 · 게시판 · 드라이브 목록 줄 · 새로 막힌 것 0.
"""

from __future__ import annotations

import pytest

from alture_jarvis.browser import _IRREVERSIBLE_ACTION, irreversible_word

MUST_BLOCK = [
    "결제하기", "결제", "구매하기", "바로 구매", "주문하기", "삭제", "모두 삭제", "탈퇴", "해지하기", "환불 요청", "발행",
    "게시", "공유하기", "업로드", "파일 업로드", "동영상 업로드", "송금", "이체하기", "출금", "설치",
    "지금 결제 진행",                    # 낱말이 가운데 있어도(실험대 규칙의 구멍)
    "₩39,000\n결제하기",                 # 둘째 줄이 단추(첫 줄만 보면 놓친다)
    "39,000원\n바로구매",
    "게시물 쓰기\n팔로워와 1촌을 맺을 콘텐츠 공유하기",  # 설명 줄도 30자 이하면 막는다 — 링크드인은 다른 길로
    "지금 바로 결제하고 무료배송까지 한 번에 받아 보세요 오늘만",  # 긴 줄이어도 동사꼴
    "이 게시물을 정말로 삭제하시겠습니까 되돌릴 수 없습니다 확인",
    "Buy now", "Delete", "Publish", "Share", "Checkout", "Pay", "Unsubscribe",
]
MUST_PASS = [
    "게시물", "게시판", "새 게시물", "게시물 쓰기", "주문 내역", "구매내역", "결제 내역 보기",
    "다음", "만들기", "저장", "임시 저장", "새로운 스레드", "주민등록등본(초본)", "AI 레이블",
    "[로보메타핏] 가람 - 오늘 수업 이야기 - 안녕하세요 로보메타핏입니다. 가람 학생의 학습 보고서를 공유드립니다.",
    "AI 올라운더(기획,개발,마케팅) 창업가육성과정 8기 모집 새로운게시글",
    "받은편지함 [토스페이먼츠] 신규 입점 안내 - 2026-05-31 1개월 단위 정기결제. 네, 올렸습니다.",
]


@pytest.mark.parametrize("name", MUST_BLOCK)
def test_irreversible_buttons_stay_blocked(name: str) -> None:
    assert irreversible_word(name), name


@pytest.mark.parametrize("name", MUST_PASS)
def test_menus_and_list_rows_are_not_irreversible(name: str) -> None:
    assert irreversible_word(name) == "", name


def test_nothing_the_old_rule_let_through_is_blocked_by_accident_and_english_is_unchanged() -> None:
    for name in MUST_PASS + ["Best Buy | Official", "border", "Shared drive"]:
        if not _IRREVERSIBLE_ACTION.search(name):
            assert irreversible_word(name) == "", name
    for name in ["Best Buy | Official", "Shared drive", "reorder"]:
        assert bool(irreversible_word(name)) == bool(_IRREVERSIBLE_ACTION.search(name)), "영어는 예전 그대로"
