"""클로드 앱만 깐 윈도우 PC 에서 Claude Code 잇기 (2026-12-09 나래 회사 PC).

「설정 › 연결 › Claude Code」가 「명령을 찾지 못함 · 직접 붙여 넣기」였다. 지금 클로드 앱(스토어판)은 CLI 를
`%LOCALAPPDATA%\\Claude-Data\\claude_<패키지>\\claude-code\\<버전>\\<해시>\\claude.exe` 에 둔다(개발 PC 2.1.335 확인) —
손자리가 찾는 자리 목록에 없었다. 그리고 이은 뒤 첫 띄우기가 느려 클로드가 「안 된다」고 했고, 사람이 「실제로 띄워 확인」을
눌러야 이어졌다 — 잇자마자 손자리가 한 번 띄워 둔다(시험의 가짜 `run` 에서는 띄우지 않는다).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.mcp_connect import ConnectService


def _config(tmp_path: Path) -> JarvisConfig:
    return JarvisConfig(runtime_root=tmp_path / "rt", data_dir=tmp_path / "rt" / "data",
                        output_dir=tmp_path / "rt" / "out", control_token="secret-token-should-not-leak")


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")


def test_finds_the_cli_the_claude_app_keeps_in_claude_data(tmp_path: Path, windows: None) -> None:
    local = tmp_path / "local"
    base = local / "Claude-Data" / "claude_pzs8sxrjxfjjc" / "claude-code"
    for version, digest in (("2.1.99", "aaa"), ("2.1.335", "b4d854cb6e07")):
        exe = base / version / digest / "claude.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
    service = ConnectService(_config(tmp_path), home=tmp_path / "home", appdata=tmp_path / "roaming",
                             localappdata=local, which=lambda _: None, processes=lambda: [])
    found = service._claude_cli()
    assert found and "2.1.335" in found.replace("\\", "/"), "가장 새 버전을 고른다(해시 폴더가 아니라 버전 폴더로)"


def test_no_real_process_is_started_when_a_fake_runner_is_given(tmp_path: Path, windows: None,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    started: list = []
    monkeypatch.setattr(ConnectService, "_verify_entry", staticmethod(lambda entry, timeout: started.append(timeout)))
    fake = ConnectService(_config(tmp_path), home=tmp_path / "home", appdata=tmp_path / "roaming",
                          localappdata=tmp_path / "local", which=lambda _: None, processes=lambda: [],
                          run=lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    fake._warm_in_background(fake.entry())
    assert started == []
    real = ConnectService(_config(tmp_path), home=tmp_path / "home", appdata=tmp_path / "roaming",
                          localappdata=tmp_path / "local", which=lambda _: None, processes=lambda: [])
    real._warm_in_background(real.entry())
    import time
    for _ in range(50):
        if started:
            break
        time.sleep(0.02)
    assert started == [90.0], "진짜 손이면 잇자마자 한 번 띄워 둔다(가짜 _verify_entry 로 확인 — 실제 프로세스는 안 띄움)"
