import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alture_jarvis import code_checks
from alture_jarvis.code_runtime import declared_check_is_current
from test_local_project_command import _stack


def write(local, root, name, text):
    local.set_project_folder("job", str(root))
    return local.write_file({"__job_id": "job", "path": str(root / name), "content": text})


def test_ruff_new_file_and_edit_only_new_errors(tmp_path):
    root, local, _ = _stack(tmp_path)
    if not code_checks._command("ruff", root):
        pytest.skip("Ruff 없음")
    first = write(local, root, "sample.py", "print(unknown)\n")
    assert first["verified"] and [(d["rule"], d["line"]) for d in first["new_diagnostics"]] == [("F821", 1)]
    unchanged = write(local, root, "sample.py", "\n\nprint(unknown)\n")
    assert "new_diagnostics" not in unchanged
    result = local.apply_edit({"__job_id": "job", "path": str(root / "sample.py"), "old": "print(unknown)",
                               "new": "print(unknown)\nprint(other)"})
    assert [(d["rule"], d["line"]) for d in result["new_diagnostics"]] == [("F821", 4)]
    assert (root / "sample.py").read_text() == "\n\nprint(unknown)\nprint(other)\n"


def test_missing_and_broken_checkers_preserve_saved_file(tmp_path, monkeypatch):
    root, local, _ = _stack(tmp_path)
    monkeypatch.setattr(code_checks, "_command", lambda *a: None)
    assert "new_diagnostics" not in write(local, root, "a.js", "first()")
    monkeypatch.setattr(code_checks, "_command", lambda name, root: [name])
    def broken(*args):
        raise OSError("tool offline")
    monkeypatch.setattr(code_checks, "_run", broken)
    result = write(local, root, "a.js", "second()")
    assert result["verified"] and result["diagnostics_unavailable"] == ["biome"]
    assert (root / "a.js").read_text() == "second()"


def test_biome_snapshot_and_project_prettier_report_differences(tmp_path, monkeypatch):
    root, local, _ = _stack(tmp_path)
    monkeypatch.setattr(code_checks, "_command", lambda name, root: [name])
    calls = []
    def run(argv, folder):
        calls.append(argv[0])
        path = folder / argv[-1]
        assert root not in path.parents
        text = path.read_text()
        if argv[0] == "prettier":
            assert json.loads(Path(argv[argv.index("--config") + 1]).read_text()) == {"semi": True}
            return SimpleNamespace(returncode=int(not text.strip().endswith(";")))
        assert argv[1] == "lint" and "--reporter=sarif" in argv
        rows = [{"level": "error", "ruleId": "parse", "message": {"text": "unclosed"},
                 "locations": [{"physicalLocation": {"region": {"startLine": i}}}]}
                for i, line in enumerate(text.splitlines(), 1) if line == "("]
        return SimpleNamespace(returncode=int(bool(rows)), stdout=json.dumps({"runs": [{"results": rows}]}))
    monkeypatch.setattr(code_checks, "_run", run)
    first = write(local, root, "main.js", "(")
    assert [r["rule"] for r in first["new_diagnostics"]] == ["parse"]
    assert "prettier" not in calls
    (root / ".prettierrc").write_text('{"semi": true}')
    write(local, root, "main.js", "ok();")
    assert write(local, root, "main.js", "ok()")["new_diagnostics"][0]["rule"] == "format"
    assert (root / "main.js").read_text() == "ok()"
    write(local, root, "main.js", "(")
    assert "new_diagnostics" not in write(local, root, "main.js", "\n(")


def test_executable_project_format_config_is_not_run_on_save(tmp_path, monkeypatch):
    root, local, _ = _stack(tmp_path)
    (root / "prettier.config.cjs").write_text("throw Error()")
    monkeypatch.setattr(code_checks, "_command", lambda name, root: [name] if name == "prettier" else None)
    monkeypatch.setattr(code_checks, "_run", lambda *a: pytest.fail("설정 코드 실행"))
    result = write(local, root, "note.md", "text")
    assert result["diagnostics_unavailable"] == ["prettier"] and result["verified"]


def test_middle_selection_cannot_hide_failure_in_declared_command(tmp_path, monkeypatch):
    root, local, _ = _stack(tmp_path)
    # 설치 없이 선택기의 입출력 계약을 재현한다. 마지막 걸음은 실제 pytest가 두 시험을 모두 돈다.
    (root / "conftest.py").write_text(
        "import os\nfrom pathlib import Path\n"
        "def pytest_addoption(parser): parser.addoption('--testmon', action='store_true')\n"
        "def pytest_collection_modifyitems(config, items):\n"
        "    if config.getoption('--testmon'):\n"
        "        Path(os.environ['TESTMON_DATAFILE']).touch()\n"
        "        items[:] = [i for i in items if i.name == 'test_green']\n")
    (root / "test_example.py").write_text("def test_green(): pass\ndef test_red(): assert False\n")
    monkeypatch.setattr(code_checks.importlib.util, "find_spec", lambda name: True)
    monkeypatch.delenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", raising=False)
    args = {"path": str(root), "command": ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_example.py"]}
    part = local.run_project_command({**args, "intermediate": True})
    assert part["intermediate_passed"] and part["exit_code"] == 0 and part["test_selection"] == "testmon" and not part["verified"]
    assert list((tmp_path / "data" / "testmon").glob("*.db")) and not list(root.glob(".testmon*"))
    steps = [{"tool": "local_run_project_command", "arguments": args, "ok": True, "evidence": part}]
    assert not declared_check_is_current(steps, " ".join(args["command"]), str(root))
    full = local.run_project_command({**args, "__declared_check": True, "intermediate": True})
    assert full["command"] == args["command"] and full["exit_code"] == 1 and not full["verified"]
    assert "test_red" in full["stdout"] and "test_selection" not in full


def test_testmon_absent_or_cache_inside_repo_runs_original(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    cmd = [sys.executable, "-m", "pytest"]
    monkeypatch.setattr(code_checks.importlib.util, "find_spec", lambda name: None)
    assert not code_checks.testmon_database(cmd, root, root, tmp_path / "data", {})
    monkeypatch.setattr(code_checks.importlib.util, "find_spec", lambda name: True)
    assert not code_checks.testmon_database(cmd, root, root, root / "data", {})
    assert not (root / "data").exists()
