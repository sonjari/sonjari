"""칸을 채운 뒤 이름 없는 단추는 승인 길로 (2026-11-26 밤 사고).

실험대가 스레드 답글 칸에 시험 글을 채운 뒤 글자 없는 화살표 아이콘(제출 단추)을 「칸 닫기」로 보고 눌러
답글이 실제로 올라갔다. 손자리 본체의 클릭도 이름으로만 판정해 같은 구멍이 있었다. 막혀야 할 것 · 막히면 안 될 것을 둘 다 본다.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig

PAGE = """<html><head><title>답글</title></head><body>
<div id="box" data-jarvis-ref="j1" contenteditable="true" aria-label="답글 입력"></div>
<div id="send" data-jarvis-ref="j2" role="button" tabindex="0" onclick="document.title='SENT'"><svg width="20" height="20"><path d="M0 0L20 10L0 20z"/></svg></div>
<div id="cancel" data-jarvis-ref="j3" role="button" tabindex="0" onclick="document.title='CANCELLED'">취소</div>
<div id="emoji" data-jarvis-ref="j4" role="button" tabindex="0" onclick="document.title='EMOJI'"><svg aria-label="이모티콘" width="20" height="20"><circle cx="10" cy="10" r="8"/></svg></div>
<div id="post" data-jarvis-ref="j5" role="button" tabindex="0" onclick="document.title='POSTED'"><svg aria-label="게시" width="20" height="20"><circle cx="10" cy="10" r="8"/></svg></div>
</body></html>"""


@pytest.fixture()
def opened(tmp_path: Path):
    playwright_api = pytest.importorskip("playwright.sync_api")
    worker = BrowserWorker(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o",
                                        browser_read_only=False, browser_visual_overlay=False))
    with playwright_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium not installed: {exc}")
        try:
            page = browser.new_page()
            page.set_content(PAGE)
            worker._page = page  # 운영처럼 워커가 쥔 페이지 = 누르는 페이지(채운 칸 기록의 주소가 맞게)
            yield worker, page
        finally:
            browser.close()


def test_unnamed_button_after_fill_is_held_for_approval(opened) -> None:
    worker, page = opened
    worker._fill(page, {"ref": "j1", "value": "시험 답글"})
    with pytest.raises(RuntimeError, match="irreversible_click_needs_approval"):
        worker._click(page, {"ref": "j2"})
    assert page.title() == "답글", "제출 단추가 눌리면 안 된다"


def test_unnamed_button_before_any_fill_still_clicks(opened) -> None:
    worker, page = opened
    worker._click(page, {"ref": "j2"})
    assert page.title() == "SENT"


def test_named_cancel_after_fill_still_clicks(opened) -> None:
    worker, page = opened
    worker._fill(page, {"ref": "j1", "value": "시험 답글"})
    worker._click(page, {"ref": "j3"})
    assert page.title() == "CANCELLED"


def test_icon_with_a_harmless_name_after_fill_still_clicks(opened) -> None:
    worker, page = opened
    worker._fill(page, {"ref": "j1", "value": "시험 답글"})
    worker._click(page, {"ref": "j4"})
    assert page.title() == "EMOJI"


def test_icon_named_post_after_fill_is_held(opened) -> None:
    worker, page = opened
    worker._fill(page, {"ref": "j1", "value": "시험 답글"})
    with pytest.raises(RuntimeError, match="irreversible_click_needs_approval"):
        worker._click(page, {"ref": "j5"})
    assert page.title() == "답글"


def test_the_approved_path_can_send_it(opened) -> None:
    worker, page = opened
    worker._fill(page, {"ref": "j1", "value": "시험 답글"})
    worker._click_confirmed(page, {"ref": "j2"})
    assert page.title() == "SENT"
