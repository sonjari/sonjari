"""CRLF 파일에 글자 맞추기 편집을 하면 `new` 도 파일 줄바꿈으로 들어간다 (2026-11-30 어려운 코드 top 재측정).

## 무엇이 있었나

tox 저장소(`core.autocrlf=true` → 파일이 CRLF 로 꺼내짐)에서 27B 가 `local_apply_edit` 로 고칠 때,
**찾는 글자(old)** 는 CRLF 로 맞춰 주면서 **넣는 글자(new)** 는 모델이 보낸 LF 그대로 끼웠다.
`api.py` 에 LF 줄 23개, `toml_pyproject.py` 에 49개가 섞였고, 다음 편집부터 「전부 CRLF 로 바꿔 찾기」가 안 맞아
모델이 「CRLF 때문에 계속 실패」라며 줄 범위 모드 · 파일 통째 다시 쓰기로 돌아갔다.
구제 길(`_rescue_edit`) · 줄 범위 모드는 이미 파일 줄바꿈을 따랐고, 기본 길 하나만 빠져 있었다.
"""

from __future__ import annotations

from pathlib import Path

from alture_jarvis.config import JarvisConfig
from alture_jarvis.local_computer import LocalComputerTools


def _tools(tmp_path: Path) -> tuple[LocalComputerTools, Path]:
    work = tmp_path / "ws"
    work.mkdir()
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data",
                          local_file_allowed_roots=str(work), local_read_roots=str(tmp_path))
    return LocalComputerTools(config), work


def _edit(tools: LocalComputerTools, path: Path, old: str, new: str) -> dict:
    return tools.apply_edit({"path": str(path), "old": old, "new": new, "__job_id": "code-job"})


_SRC = "import os\n\n\ndef run():\n    return 1\n"


def _mixed(raw: bytes) -> bool:
    return raw.count(b"\n") != raw.count(b"\r\n")


def test_a_one_line_old_with_a_multi_line_new_stays_crlf(tmp_path: Path) -> None:
    """top 재측정의 모양 — 한 줄을 찾아 여러 줄로 바꿨다. 찾기는 그대로 맞고, 넣은 줄만 LF 였다."""
    tools, work = _tools(tmp_path)
    path = work / "api.py"
    path.write_bytes(_SRC.replace("\n", "\r\n").encode("utf-8"))

    _edit(tools, path, "    return 1", "    value = 1\n    return value")

    raw = path.read_bytes()
    assert not _mixed(raw), "줄바꿈이 섞였다"
    assert b"    value = 1\r\n    return value\r\n" in raw


def test_a_multi_line_lf_old_healed_to_crlf_also_puts_new_in_crlf(tmp_path: Path) -> None:
    """찾는 글자를 CRLF 로 치유(`line_endings`)했으면 넣는 글자도 같은 줄바꿈이어야 한다."""
    tools, work = _tools(tmp_path)
    path = work / "api.py"
    path.write_bytes(_SRC.replace("\n", "\r\n").encode("utf-8"))

    result = _edit(tools, path, "def run():\n    return 1", "def run():\n    x = 2\n    return x")

    raw = path.read_bytes()
    assert result.get("healed") == "line_endings"
    assert not _mixed(raw), "줄바꿈이 섞였다"
    assert b"def run():\r\n    x = 2\r\n    return x\r\n" in raw


def test_a_new_that_already_has_crlf_is_not_doubled(tmp_path: Path) -> None:
    tools, work = _tools(tmp_path)
    path = work / "api.py"
    path.write_bytes(_SRC.replace("\n", "\r\n").encode("utf-8"))

    _edit(tools, path, "    return 1", "    value = 1\r\n    return value")

    raw = path.read_bytes()
    assert b"\r\r\n" not in raw
    assert not _mixed(raw)


def test_an_lf_file_is_left_lf(tmp_path: Path) -> None:
    """LF 파일은 예전 그대로 — CRLF 를 만들어 넣지 않는다."""
    tools, work = _tools(tmp_path)
    path = work / "api.py"
    path.write_bytes(_SRC.encode("utf-8"))

    _edit(tools, path, "    return 1", "    value = 1\n    return value")

    raw = path.read_bytes()
    assert b"\r" not in raw
    assert b"    value = 1\n    return value\n" in raw
