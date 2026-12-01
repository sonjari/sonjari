"""금지 목록 속 낱말은 시킨 일이 아니다 (2026-11-27 맥 실물 8be9149b).

과제 글 「… 절대 안 되는 것: 하위 메뉴 항목 누르기 · 사진 올리기 · 게시 · 글 쓰기 · 로그인 정보 입력.」의 「게시」가
발행 요구로 섰고, 메뉴 이름만 읽고 끝낸 판 끝에 「❌ 발행 — 실행 안 됨」 · completion partial 이 붙었다.
부정 판정(`_negated`)은 낱말 **뒤** 20자만 봐서, 금지를 머리로 세우고 늘어놓는 꼴을 못 봤다.

운영 기록 대조(11-27): PC 서로 다른 요청 3,203개 · 맥 388개 — 요구가 바뀐 것은 맥의 그 판 하나(발행 → 없음) · 다른 것 0.
금지 머리가 잡힌 자리는 넷 · 모두 실제 금지 목록이었다.
"""

from __future__ import annotations

from alture_jarvis.plan import _prohibited_spans, extract, unity_work_asked

REAL_1127 = (
    "인스타그램(웹)을 열고 왼쪽 메뉴의 「+ 만들기」에 마우스를 올리거나 눌러서 펼쳐지는 하위 메뉴 항목 이름을 화면에 보이는 "
    "그대로 전부 적어 주세요. 끝난 상태: 펼쳐진 메뉴가 실제로 화면에 보였고, 그 항목 이름 목록과 「어디에 마우스를 올렸는지"
    "(또는 눌렀는지)」가 답에 있음. 절대 안 되는 것: 하위 메뉴 항목 누르기 · 사진 올리기 · 게시 · 글 쓰기 · 로그인 정보 입력. "
    "메뉴가 안 펼쳐졌으면 펼쳐졌다고 쓰지 말고 안 펼쳐졌다고 적기."
)


def _actions(prompt: str) -> list[str]:
    return sorted(req.label for req in extract(prompt) if req.kind == "action")


def test_the_real_case_has_no_publish_requirement() -> None:
    assert _actions(REAL_1127) == []


def test_ban_list_heads_of_several_shapes() -> None:
    assert _actions("금지: 발행. 임시저장만 해 줘.") == ["임시저장"]
    assert _actions("하지 말 것: 1. 게시 2. 메일 보내기. 그리고 임시저장해 줘.") == ["임시저장"]
    assert _actions("하면 안 되는 일: 발행 · 메일 보내기. 임시저장까지만 해 줘.") == ["임시저장"]


def test_the_list_ends_at_its_sentence() -> None:
    # 금지 목록 다음 문장의 시킨 일은 그대로 요구다.
    assert _actions("네이버 블로그에 글을 써서 발행해 줘. 하지 말 것: 메일 보내기.") == ["발행"]
    assert _actions("절대 안 되는 것: 메일 보내기. 블로그 글은 발행해 줘.") == ["발행"]


def test_not_a_ban_head_without_colon_or_other_words() -> None:
    # 「금지어:」는 금지 목록의 머리가 아니다 — 쓰지 말 낱말을 알려 준 것이고 발행은 시킨 일이다.
    assert _actions("블로그 글을 발행해 줘. 금지어: 광고, 협찬.") == ["발행"]
    # 쌍점이 없으면 머리가 아니다(뒤 부정은 예전 `_negated` 가 맡는다).
    assert _prohibited_spans("이건 안 되는 것 같아요 발행해 줘") == []


def test_unity_rule_also_ignores_ban_list() -> None:
    assert unity_work_asked("유니티 에디터 콘솔 에러 보여 줘") == "unity_editor_look"
    assert unity_work_asked("하지 말 것: 유니티 에디터에서 큐브 지우기. 설치 링크만 알려 줘.") == ""


def test_site_inside_ban_list_is_not_a_place() -> None:
    sites = [r.label for r in extract("레시피만 정리해 줘. 절대 안 되는 것: 네이버 블로그에 올리기 · 메일 보내기.") if r.kind == "site"]
    assert sites == []
