"""/health 가 「글 엔진을 바꾸는 중」을 알린다 (2026-12-05).

엔진을 Ollama ↔ llama.cpp 로 바꾸는 동안 Ollama 가 꺼지는 것은 정상이다. 그 사이 대화 화면은
「로컬 AI 엔진(Ollama)을 켜지 못했습니다」라고 잘못 말했다. 진행 단계가 바꾸는 중일 때만 True —
실패 · 쉼 · 끝남 · 못 읽음은 False(진짜 고장을 가리지 않는다).
"""
from __future__ import annotations

import pytest

from alture_jarvis.runtime import JarvisRuntime


class _Shell:
    _ENGINE_SETTLED = JarvisRuntime._ENGINE_SETTLED
    _engine_switching = JarvisRuntime._engine_switching


@pytest.mark.parametrize("stage, switching", [
    ("verify_model", True), ("load_engine", True), ("prepare_slots", True), ("restoring_ollama", True),
    ("starting", True), ("ready", False), ("off", False), ("failed", False), ("paused", False), ("", False),
])
def test_only_real_switching_stages_count(stage: str, switching: bool) -> None:
    shell = _Shell()
    shell.engine_progress = lambda: {"stage": stage}  # type: ignore[attr-defined]
    assert shell._engine_switching() is switching


def test_no_engine_control_or_a_broken_read_is_not_switching() -> None:
    assert _Shell()._engine_switching() is False

    def boom() -> dict:
        raise RuntimeError("x")
    shell = _Shell()
    shell.engine_progress = boom  # type: ignore[attr-defined]
    assert shell._engine_switching() is False
