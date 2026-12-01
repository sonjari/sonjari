"""따로 부르는 확인(browser_verify)은 「지금 있나」 — 이미 뜬 글도 맞다 (2026-11-26 유튜브 업로드 창 「파일 선택」).

누르기 뒤 확인의 「누르기 전부터 있던 글은 증거가 아니다」(10-07)는 그대로 둔다.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from alture_jarvis.browser import BrowserWorker


class _Page:
    url = "https://studio.youtube.com/"

    def wait_for_timeout(self, ms: int) -> None:
        pass


def _worker(text: str) -> BrowserWorker:
    w = object.__new__(BrowserWorker)
    w.config = SimpleNamespace()
    w._read = lambda page, args: {"text": text}  # type: ignore[method-assign]
    w._page_signals = lambda page: {}  # type: ignore[method-assign]
    w._explain_change = lambda a, b: []  # type: ignore[method-assign]
    w._evidence = lambda status, **kw: {"status": status, **kw}  # type: ignore[method-assign]
    return w


def test_text_already_on_screen_passes_a_standalone_verify() -> None:
    out = _worker("동영상 업로드 파일 선택")._verify(_Page(), {"expect": {"kind": "text_appears", "value": "파일 선택"}, "timeout_ms": 300})
    assert out["verification"]["status"] == "verified"


def test_text_not_on_screen_still_fails() -> None:
    out = _worker("동영상 업로드")._verify(_Page(), {"expect": {"kind": "text_appears", "value": "파일 선택"}, "timeout_ms": 300})
    assert out["verification"]["status"] != "verified"


def test_after_a_click_text_that_was_already_there_is_still_not_evidence() -> None:
    w = _worker("이력서")
    assert w._satisfied("text_appears", True, True) == "", "누르기 뒤 규칙은 그대로(10-07)"
