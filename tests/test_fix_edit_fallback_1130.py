"""한 호출에 준 대체 줄 번호와 실패 뒤의 재시도를 구분한다."""

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.local_computer import LocalComputerTools


@pytest.fixture
def edit(tmp_path, monkeypatch):
    tools = LocalComputerTools(
        JarvisConfig(
            runtime_root=tmp_path,
            data_dir=tmp_path / "data",
            local_file_allowed_roots=str(tmp_path),
            local_read_roots=str(tmp_path),
        )
    )
    tools.authorize_code_workspace("edit", str(tmp_path))
    path = tmp_path / "sample.txt"
    path.write_bytes(b"first\r\nsecond\r\n")
    monkeypatch.setattr(
        "alture_jarvis.local_computer.scout_find_anchor", lambda *a, **kw: ""
    )
    return (
        tools,
        path,
        {
            "path": str(path),
            "__job_id": "edit",
            "old": "absent block",
            "new": "changed",
            "line_start": 1,
            "line_end": 2,
            "first_line": "first",
        },
    )


def test_first_call_with_a_valid_range_falls_back_immediately(edit):
    tools, path, args = edit
    with pytest.raises(ValueError, match="edit_reread_required"):
        tools.apply_edit(args)
    assert path.read_bytes() == b"first\r\nsecond\r\n"


def test_failed_fallback_requires_reading_both_lines_before_retry(edit):
    tools, path, args = edit
    with pytest.raises(ValueError, match="line_text_changed"):
        tools.apply_edit(dict(args, first_line="other"))
    with pytest.raises(ValueError, match="edit_reread_required"):
        tools.apply_edit(args)
    assert path.read_bytes() == b"first\r\nsecond\r\n"
    tools.read_text_file(
        {key: args[key] for key in ("path", "__job_id", "line_start", "line_end")}
    )
    tools.apply_edit(args)
    assert path.read_bytes() == b"changed\r\n"
