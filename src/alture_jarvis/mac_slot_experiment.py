"""Apple Silicon에서만 명시적으로 여는 디스크 슬롯 실험."""
from __future__ import annotations

import os
import platform
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

from .config import setting
from .engine_bridge import EngineBridge
from .engine_runtime import file_sha

BUILD = "b12973"
BUILD_COMMIT = "59b716523f1ba73be12a9f0f51eb4c072b7fa523"
ENGINE_URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/llama-{BUILD}-bin-macos-arm64.tar.gz"
ENGINE_SHA = "532a020383a8f6a6431a5ea84bf8c65e5cfa8e6be6a89d1f6ef40d5a283b366e"
MODELS = {
    "ornith": (
        "https://huggingface.co/ornith-ai/Ornith-1.5-9B-GGUF/resolve/"
        "9a5e9dc65077f4804cf951e90e18cb5af86ae3ba/Ornith-1.5-9B-Q4_K_M.gguf",
        "70c112196e0b7023803c9762752e46d29e612a92c83f995bc3ba1ceb07e8fab6",
        "ornith1.5-9b",
    ),
    "qwen": (
        "https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/"
        "be196fb62de6135dc3f6728b6f5c2a11a181c97e/Qwen3.5-9B-Q4_K_M.gguf",
        "168350973938a3dad371c8e0822b0d6053908092db6ce2eaafd08b39dab4e50e",
        "qwen3.5-9b",
    ),
}
WINDOW = 65536
KV = "f16"


def enabled() -> bool:
    return (setting("JARVIS_MAC_SLOT_EXPERIMENT") == "1" and sys.platform == "darwin"
            and platform.machine().casefold() in {"arm64", "aarch64"})


def server_argv(exe, model, port, slots, *, alias="ornith1.5-9b"):
    return [str(exe), "-m", str(model), "--alias", alias, "--host", "127.0.0.1", "--port", str(port),
            "-c", str(WINDOW), "-np", "1", "-ngl", "99", "--fit", "off", "-fa", "on",
            "-ctk", KV, "-ctv", KV, "--no-mmproj", "--cache-ram", "0",
            "--slot-save-path", str(slots)]


@contextmanager
def verified_assets(archive: Path, model: Path, key: str):
    if not enabled():
        raise RuntimeError("Apple Silicon에서 JARVIS_MAC_SLOT_EXPERIMENT=1로만 실행합니다")
    _, model_sha, alias = MODELS[key]
    if file_sha(archive) != ENGINE_SHA or file_sha(model) != model_sha:
        raise ValueError("파일이 고정 배포판의 SHA-256과 다릅니다")
    with tempfile.TemporaryDirectory(prefix="sonjari-mac-metal-") as folder:
        root = Path(folder)
        with tarfile.open(archive, "r:gz") as release:
            release.extractall(root, filter="data")
        executables = list(root.rglob("llama-server"))
        if len(executables) != 1 or not executables[0].is_file():
            raise ValueError("공식 압축 파일에서 llama-server 한 개를 찾지 못했습니다")
        yield executables[0], model.resolve(), model_sha, alias


@contextmanager
def server(assets, data: Path, *, bridge_port=0):
    if not enabled():
        raise RuntimeError("Apple Silicon에서 JARVIS_MAC_SLOT_EXPERIMENT=1로만 실행합니다")
    exe, model, model_sha, alias = assets
    data.mkdir(parents=True, mode=0o700, exist_ok=True)
    if data.is_symlink() or data.stat().st_mode & 0o077:
        raise ValueError("슬롯 저장은 소유자 전용 폴더(권한 0700)가 필요합니다")
    with socket.socket() as finder:
        finder.bind(("127.0.0.1", 0))
        native_port = finder.getsockname()[1]
    folder = data / "engine_slots"
    if folder.is_symlink():
        raise ValueError("슬롯 경로에 심볼릭 링크를 사용할 수 없습니다")
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.stat().st_mode & 0o077:
        raise ValueError("슬롯 폴더 권한은 0700이어야 합니다")
    bridge = EngineBridge(f"http://127.0.0.1:{native_port}", data, model_sha[:16],
                          f"mac-{BUILD}-{ENGINE_SHA[:16]}", KV, WINDOW, 1,
                          size=model.stat().st_size, model=alias, family=alias.split("-", 1)[0])
    with ThreadingHTTPServer(("127.0.0.1", bridge_port), bridge.handler()) as httpd:
        env = {k: v for k, v in os.environ.items() if k in {"PATH", "TMPDIR", "SYSTEMROOT", "LANG", "LC_ALL"}}
        env["HOME"] = str(exe.parent)
        with (data / "metal-start.log").open("ab") as log:
            proc = subprocess.Popen(server_argv(exe, model, native_port, bridge.folder, alias=alias),
                                    env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    cwd=exe.parent, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        worker = None
        try:
            until = time.monotonic() + 120.0
            while proc.poll() is None and time.monotonic() < until:
                if bridge.ready() and bridge.window_matches(WINDOW):
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("Metal 서버 기동 또는 64K 슬롯을 확인하지 못했습니다")
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            yield f"http://127.0.0.1:{httpd.server_port}", bridge
        finally:
            try:
                if worker:
                    httpd.shutdown()
                    worker.join()
                    bridge.checkpoint(closing=True)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(5)
