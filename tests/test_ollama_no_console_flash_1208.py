"""12-08: Ollama 서버를 DETACHED_PROCESS 로 띄우면 CREATE_NO_WINDOW 가 무시돼 콘솔이 없고,
서버가 띄우는 자식(러너 llama-server · gpu-discover)마다 새 터미널 창이 번쩍였다(재시작 한 번에 십여 개 실측).
Ollama 를 띄우는 자리는 숨은 콘솔(CREATE_NO_WINDOW)을 물려줘야 한다.
"""
from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "alture_jarvis"


def _flag_lines(name: str) -> list[str]:
    return [line for line in (SRC / name).read_text(encoding="utf-8").splitlines() if "flags" in line]


def test_ollama_install_serve_keeps_hidden_console():
    lines = [line for line in _flag_lines("ollama_install.py") if re.search(r"flags\s*=\s*\(CREATE_NO_WINDOW", line)]
    assert len(lines) >= 2
    for line in lines:
        assert "0x00000008" not in line and "DETACHED" not in line.split("#")[0]


def test_engine_runtime_restores_ollama_with_hidden_console():
    text = (SRC / "engine_runtime.py").read_text(encoding="utf-8")
    # 12-10: 모델 위치(OLLAMA_MODELS) 보존이 들어오며 띄우기가 이 줄 뒤로 갔다 — 앞뒤를 같이 본다.
    at = text.index('"OLLAMA_HOST": endpoint')
    block = text[at - 600: at + 900]
    assert "CREATE_NO_WINDOW" in block
    assert "subprocess.DETACHED_PROCESS" not in block
