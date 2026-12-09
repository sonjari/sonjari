import pytest

from alture_jarvis.stuck_hands import _unkeepable_notice


RESEARCH = "이 사이트에서 물품 3개의 이름과 가격을 조사해서 CSV 파일로 정리해줘."


@pytest.mark.parametrize("code", ["browser_popup_blocking", "browser_click_intercepted_inside_dialog"])
def test_blocked_research_click_suggests_reading_without_claiming_success(code):
    observation = {"tool": "browser_click", "ok": False, "error": code + ":공지",
                   "result": {"instruction": "이전 안내", "repeat_count": 2}}
    result = _unkeepable_notice(observation, RESEARCH)
    assert result["ok"] is False and result["error"] == observation["error"]
    assert "browser_extract(table=0)" in result["result"]["instruction"]
    assert ("browser_open_result" in result["result"]["instruction"]) == (code == "browser_popup_blocking")
    assert "이전 안내" in result["result"]["instruction"]
    assert observation["result"] == {"instruction": "이전 안내", "repeat_count": 2}


@pytest.mark.parametrize(("tool", "ok", "error", "ask"), [
    ("browser_click", True, "browser_popup_blocking:x", RESEARCH),
    ("browser_click", False, "approval_required:browser_popup_blocking:x", RESEARCH),
    ("browser_click", False, "browser_popup_blocking:로그인이 필요합니다", RESEARCH),
    ("browser_click", False, "browser_popup_blocking:captcha_required", RESEARCH),
    ("browser_click", False, "browser_popup_blocking:x", "비상 연락처를 입력하고 저장해줘."),
    ("browser_click", False, "browser_popup_blocking:x", "상품을 조사한 뒤 주문을 제출해줘."),
    ("browser_click", False, "browser_popup_blocking:x", "조사하지 말고 창의 닫기 버튼만 눌러줘."),
    ("browser_click", False, "browser_popup_blocking:x", "상품 3개를 확인해서 하나를 장바구니에 담아줘."),
    ("browser_click", False, "invalid_element_ref", RESEARCH),
    ("browser_read", False, "browser_popup_blocking:x", RESEARCH),
])
def test_other_actions_and_errors_keep_their_normal_recovery(tool, ok, error, ask):
    observation = {"tool": tool, "ok": ok, "error": error}
    assert _unkeepable_notice(observation, ask) is observation


def test_existing_next_action_is_kept():
    observation = {"tool": "browser_click", "ok": False, "error": "browser_popup_blocking:x",
                   "result": {"next_tool": "browser_wait"}}
    assert _unkeepable_notice(observation, RESEARCH) is observation
