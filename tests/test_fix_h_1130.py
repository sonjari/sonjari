"""편집 실패 뒤에는 방금 본 범위만 되살린다."""
import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.local_computer import LocalComputerTools


@pytest.fixture
def failed_edit(tmp_path, monkeypatch):
    work = tmp_path / "workspace"
    work.mkdir()
    tools = LocalComputerTools(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data",
                                            local_file_allowed_roots=str(work), local_read_roots=str(tmp_path)))
    tools.authorize_code_workspace("edit", str(work))
    path = work / "sample.txt"
    path.write_bytes(b"head\r\ntail\r\n")
    args = {"path": str(path), "__job_id": "edit"}
    calls = []
    monkeypatch.setattr("alture_jarvis.local_computer.scout_find_anchor",
                        lambda *a, **kw: calls.append(1) or "")
    with pytest.raises(ValueError, match="old_text_not_found"):
        tools.apply_edit(dict(args, old="absent block", new="value"))
    return tools, args, path, calls


def test_recover_moved_range_after_read(failed_edit):
    tools, args, path, _ = failed_edit
    path.write_bytes(b"intro\r\n" + path.read_bytes())
    span = dict(args, line_start=2, line_end=3)
    with pytest.raises(ValueError, match="edit_reread_required"):
        tools.apply_edit(dict(span, first_line="head", new="changed"))
    tools.read_text_file(span)
    tools.apply_edit(dict(span, first_line="head", new="changed"))
    assert path.read_bytes() == b"intro\r\nchanged\r\n"


@pytest.mark.parametrize("after", [b"head\r\nother\r\n", b"head\r\ntail\r\nhead\r\ntail\r\n"])
def test_recovery_refuses_changed_or_ambiguous_range(failed_edit, after):
    tools, args, path, _ = failed_edit
    span = dict(args, line_start=1, line_end=2)
    tools.read_text_file(span)
    path.write_bytes(after)
    with pytest.raises(ValueError, match="edit_reread_required|old_text_not_unique"):
        tools.apply_edit(dict(span, first_line="head", new="changed"))
    assert path.read_bytes() == after


def test_identical_failed_retry_skips_scout_and_leaves_file(failed_edit):
    tools, args, path, calls = failed_edit
    with pytest.raises(ValueError, match="local_read_text_file"):
        tools.apply_edit(dict(args, old="absent block", new="value"))
    assert calls == [1]
    with pytest.raises(ValueError, match="edit_reread_required"):
        tools.write_file(dict(args, content="whole replacement"))
    assert path.read_bytes() == b"head\r\ntail\r\n"


def test_change_between_edit_and_commit_is_preserved(failed_edit, monkeypatch):
    tools, args, path, _ = failed_edit
    span = dict(args, line_start=1, line_end=2)
    tools.read_text_file(span)
    commit = tools._commit_bytes

    def commit_after_other_writer(*args, **kwargs):
        path.write_bytes(b"head\r\nother writer\r\n")
        return commit(*args, **kwargs)

    monkeypatch.setattr(tools, "_commit_bytes", commit_after_other_writer)
    with pytest.raises(ValueError, match="edit_reread_required"):
        tools.apply_edit(dict(span, first_line="head", new="changed"))
    assert path.read_bytes() == b"head\r\nother writer\r\n"
