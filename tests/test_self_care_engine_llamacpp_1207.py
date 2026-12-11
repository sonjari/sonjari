"""llama.cpp 엔진을 켜 Ollama 를 일부러 내려 둔 때 — 「Ollama 가 꺼져 있습니다」 고장 띠를 띄우지 않는다 (12-07 대표 화면)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.engine_bridge import BRIDGE_URL
from alture_jarvis.events import EventBus
from alture_jarvis.self_care import SelfCare


class _Installer:
    def status(self) -> dict[str, Any]:
        return {"running": False, "bundled": True, "version": ""}


def _care(tmp_path: Path, base_url: str) -> SelfCare:
    config = JarvisConfig(runtime_root=tmp_path)
    config.ollama_base_url = base_url
    return SelfCare(config, EventBus(), installer=lambda: _Installer())


@pytest.mark.parametrize("loaded, state, text", [
    (True, "ok", "llama.cpp 엔진"),
    (False, "unknown", "모델을 올리는 중"),
    (None, "unknown", "아직 응답하지 않습니다"),
])
def test_engine_on_reads_the_bridge_not_ollama(tmp_path, monkeypatch, loaded, state, text):
    care = _care(tmp_path, BRIDGE_URL)
    monkeypatch.setattr(SelfCare, "_bridge_loaded", staticmethod(lambda url: loaded))
    organ = care._check_engine()
    assert organ["state"] == state
    assert text in organ["detail"]
    assert "Ollama" not in organ["detail"]
    assert not organ["healer"]


def test_ollama_mode_still_reports_ollama_off(tmp_path, monkeypatch):
    care = _care(tmp_path, "http://127.0.0.1:11434")
    monkeypatch.setattr(SelfCare, "_bridge_loaded", staticmethod(lambda url: pytest.fail("엔진이 아닌데 다리를 봄")))
    organ = care._check_engine()
    assert organ["state"] == "down" and "Ollama 가 꺼져 있습니다" in organ["detail"]
