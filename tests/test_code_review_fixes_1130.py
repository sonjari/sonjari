"""코드 도구 별도 검토(generated_reports/fix_all_1130/review_code_out.md) 중 클로드가 고친 것 (11-30).

#1 하위 폴더 검색에서도 저장소 안 실행 파일을 믿지 않음 · #2 인증 설정 파일(.npmrc 등)은 검색 · 읽기에서 뺌
#4 검사기 자식이 출력을 붙잡아도 저장 응답이 매달리지 않음 · #5 멈춘 rg 는 한 번만 · #6 메시지 속 줄 번호가 밀려도 옛 오류
#7 깨진 바이트 앞의 UTF-8 한글을 잃지 않음 · #8 한 파일 401번째 정의도 정의로.
#3(프로젝트 설정이 최종 pytest 를 testmon 으로 고르는 경우)은 그 프로젝트 개발자가 직접 돌려도 같은 동작이라 손대지 않았다.
"""
import os
import subprocess
import sys
import time

import pytest

from alture_jarvis import code_checks, code_search, code_syntax
from test_local_project_command import _stack


def test_executable_inside_the_repository_is_not_trusted_from_a_subfolder(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "src").mkdir()
    tool_dir = repo / "bin"
    tool_dir.mkdir()
    name = "rg.exe" if os.name == "nt" else "rg"
    fake = tool_dir / name
    fake.write_bytes(b"")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tool_dir))
    assert code_search.executable("rg", repo / "src") is None
    assert code_search.executable("rg", repo) is None


def test_credential_config_files_are_left_out_of_search(tmp_path):
    root, local, _ = _stack(tmp_path)
    for i in range(14):
        (root / f"n{i}.txt").write_text("other")
    (root / ".npmrc").write_text("color=false\n")
    (root / ".pypirc").write_text("color=false\n")
    found = local.grep_files({"path": str(root), "pattern": "color"})
    assert found["count"] == 0
    with pytest.raises(Exception):
        local.read_file({"path": str(root / ".npmrc")})


def test_checker_child_holding_output_does_not_hang_the_save(tmp_path):
    started = time.monotonic()
    holder = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)']); "
              "print('done')")
    result = code_checks._run([sys.executable, "-c", holder], tmp_path)
    assert result.returncode == 0 and b"done" in result.stdout
    assert time.monotonic() - started < 3.5
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        code_checks._run([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path)
    assert time.monotonic() - started < 12


def test_stuck_rg_is_tried_once_per_search(tmp_path, monkeypatch):
    for i in range(400):
        (tmp_path / f"f{i:03}.txt").write_text("plain")
    calls = []

    def stuck(argv, **kwargs):
        calls.append(argv)
        raise subprocess.TimeoutExpired(argv, 5)

    monkeypatch.setattr(code_search, "executable", lambda *a: "rg")
    monkeypatch.setattr(code_search.subprocess, "run", stuck)
    allowed = code_search.allowed_files(tmp_path, set(), lambda p: False, set(), 1_000_000)
    import re as _re
    hits, scanned, more = code_search.text_hits(allowed, _re.compile("xyz"), "xyz", 0, tmp_path, 50, 0, 10_000)
    assert hits == [] and len(calls) == 1


def test_line_numbers_inside_a_message_do_not_make_an_old_error_new():
    assert code_checks._same("Redefinition of unused `os` from line 1") == \
        code_checks._same("Redefinition of unused `os` from line 2")
    assert code_checks._same("undefined name `x`") != code_checks._same("undefined name `y`")


def test_broken_byte_does_not_erase_the_korean_before_it():
    assert "한글" in code_search.search_text("한글".encode("utf-8") + b"\xff")
    # CP949 로 쓴 어절에 깨진 바이트가 붙어도 한글을 살린다.
    assert "한글" in code_search.search_text("한글".encode("cp949") + b"\xff")


def test_the_401st_definition_is_still_a_definition():
    source = "\n".join(f"function f{i}() {{ return {i}; }}" for i in range(401))
    found = code_syntax.facts(source, "typescript")
    if found is None:
        pytest.skip("typescript 파서 없음")
    names = {row["name"] for row in found[0]}
    assert "f400" in names and "f0" in names
    # 색인용 덩어리는 예전처럼 400 에서 자른다(본문을 같이 들고 다닌다).
    assert len(code_syntax.chunks(source, "typescript")) <= 400
