"""needs 판정 — 값 자리에 「없다는 말」만 있으면 채움(met=True)이 아니다 (2026-11-28 job 598069a2 · b9ab24ef).

양방향: 거짓 채움(한국어 · 영어 · 표 · 굵은 줄 · 제목 아래)은 True 가 아니고, 진짜 값(값 + 괄호 단서 · 「없음」이 답인 것)은 True 다.
"""
from __future__ import annotations

import pytest

from alture_jarvis.outbound import check_needs

#: 실제 운영 판(598069a2)의 꼴 — 느슨하게 맞는 제목 「관세 · 부가세」 아래 첫 줄이 다른 항목의 「확인 못 함」.
REAL_BOLD_SECTION = """정리합니다.

## ① 관세 · 부가세 (관세청 기준)

**면제 한도:** 확인 못 함

관세청 페이지에 수치가 없었습니다.

**관세율:** 확인 못 함

**부가세율:** 확인 못 함

## ② 소니 코리아 국내 보증

**국내 보증:** 확인 못 함

사이트에 도달하지 못했습니다.

## ③ GTA6 공식 출시일 · 기종

**GTA6 출시일:** 확인 못 함
"""

#: 실제 운영 판(b9ab24ef)의 꼴 — 표에 「못 찾음」, 아래 글머리표에는 까닭 글(없다는 말 낱말이 안 든 문장).
REAL_TABLE_REASON = """| 항목 | 값 | 읽은 주소 |
|---|---|---|
| **아마존 가격** | 못 찾음 (재고 없음) | https://example.com/a |
| **환율** | 못 찾음 (아마존 달러 값이 없어 환산 불필요) | — |

### 하지 못한 것
- **환율**: 아마존 달러 가격이 없어 환산할 값이 없었습니다.
"""


def _met(needs, answer):
    return {item["label"]: item["met"] for item in check_needs(needs, answer)}


def test_real_bold_section_is_not_filled():
    needs = ["면제 한도", "관세율", "부가세율", "국내 보증", "GTA6 출시일"]
    got = check_needs(needs, REAL_BOLD_SECTION)
    assert [item["met"] for item in got] == [None] * 5
    assert all(item.get("negative") for item in got)


def test_real_table_with_reason_bullet_is_not_filled():
    got = check_needs(["아마존 가격", "환율"], REAL_TABLE_REASON)
    assert [item["met"] for item in got] == [None, None]


@pytest.mark.parametrize("line", [
    "관세율: 확인 못 함",
    "관세율: 확인하지 못했습니다",
    "관세율: 못 찾음(공식 페이지 불필요)",
    "관세율: 확인 불가",
    "관세율: 정보 없음",
    "관세율: 알 수 없음",
    "관세율: 찾지 못했습니다.",
    "관세율: 모름",
    "관세율: N/A",
    "관세율: unknown",
    "관세율: Not found",
    "관세율: could not verify",
    "- 관세율: 확인 불가 (원문 열람 실패)",
])
def test_key_value_not_found_is_not_true(line):
    assert _met(["관세율"], f"요약입니다.\n{line}\n")["관세율"] is not True


@pytest.mark.parametrize("cell", ["못 찾음", "확인 못 함", "정보 없음", "알 수 없음", "N/A", "not found", "unable to verify"])
def test_table_not_found_is_not_true(cell):
    answer = f"| 항목 | 값 |\n|---|---|\n| 관세율 | {cell} |\n"
    assert _met(["관세율"], answer)["관세율"] is not True


def test_heading_with_not_found_under_it():
    assert _met(["관세율"], "### 관세율\n확인 불가\n")["관세율"] is not True


@pytest.mark.parametrize("line", [
    "가격: 689,000원(확인 못 한 할인 제외)",
    "가격: 689,000원 (재고 확인 불가)",
    "보증: 없음(해외 구매품은 국내 보증 불가)",
    "관세율: 8%",
    "환율: 1 USD = 1,380원",
    "Price: $499 (could not verify shipping)",
])
def test_real_values_stay_true(line):
    label = line.split(":")[0].lstrip("- ")
    assert _met([label], f"정리.\n{line}\n")[label] is True


def test_real_table_value_with_parenthetical_caveat_is_true():
    answer = "| 항목 | 값 |\n|---|---|\n| 가격 | 689,000원 (확인 못 한 할인 제외) |\n"
    assert _met(["가격"], answer)["가격"] is True


def test_loose_heading_with_real_content_is_still_true():
    # 느슨한 제목 아래 진짜 내용 — 이름 붙은 「없다는 말」 줄이 없으면 그대로 채움.
    answer = "## ① 관세 · 부가세\n\n관세율은 8%이고 부가세는 10%입니다.\n"
    assert _met(["관세율"], answer)["관세율"] is True


def test_mixed_one_missing_one_found():
    answer = "**관세율:** 8%\n\n**부가세율:** 확인 못 함\n"
    got = _met(["관세율", "부가세율"], answer)
    assert got["관세율"] is True and got["부가세율"] is not True
