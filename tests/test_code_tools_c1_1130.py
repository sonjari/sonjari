import json
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from alture_jarvis import code_search, code_syntax
from test_local_project_command import _stack


def test_rg_uses_allowed_files_and_preserves_mixed_text_and_nfd(tmp_path, monkeypatch):
    root, local, _ = _stack(tmp_path)
    for i in range(20):
        (root / f"n{i}.txt").write_text("other")
    leaf = root / unicodedata.normalize("NFD", "달력.txt")
    leaf.write_bytes("처음 갂한\n".encode() + "둘째 갂한\n".encode("cp949"))
    for name in (".env", "credentials/private.txt", "node_modules/file.txt", ".git/internal.txt"):
        file = root / name
        file.parent.mkdir(exist_ok=True)
        file.write_text("갂한", encoding="utf-8")
    binary = code_search.executable("rg")
    if not binary:
        pytest.skip("rg 없음")
    calls = []
    run = code_search.subprocess.run
    def record(argv, **kwargs):
        calls.append([kwargs["cwd"] / p for p in argv[argv.index("--") + 1:]])
        return run(argv, **kwargs)
    monkeypatch.setattr(code_search.subprocess, "run", record)
    args = {"path": str(root), "pattern": "갂한", "context": 1}
    result = local.grep_files(args)
    assert calls and all(Path(p).parent == root and Path(p).suffix == ".txt" for batch in calls for p in batch)
    assert [(h["path"], h["line"]) for h in result["items"]] == [(str(leaf), 1), (str(leaf), 2)]
    leaf.write_bytes("처음 ".encode() + "갂한".encode("cp949"))
    assert local.grep_files({**args, "pattern": "처음 갂한"})["count"] == 1
    leaf.write_bytes("처음 갂한\n".encode() + "둘째 갂한\n".encode("cp949"))
    monkeypatch.setattr(code_search, "executable", lambda *a: None)
    assert local.grep_files(args) == result


def test_python_only_pattern_uses_decoder_without_rg(tmp_path, monkeypatch):
    root, local, _ = _stack(tmp_path)
    (root / "a.txt").write_bytes("이름=갂한".encode("cp949"))
    monkeypatch.setattr(code_search, "executable", lambda *a: pytest.fail("Python 정규식"))
    assert local.grep_files({"path": str(root), "pattern": "(?<=이름=)갂한"})["count"] == 1
    with pytest.raises(ValueError, match="bad_pattern"):
        local.grep_files({"path": str(root), "pattern": "("})


@pytest.mark.parametrize("language,ext,body", [
    ("javascript", "js", "function target() {\n  return 1;\n}"),
    ("typescript", "ts", "const target = (): number => {\n  return 1;\n};"),
    ("java", "java", "class X { void target() {\n}\n}"),
    ("csharp", "cs", "class X { public void target() {\n}\n}"),
    ("go", "go", "package x\nfunc target() int {\nreturn 1\n}"),
    ("rust", "rs", "fn target() -> i32 {\n 1\n}"),
    ("cpp", "cpp", "int target() {\nreturn 1;\n}"),
])
def test_symbols_use_language_facts_and_mark_references(tmp_path, language, ext, body):
    if not code_syntax.available(language):
        pytest.skip(f"{language} 문법 없음")
    root, local, _ = _stack(tmp_path)
    (root / ("main." + ext)).write_text(body, encoding="utf-8")
    (root / "other.py").write_text("target()\n")
    (root / "secrets").mkdir()
    (root / "secrets" / "private.py").write_text("def target(): pass")
    result = local.find_symbol({"path": str(root), "symbol": "target"})
    assert len(result["definitions"]) == 1
    row = result["definitions"][0]
    assert row["end_line"] > row["line"]
    assert [(r["file"], r["candidate"]) for r in result["references"]] == [("other.py", True)]


def test_ast_zero_invalid_unavailable_and_multiline(tmp_path, monkeypatch):
    root, local, _ = _stack(tmp_path)
    (root / "sample.py").write_text("f(\n  1)\n")
    args = {"path": str(root), "ast": "python", "pattern": "f($A)"}
    monkeypatch.setattr(code_search, "executable", lambda *a: None)
    with pytest.raises(ValueError, match="ast_grep_unavailable"):
        local.grep_files(args)
    monkeypatch.setattr(code_search, "executable", lambda *a: "ast-grep")
    def run(argv, **kwargs):
        assert "--stdin" in argv and argv[-1] == args["pattern"] and kwargs["cwd"] != str(root)
        if args["pattern"] == "invalid(":
            return SimpleNamespace(returncode=8, stderr=b"invalid pattern", stdout=b"")
        if kwargs["input"] and args["pattern"] == "f($A)":
            out = [{"text": "f(\n  1)", "range": {"start": {"line": 0}}}]
            return SimpleNamespace(returncode=0, stderr=b"", stdout=json.dumps(out).encode())
        return SimpleNamespace(returncode=1, stderr=b"", stdout=b"")
    monkeypatch.setattr(code_search.subprocess, "run", run)
    assert local.grep_files(args)["items"][0]["line"] == 1
    args["pattern"] = "g($A)"
    assert local.grep_files(args)["count"] == 0
    args["pattern"] = "invalid("
    with pytest.raises(ValueError, match="ast_search_failed"):
        local.grep_files(args)
