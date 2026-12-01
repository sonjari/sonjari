"""권한 모드가 브라우저 「읽기만」(`browser_read_only`)도 정한다 (2026-11-28 · 맥 실물).

맥에서 새로 깐 손님이 스레드 「임시 저장본」 단추를 못 눌렀다(`read_only_action_blocked`). `browser_read_only` 는 기본이 켜짐인데
권한 모드(`permissions.MODES`)가 이 설정을 건드리지 않아, 「권한 무시」로 바꿔도 브라우저는 읽기만이었다.
모드는 새 관문이 아니라 기존 설정값을 정하는 한 곳이다 — 그래서 이 값도 모드가 정한다.

지키는 것: ① 계획만 켜짐 · 나머지는 꺼짐 ② 모드를 읽을 때 이 값도 본다 ③ 기본 설정이 기본 모드(수동)와 맞는다
④ 꺼져도 되돌릴 수 없는 누르기는 승인 길로 간다.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig
from alture_jarvis.permissions import DEFAULT_MODE, MODES, apply_mode, change_mode, mode_of
from alture_jarvis.settings import BY_KEY, SettingsService


def _config(tmp_path: Path) -> JarvisConfig:
    return JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o")


def _service(tmp_path: Path):
    config = _config(tmp_path)
    return config, SettingsService(config)


EXPECTED = {"workspace": False, "ask": False, "reversible": False, "read_only": True, "bypass": False}


def test_expectation_table_covers_every_mode() -> None:
    assert set(EXPECTED) == set(MODES)


@pytest.mark.parametrize("mode,expected", sorted(EXPECTED.items()))
def test_each_mode_sets_browser_read_only(tmp_path: Path, mode: str, expected: bool) -> None:
    config, service = _service(tmp_path)
    result = change_mode(service, config, mode)
    assert result["ok"] is True and result["mode"] == mode, result
    assert config.browser_read_only is expected, mode


def test_every_mode_that_opens_writing_opens_the_browser(tmp_path: Path) -> None:
    for mode, meta in MODES.items():
        if meta["settings"]["local_write_enabled"]:
            assert apply_mode(_config(tmp_path), mode)["browser_read_only"] is False, mode
        else:
            assert apply_mode(_config(tmp_path), mode)["browser_read_only"] is True, mode


def test_going_back_to_plan_closes_the_browser_again(tmp_path: Path) -> None:
    config, service = _service(tmp_path)
    assert change_mode(service, config, "bypass")["ok"] and config.browser_read_only is False
    assert change_mode(service, config, "read_only")["ok"] and config.browser_read_only is True
    assert change_mode(service, config, "ask")["ok"] and config.browser_read_only is False


def test_browser_read_only_is_live_so_the_mode_applies_now() -> None:
    assert BY_KEY["browser_read_only"].live


def test_the_default_config_reads_as_the_default_mode(tmp_path: Path) -> None:
    """기본 설정이 기본 모드와 어긋나면 새 손님 화면이 `custom` 으로 뜨고 누르기도 막힌다."""
    config = _config(tmp_path)
    assert DEFAULT_MODE == "ask"
    assert mode_of(config) == "ask"
    assert config.browser_read_only is False


def test_a_mismatched_browser_value_is_custom_not_a_wrong_mode(tmp_path: Path) -> None:
    """모드와 값이 어긋난 설정(예: 계획인데 브라우저는 열림)이 엉뚱한 모드로 읽히지 않는다."""
    config = _config(tmp_path)
    for key, value in apply_mode(config, "read_only").items():
        setattr(config, key, value)
    assert mode_of(config) == "read_only"
    config.browser_read_only = False
    assert mode_of(config) == "custom"
    for key, value in apply_mode(config, "bypass").items():
        setattr(config, key, value)
    config.browser_read_only = True
    assert mode_of(config) == "custom"


# ── ④ 읽기만이 꺼져도 되돌릴 수 없는 누르기는 승인 길 ───────────────────────────
class _Locator:
    def __init__(self, label: str, kind: str = "button") -> None:
        self.label, self.kind = label, kind

    def get_attribute(self, name: str) -> str:
        return {"aria-label": self.label, "type": self.kind}.get(name, "")

    def inner_text(self, timeout: int = 0) -> str:
        return self.label

    def evaluate(self, _script: str, *_a: Any) -> str:
        return "button"


def _click(config: Any, label: str, kind: str = "button", *, approved: bool = False) -> None:
    worker = BrowserWorker.__new__(BrowserWorker)
    worker.config = config
    locator = _Locator(label, kind)
    worker._ref_locator = lambda _page, _ref: locator  # type: ignore[method-assign]
    worker._durable_selectors = lambda _loc: []  # type: ignore[method-assign]
    page = SimpleNamespace(url="https://example.com/shop")
    worker._click(page, {"ref": "j1"}, approved=approved)


@pytest.mark.parametrize("label", ["결제하기", "삭제", "Delete account", "게시하기"])
def test_bypass_mode_still_sends_irreversible_clicks_to_approval(tmp_path: Path, label: str) -> None:
    config, service = _service(tmp_path)
    assert change_mode(service, config, "bypass")["ok"]
    assert config.browser_read_only is False
    with pytest.raises(RuntimeError, match="irreversible_click_needs_approval"):
        _click(config, label)


def test_plan_mode_blocks_the_same_click_even_earlier(tmp_path: Path) -> None:
    config, service = _service(tmp_path)
    assert change_mode(service, config, "read_only")["ok"]
    with pytest.raises(RuntimeError, match="read_only_action_blocked"):
        _click(config, "결제하기")


def test_a_draft_button_is_no_longer_blocked_outside_plan_mode(tmp_path: Path) -> None:
    """맥 실물: 「임시 저장본」은 읽기만이 막았다. 수동 모드(기본)에서는 읽기만이 막지 않는다 — 다음 단계 오류는 상관없다."""
    config, service = _service(tmp_path)
    assert mode_of(config) == "ask"
    try:
        _click(config, "임시 저장본")
    except RuntimeError as exc:
        assert "read_only_action_blocked" not in str(exc)
    except Exception:
        pass  # 가짜 쪽이 더 안 가는 곳 — 읽기만 문은 지났다.
    config2, service2 = _service(tmp_path / "x")
    change_mode(service2, config2, "read_only")
    with pytest.raises(RuntimeError, match="read_only_action_blocked"):
        _click(config2, "임시 저장본")
