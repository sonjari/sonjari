"""숨은 파일 칸 번호는 파일 올리기 문에서만 받는다 (2026-11-26 스레드 실측: 「기억에 j904 가 없다」)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig


class Loc:
    def __init__(self, tag: str, typ: str, visible: bool) -> None:
        self.tag, self.typ, self.visible = tag, typ, visible
        self.first = self

    def count(self) -> int:
        return 1

    def is_visible(self) -> bool:
        return self.visible

    def evaluate(self, script: str, *args: Any) -> Any:
        return self.tag == "INPUT" and self.typ == "file"


class Frame:
    def __init__(self, loc: Loc) -> None:
        self.loc = loc

    def locator(self, selector: str) -> Loc:
        return self.loc


def _worker(tmp_path: Path, loc: Loc) -> BrowserWorker:
    w = BrowserWorker(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o"))
    w._frames_of = lambda page: [Frame(loc)]  # type: ignore[method-assign]
    w._recover_ref = lambda page, ref: None  # type: ignore[method-assign]
    return w


def test_a_hidden_file_input_is_accepted_only_by_the_upload_door(tmp_path: Path) -> None:
    loc = Loc("INPUT", "file", visible=False)
    w = _worker(tmp_path, loc)
    assert w._ref_locator(object(), "j904", hidden_file_ok=True) is loc
    with pytest.raises(RuntimeError, match="stale_element_ref"):
        w._ref_locator(object(), "j904")  # 누르기 · 채우기 문은 숨은 것을 안 받는다


def test_other_hidden_elements_stay_refused_even_at_the_upload_door(tmp_path: Path) -> None:
    for loc in (Loc("BUTTON", "", False), Loc("INPUT", "text", False), Loc("DIV", "", False)):
        with pytest.raises(RuntimeError, match="stale_element_ref"):
            _worker(tmp_path, loc)._ref_locator(object(), "j904", hidden_file_ok=True)
