import ctypes
import os
import tempfile
from pathlib import Path
import sys
import time

import pytest

from alture_jarvis import code_services as cs
from alture_jarvis.code_service_process import exchange
from alture_jarvis.code_runtime import select_code_tool_profile


@pytest.mark.parametrize("language,ext,definition,use", [
    ("ts", ".ts", "export function price() { return 1 }", "import {price as quote} from './a';\nquote();"),
    ("python", ".py", "def price(): return 1", "from a import price as quote\nquote()"),
])
def test_alias_resolves_only_to_its_own_definition(tmp_path, monkeypatch, language, ext, definition, use):
    cmd = cs.server(language, tmp_path)
    if not cmd and language == "python":
        node = cs.code_search.executable("node", tmp_path)
        js = Path("C:/RoboMetaFit/tools/alture-jarvis/.venv/Lib/site-packages/pyright/dist/langserver.index.js")
        if node and js.is_file():
            cmd = [node, str(js), "--stdio"]
    if not cmd:
        pytest.skip("로컬 언어 서버 없음")
    monkeypatch.setattr(cs, "server", lambda *_: cmd)
    for name, text in (("a", definition), ("b", definition), ("main", use)):
        (tmp_path / (name + ext)).write_text(text, encoding="utf-8")
    result = cs.semantic(tmp_path, tmp_path / ("main"+ext), dict(line=2, column=1, symbol="quote"), tmp_path.iterdir())
    assert result["status"] == "resolved", result
    assert {row["file"] for row in result["definitions"]} == {"a"+ext}
    assert any(row["file"] == "main"+ext and row["line"] == 2 for row in result["references"])
    assert all(row["file"] != "b"+ext for row in result["references"])
    config = "tsconfig.json" if language == "ts" else "pyrightconfig.json"
    (tmp_path / config).write_text("{}")
    scoped = cs.semantic(tmp_path, tmp_path / ("main"+ext), dict(line=2, column=1, symbol="quote"), tmp_path.iterdir())
    assert scoped["status"] == "candidates" and scoped["scope"] == "project_configuration_not_loaded"


@pytest.mark.skipif(os.name != "nt", reason="Windows DOS path spelling")
def test_python_definition_with_short_temp_directory(tmp_path, monkeypatch):
    folder = tmp_path / "long temporary directory name"
    folder.mkdir()
    short = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(folder), short, len(short))
    if not 0 < n < len(short) or short.value == str(folder):
        pytest.skip("volume has no short alias")
    monkeypatch.setattr(tempfile, "tempdir", short.value)
    test_alias_resolves_only_to_its_own_definition(
        tmp_path, monkeypatch, "python", ".py", "def price(): return 1", "from a import price as quote\nquote()")


@pytest.mark.parametrize("cancel", [False, True])
def test_timeout_reaps_server_and_its_child(tmp_path, cancel):
    import psutil
    marker = tmp_path / "pids"
    script = tmp_path / "server.py"
    script.write_text("import os,sys,subprocess,time\nfrom pathlib import Path\n"
                      "p=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(50)'])\n"
                      f"Path({str(marker)!r}).write_text(f'{{os.getpid()}} {{p.pid}}')\n"
                      + "time.sleep(50)", encoding="utf-8")
    q = dict(protocol="python", command=[sys.executable, "-I", str(script)], root=str(tmp_path),
             file="server.py", files=["server.py"], symbol="import", line=1, column=1, limit=20)
    result = exchange(q, timeout=4 if cancel else 2, cancelled=marker.exists if cancel else None)
    assert result["status"] == ("cancelled" if cancel else "timeout")
    pids = [int(x) for x in marker.read_text().split()]
    for _ in range(25):
        if not any(psutil.pid_exists(pid) for pid in pids):
            break
        time.sleep(.04)
    assert not any(psutil.pid_exists(pid) for pid in pids)


