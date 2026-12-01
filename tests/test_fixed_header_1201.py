import pytest

from test_browser_popup_budget_1201 import chromium, session  # noqa: F401

PAGE = """<header style="position:fixed;top:0;left:0;right:0;z-index:10">
<form onsubmit="document.title='searched';return false"><input id=q type=search name=q data-jarvis-ref=j1 value="mouse"></form>
<div style="position:absolute;z-index:5"><a href="#r" data-jarvis-ref=j2 onclick="document.title='suggest'">로지텍 MX Master 3S</a></div>
</header><main style="margin-top:200px">body</main>"""

def test_enter_in_fixed_header_search(session):
    worker, page, _ = session
    page.set_content(PAGE)
    r = worker._press(page, {"ref": "j1", "key": "Enter"})
    print("ENTER", r)
    assert page.title() == "searched"

def test_click_autocomplete_in_fixed_header(session):
    worker, page, _ = session
    page.set_content(PAGE)
    r = worker._click(page, {"ref": "j2"})
    print("CLICK", r)
    assert page.title() == "suggest"


@pytest.mark.parametrize("action", ["click", "press", "click_at"])
@pytest.mark.parametrize("layer,label,accessible,allowed", [
    ("<div role=dialog>", "상세 보기", "상세 보기", True),
    ("<div role=dialog>", "", "다음", True),
    ("<div role=dialog>", "", "Allow", False),
    ("<div role=dialog>", "구독 관리", "구독 관리", True),
    ("<dialog open>이미 구독 중입니다.", "확인", "확인", True),
    ("<dialog open>알림을 허용하시겠습니까?", "확인", "확인", False),
    ("<div role=alertdialog>", "알림 받기", "알림 받기", False),
    ("<div aria-modal=true>", "다음", "Allow", False),
    ("<header style='position:fixed;top:0;width:100%;height:60px'>", "구독", "구독", True),
    ("<div style='position:fixed;inset:0;background:white'>", "Autoriser", "Autoriser", False),
], ids=["task-dialog", "named-icon", "permission-icon", "manage", "status", "request", "permission", "conflict", "ordinary-header", "backdrop"])
def test_selected_control(session, action, layer, label, accessible, allowed):
    worker, page, _ = session
    worker.config.browser_read_only = False
    page.set_content(f"""{layer}<button style="min-width:48px;min-height:30px" type=button data-jarvis-ref=j1 aria-label="{accessible}"
        onclick="document.title='clicked'">{label}</button>""")
    if action == "click_at":
        box = page.locator("button").bounding_box()
        result = worker._click_at(page, {"x": int(box["x"] + 3), "y": int(box["y"] + 3)})
    elif action == "press":
        result = worker._press(page, {"ref": "j1", "key": "Enter"})
    else:
        result = worker._click(page, {"ref": "j1"})
    assert (page.title() == "clicked") == allowed
    if not allowed:
        assert result["popup_choice"] is False and result["instruction"]
