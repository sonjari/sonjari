"""Wasm 견본(examples/extensions/wasm-text-count) — ADR-SDK-1 7절 5번 (12-03).

- 견본 해석기의 답을 정식 엔진(node 의 V8 WebAssembly)과 양방향으로 대 본다(같은 바이트 · 같은 입력).
- 가져오기(import)가 있는 모듈 · 끝나지 않는 고리는 거절 · 멈춤.
- 잠금 미리보기가 통과하고, 윈도우에서는 실제 가두개 안에서 가둔 시험이 통과한다.
"""
from __future__ import annotations

import importlib.util
import json
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "examples" / "extensions" / "wasm-text-count" / "1.0.0"
WASM = (ROOT / "count.wasm").read_bytes()


def _mini():
    # 12-10: 불러올 때 견본 폴더에 __pycache__ 가 생기면 「잠금에 없는 폴더」가 되어 잠금 · 가둔 시험이 떨어졌다
    #   (깃허브 시험기 · 바이트코드 쓰기가 켜진 곳에서만). 견본 폴더는 건드리지 않는다.
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("wasm_mini_sample", ROOT / "wasm_mini.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


def _count(mini, text: str) -> int:
    m = mini.Module(WASM)
    data = text.encode("utf-8", "surrogatepass")
    m.memory[:len(data)] = data
    return m.call("count", 0, len(data))


SAMPLES = ["", "a", "가😀", "é漢🎉x", "\u0000\u007f\u0080߿ࠀ￿\U00010000\U0010ffff",
           "".join(random.Random(1203).choice("aé가😀\n") for _ in range(500))]


def test_interpreter_matches_python_len():
    mini = _mini()
    for text in SAMPLES:
        assert _count(mini, text) == len(text), text[:20]


@pytest.mark.skipif(shutil.which("node") is None, reason="node 없음 — 정식 엔진 대조 못 함")
def test_interpreter_matches_real_engine():
    """정식 엔진(V8)이 같은 바이트를 받아들이고(가져오기 0개) 같은 답을 내는지."""
    script = (
        "const b=require('fs').readFileSync(process.argv[1]);const m=new WebAssembly.Module(b);"
        "const i=new WebAssembly.Instance(m,{});const out=[WebAssembly.Module.imports(m).length];"
        "for(const t of JSON.parse(process.argv[2])){const e=Buffer.from(t,'utf8');"
        "new Uint8Array(i.exports.memory.buffer).set(e,0);out.push(i.exports.count(0,e.length));}"
        "console.log(JSON.stringify(out));")
    texts = SAMPLES
    run = subprocess.run(["node", "-e", script, str(ROOT / "count.wasm"), json.dumps(texts)],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    imports, *engine = json.loads(run.stdout)
    mini = _mini()
    assert imports == 0
    assert engine == [_count(mini, t) for t in texts]


def _module(*sections: bytes) -> bytes:
    return b"\0asm\x01\0\0\0" + b"".join(sections)


def test_module_with_imports_is_refused():
    """가져오기 절(2)이 하나라도 있으면 읽기 단계에서 거절 — 밖으로 여는 문 0개."""
    mini = _mini()
    imports = bytes([2, 0x0C, 1, 3]) + b"env" + bytes([4]) + b"read" + bytes([0, 0])
    with pytest.raises(mini.WasmError, match="import"):
        mini.Module(WASM[:8] + imports + WASM[8:])


def test_endless_loop_stops_on_fuel():
    mini = _mini()
    typ = bytes([1, 4, 1, 0x60, 0, 0])
    fn = bytes([3, 2, 1, 0])
    exp = bytes([7, 5, 1, 1]) + b"f" + bytes([0, 0])
    body = bytes([0, 0x03, 0x40, 0x0C, 0, 0x0B, 0x0B])           # loop br 0 end end
    code = bytes([10, len(body) + 2, 1, len(body)]) + body
    m = mini.Module(_module(typ, fn, exp, code))
    with pytest.raises(mini.WasmError, match="연료"):
        m.call("f", fuel=10_000)


def test_out_of_bounds_read_is_refused():
    mini = _mini()
    m = mini.Module(WASM)
    with pytest.raises(mini.WasmError, match="메모리 밖"):
        m.call("count", len(m.memory) - 1, 5)


def test_sample_preview_passes_lock():
    from alture_jarvis.extension_check import inspect_extension

    report = inspect_extension(ROOT)
    assert report["status"] == "preview", report["errors"]
    assert set(report["file_hashes"]) == {"LICENSE", "SKILL.md", "count.wasm", "count.wat", "server.py",
                                          "wasm_mini.py"}


@pytest.mark.skipif(sys.platform != "win32", reason="윈도우 가두개")
def test_sample_trial_passes_inside_jail(tmp_path):
    """실제 AppContainer 가두개 안에서 initialize · tools/list · 견본 checks 가 통과한다(python -I 로도 해석기를 찾는다)."""
    from fastapi.testclient import TestClient

    from alture_jarvis.api import create_app
    from alture_jarvis.config import JarvisConfig

    docs, data = tmp_path / "docs", tmp_path / "data"
    data.mkdir()
    shutil.copytree(ROOT, docs / "extensions" / "wasm-text-count" / "1.0.0")
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=data, output_dir=tmp_path / "out",
                       documents_dir=docs, control_token="t")
    client = TestClient(create_app(cfg, start_services=False))
    h = {"X-Jarvis-Token": "t"}
    assert client.post("/v1/extensions/isolation", headers=h).json()["isolation_proven"] is True
    trial = client.post("/v1/extensions/trial", headers=h,
                        json={"extension_id": "wasm-text-count", "version": "1.0.0"}).json()
    assert trial["execution"] == "ran" and trial["tools"] == ["wasm_text_count"], trial
    assert trial["passed"] is True, trial
    assert [r["got"] for r in trial["fixture_results"]] == ["2", "expected one text string"]


def test_author_card_matches_code():
    """안내 카드가 말하는 견본 폴더 · 앱 단추 글 · 두 사본이 지금 코드와 같다(카드가 코드보다 앞서거나 뒤처지지 않게)."""
    import re

    base = Path(__file__).resolve().parents[1]
    card = (base / "capabilities" / "code" / "extension-author.md").read_text(encoding="utf-8")
    plugin = (base / "plugin" / "skills" / "sonjari-guide" / "cards" / "code" / "extension-author.md")
    assert plugin.read_text(encoding="utf-8") == card
    for name in ("python-text-count", "wasm-text-count", "node-text-count"):
        assert f"`{name}`" in card and (base / "examples" / "extensions" / name / "1.0.0").is_dir()
    ui = (base / "ui" / "src" / "workspace" / "ExtensionsSection.tsx").read_text(encoding="utf-8")
    buttons = re.findall(r"「([^」]+)」", card.split("## 이렇게 맡기세요")[1].split("## 끝났는지")[0])
    assert {"이 PC에서 재기", "가둬서 시험", "허용하고 넣기", "이 PC 모델로 5번 써 보기"} <= set(buttons)
    for label in buttons:
        assert f'"{label}"' in ui, label
    assert "같은 계정으로 아무 명령이나 돌리는 프로그램" in card      # 못 막는 것을 숨기지 않는다