def test_debug_roster_does_not_leak_to_next_job(monkeypatch):
    available = {"local_debug"}
    for code, prompt, want in ((True, "local_debug", True), (True, "read this file", False),
                               (False, "local_debug", False)):
        with cs.job_tools("job", prompt, code=code, cancelled=None):
            profile = select_code_tool_profile(prompt, available=available, open_all=True)
            assert ("local_debug" in profile.tool_names) == want
    assert not cs.debug_job.get()


def test_debugpy_stops_at_first_exception(tmp_path, monkeypatch):
    adapter = cs.adapter()
    if not adapter:
        found = list((Path.home()/".vscode/extensions").glob("ms-python.debugpy-*/bundled/libs/debugpy/adapter"))
        if not found:
            pytest.skip("로컬 debugpy 없음")
        adapter = [sys.executable, "-I", str(found[-1])]
    monkeypatch.setattr(cs, "adapter", lambda: adapter)
    file = tmp_path / "fault.py"
    marker = tmp_path / "pid"
    file.write_text(f"import os\nfrom pathlib import Path\nPath({str(marker)!r}).write_text(str(os.getpid()))\n"
                    "def run():\n    raise ValueError('x')\nrun()\n", encoding="utf-8")
    result = cs.debug(tmp_path, file, {}, [file])
    assert result["status"] == "exception", result
    assert result["exception"] == "ValueError"
    assert result["stack"][0] == {"function": "run", "file": "fault.py", "line": 5}
    import psutil
    assert not psutil.pid_exists(int(marker.read_text()))


def test_missing_server_keeps_the_same_candidates(tmp_path, monkeypatch):
    from test_local_project_command import _stack
    root, tools, _ = _stack(tmp_path)
    (root/"main.py").write_text("def price(): return 1\nprice()")
    args = dict(path=str(root/"main.py"), symbol="price")
    monkeypatch.setattr(cs, "server", lambda *_: None)
    before = tools.find_symbol(args)
    after = tools.find_symbol({**args, "line": 2, "column": 1})
    assert after.pop("semantic") == {"status": "unavailable"}
    assert before == after and before["definition_count"] == 1


def test_debug_is_hidden_from_model_and_gateway_outside_debug_job(tmp_path, monkeypatch):
    from test_local_project_command import _stack
    root, tools, gate = _stack(tmp_path)
    monkeypatch.setattr(cs, "adapter", lambda: ["adapter"])
    tools.authorize_code_workspace("job", str(root))
    with cs.job_tools("job", "local_debug", code=True, cancelled=None):
        assert "local_debug" in tools.names
        assert "local_debug" in {s["name"] for s in gate.list_tools()}
        assert "debug_request_required" in gate.execute("local_debug", {}, job_id="other").error
    assert "local_debug" not in tools.names
    assert "local_debug" not in {s["name"] for s in gate.list_tools()}
    assert "debug_request_required" in gate.execute("local_debug", {}, job_id="job").error

def test_typescript_uses_workspace_alias_mapping_without_loading_plugins(tmp_path):
    import json
    if not cs.server("ts", tmp_path):
        pytest.skip("로컬 TypeScript 없음")
    main = tmp_path / "main.ts"
    main.write_text("import { price } from '@book';\nprice();", encoding="utf-8")
    (tmp_path / "book.ts").write_text("export function price() { return 1 }", encoding="utf-8")
    opts = {"baseUrl": ".", "paths": {"@book": ["book.ts"]}}
    config = tmp_path / "tsconfig.json"
    config.write_text(json.dumps({"compilerOptions": opts}))
    result = cs.semantic(tmp_path, main, dict(symbol="price", line=2, column=2), tmp_path.iterdir(), configs_allowed=True)
    assert result["status"] == "resolved"
    assert {r["file"] for r in result["definitions"]} == {"book.ts"}
    config.write_text(json.dumps({"compilerOptions": {**opts, "plugins": [{"name": "custom"}]}}))
    result = cs.semantic(tmp_path, main, dict(symbol="price", line=2, column=2), tmp_path.iterdir(), configs_allowed=True)
    assert result["status"] in {"unresolved", "candidates"}
