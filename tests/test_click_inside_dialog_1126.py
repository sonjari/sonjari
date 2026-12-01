"""창 안의 단추를 누르다 빗나가도 그 창을 닫지 않는다 (2026-11-26 인스타 「새 게시물 만들기」 창 실측).

첫 누르기가 빗나가자 손자리가 그 창을 「가로막는 팝업」으로 보고 닫으려 했고, 닫기 · 취소가 없는 창이라 popup_blocking 으로 멈췄다.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from alture_jarvis.browser import BrowserWorker


class _Locator:
    def __init__(self, in_dialog: bool, fail_times: int) -> None:
        self.in_dialog, self.fail_times, self.clicks = in_dialog, fail_times, 0

    def click(self, timeout: int = 0, **_kw: Any) -> None:
        self.clicks += 1
        if self.clicks <= self.fail_times:
            raise RuntimeError("Timeout 8000ms exceeded")

    def evaluate(self, script: str, *args: Any) -> Any:
        return self.in_dialog


class _Page:
    url = "https://www.instagram.com/"

    def __init__(self) -> None:
        self.waits: list[int] = []

    def wait_for_timeout(self, ms: int) -> None:
        self.waits.append(ms)


def _worker(dismissed: list[str]) -> BrowserWorker:
    worker = object.__new__(BrowserWorker)
    worker.config = SimpleNamespace(browser_action_timeout_sec=8)
    worker._intercepting_element = lambda locator: ""  # type: ignore[method-assign]
    worker._first_visible_popup = lambda page: object()  # type: ignore[method-assign]
    worker._locator_text = lambda loc, limit=300: "새 게시물 만들기 다음"  # type: ignore[method-assign]
    worker._dismiss_dialogs = lambda page, prefix="browser": dismissed.append("닫음") or []  # type: ignore[method-assign]
    worker._clear_blocker = lambda page, locator, timeout=0: False  # type: ignore[method-assign]
    return worker


def test_a_button_inside_the_open_dialog_is_retried_without_closing_the_dialog() -> None:
    dismissed: list[str] = []
    locator, page = _Locator(in_dialog=True, fail_times=1), _Page()
    _worker(dismissed)._guarded_click(locator, what="다음", page=page)
    assert locator.clicks == 2 and page.waits == [700]
    assert dismissed == [], "창 안의 단추를 누르려고 그 창을 닫지 않는다"


def test_when_it_still_misses_it_says_so_and_still_does_not_close_the_dialog() -> None:
    dismissed: list[str] = []
    with pytest.raises(RuntimeError, match="click_intercepted_inside_dialog:다음"):
        _worker(dismissed)._guarded_click(_Locator(in_dialog=True, fail_times=5), what="다음", page=_Page())
    assert dismissed == []


def test_a_button_behind_a_stray_popup_still_gets_the_popup_cleared() -> None:
    dismissed: list[str] = []
    locator = _Locator(in_dialog=False, fail_times=1)
    _worker(dismissed)._guarded_click(locator, what="저장", page=_Page())
    assert dismissed == ["닫음"] and locator.clicks == 2, "창 밖 단추는 예전대로: 떠돌이 창 닫고 한 번 더"
