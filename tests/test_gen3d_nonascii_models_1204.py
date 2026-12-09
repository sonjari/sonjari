"""모델 폴더 경로에 한글이 있으면 실행기가 gguf 를 못 연다 (12-03 사용자 스토어판 6번 실패 · 12-04 재현).

윈도우 trellis-cli 는 `int main(int argc, char** argv)` 라 인자를 시스템 코드페이지(한국어 윈도우 CP949)로
받는데, gguf 는 `ggml_fopen` 이 그 바이트를 UTF-8 로 보고 `_wfopen` 한다. 그래서 `C:\\Users\\<한글 이름>\\…`
아래 모델 폴더는 2단계(DINOv3)에서 `failed to open GGUF file` 로 멈춘다. 그림 · 출력 경로는 같은
코드페이지로 읽어 괜찮다(12-04 실측).

고침: 영문이 아닌 모델 폴더는 실행기 작업 폴더로 두고 `-m .` 로 넘긴다. 영문 폴더 · 맥은 예전 그대로.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from alture_jarvis.gen3d.runner import model_dir_arg
from test_gen3d_1114 import _runner, _wait


def _bake(root: Path, platform: str) -> tuple[list[str], dict, dict]:
    root.mkdir(parents=True, exist_ok=True)
    calls: list = []
    runner = _runner(root, calls=calls)
    runner.platform = platform
    runner._free = lambda: 32768
    image = root / "input.png"
    image.write_bytes(b"png")
    found = _wait(runner, runner.submit(image, res=512, gpu=1))
    (cmd, kw), = calls
    return cmd, kw, {"runner": runner, "found": found}


def test_korean_models_dir_is_passed_as_dot_with_the_folder_as_cwd(tmp_path: Path) -> None:
    cmd, kw, got = _bake(tmp_path / "김누나", "win32")
    runner = got["runner"]
    assert not str(runner.models_dir).isascii()
    m = cmd[cmd.index("-m") + 1]
    assert m == "." and m.isascii()
    assert Path(kw["cwd"]) == runner.models_dir.absolute()
    # 작업 폴더가 바뀌니 그림 · 출력은 절대 경로여야 한다
    assert Path(cmd[cmd.index("-i") + 1]).is_absolute()
    assert Path(cmd[cmd.index("-o") + 1]).is_absolute()
    head = (Path(cmd[cmd.index("-o") + 1]).parent / "run.log").read_text(encoding="utf-8")
    assert f"cwd={runner.models_dir.absolute()}" in head
    assert got["found"]["state"] == "done"


def test_ascii_models_dir_is_unchanged(tmp_path: Path) -> None:
    cmd, kw, got = _bake(tmp_path / "plain", "win32")
    runner = got["runner"]
    assert str(runner.models_dir).isascii()
    assert cmd[cmd.index("-m") + 1] == str(runner.models_dir)
    assert Path(kw["cwd"]) == runner.bin_dir


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_non_windows_keeps_utf8_path(platform: str) -> None:
    folder = Path("/Users/김누나/Library/Sonjari/models/gen3d/q8")
    assert model_dir_arg(folder, platform) == (str(folder), None)


def test_windows_helper_both_ways() -> None:
    korean = Path(r"C:\Users\김누나\AppData\Local\Sonjari\data\models\gen3d\trellis2-q8\q8")
    plain = Path(r"C:\Users\kim\AppData\Local\Sonjari\data\models\gen3d\trellis2-q8\q8")
    assert model_dir_arg(korean, "win32") == (".", korean.absolute())
    assert model_dir_arg(plain, "win32") == (str(plain), None)


_REAL = os.environ.get("SONJARI_TRELLIS_CLI")


@pytest.mark.skipif(not _REAL or os.name != "nt", reason="진짜 trellis-cli.exe 경로를 SONJARI_TRELLIS_CLI 로 줄 때만")
@pytest.mark.parametrize("fixed", [True, False])
def test_real_cli_opens_gguf_in_korean_folder(tmp_path: Path, fixed: bool) -> None:
    """진짜 실행기 · 가짜 dinov3.gguf(8바이트): 열리면 형식 오류, 못 열면 failed to open (카드에 모델은 안 올라감)."""
    from PIL import Image

    folder = tmp_path / "한글모델"
    folder.mkdir()
    (folder / "dinov3.gguf").write_bytes(b"NOTAGGUF")
    image = tmp_path / "alpha.png"  # 투명 칸이 있으면 배경 지우기를 건너뛰고 dinov3 를 먼저 연다(손님과 같은 길)
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    im.paste((200, 50, 50, 255), (16, 16, 48, 48))
    im.save(image)
    exe = Path(_REAL)
    if fixed:
        m, cwd = model_dir_arg(folder, "win32")
    else:
        m, cwd = str(folder), exe.parent
    env = {**os.environ, "PATH": str(exe.parent) + os.pathsep + os.environ.get("PATH", ""),
           "CUDA_VISIBLE_DEVICES": os.environ.get("SONJARI_TRELLIS_GPU", "1")}
    out = subprocess.run([str(exe), "-i", str(image), "-o", str(tmp_path / "o.glb"), "-m", m, "--res", "512"],
                         cwd=str(cwd), env=env, capture_output=True, timeout=120)
    text = out.stdout.decode("utf-8", "replace") + out.stderr.decode("utf-8", "replace")
    if fixed:
        assert "invalid magic" in text and "failed to open GGUF" not in text
    else:
        assert "failed to open GGUF" in text
    shutil.rmtree(folder, ignore_errors=True)


# ── 스토어판: 실행기는 「패키지 밖 실행 파일」이라 AppData 가상화를 못 본다 (msix.py 머리말 실측) ──
# 12-03 사용자(사용자 이름 USER · 한글 없음): 실행기는 LocalCache 실제 경로로 재시도해 떴지만 `-m` 이
# `AppData\Local\Sonjari\…` 가상 경로라 dinov3.gguf 를 못 엶. 실제 파일은 Packages\…\LocalCache 에만 있다.


def _packaged_bake(tmp_path: Path, monkeypatch, packaged: bool) -> tuple[list[str], dict, Path, Path]:
    local = tmp_path / "AppData" / "Local"
    root = local / "Sonjari" / "data"
    cmd, kw = None, None
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    if packaged:
        monkeypatch.setenv("JARVIS_FAKE_PACKAGE_FULL_NAME", "RoboMetaFit.Sonjari_1_x64__fam")
        monkeypatch.setenv("JARVIS_FAKE_PACKAGE_FAMILY_NAME", "RoboMetaFit.Sonjari_fam")
    else:
        monkeypatch.delenv("JARVIS_FAKE_PACKAGE_FULL_NAME", raising=False)
        monkeypatch.delenv("JARVIS_FAKE_PACKAGE_FAMILY_NAME", raising=False)
    root.mkdir(parents=True)
    calls: list = []
    runner = _runner(root, calls=calls)
    runner.platform = "win32"
    runner._free = lambda: 32768
    # 우리(패키지 안 파이썬)가 받은 파일의 실제 자리 = LocalCache. 시험에선 두 보기를 둘 다 만든다.
    physical = local / "Packages" / "RoboMetaFit.Sonjari_fam" / "LocalCache" / "Local" / "Sonjari" / "data"
    for sub in ("models", "bin"):
        shutil.copytree(root / sub, physical / sub)
    image = tmp_path / "Documents" / "in.png"
    image.parent.mkdir()
    image.write_bytes(b"png")
    found = _wait(runner, runner.submit(image, res=512, gpu=1))
    (cmd, kw), = calls
    assert found["state"] == "done"
    return cmd, kw, physical, runner.models_dir


def test_store_build_passes_the_real_localcache_models_dir(tmp_path: Path, monkeypatch) -> None:
    cmd, kw, physical, virtual = _packaged_bake(tmp_path, monkeypatch, packaged=True)
    assert cmd[cmd.index("-m") + 1] == str(physical / "models")
    assert Path(kw["cwd"]) == physical / "bin"
    assert kw["env"]["PATH"].split(os.pathsep)[0] == str(physical / "bin")
    # 그림은 Documents(가상화 밖) — 그대로
    assert cmd[cmd.index("-i") + 1] == str(tmp_path / "Documents" / "in.png")


def test_not_store_build_keeps_the_appdata_path(tmp_path: Path, monkeypatch) -> None:
    cmd, kw, physical, virtual = _packaged_bake(tmp_path, monkeypatch, packaged=False)
    assert cmd[cmd.index("-m") + 1] == str(virtual)
    assert "Packages" not in cmd[cmd.index("-m") + 1]
    assert Path(kw["cwd"]) == virtual.parent / "bin"
