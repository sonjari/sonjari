import threading
from unittest.mock import Mock

import pytest

from alture_jarvis.code_index import CodeIndex
from alture_jarvis.repo_targets import TARGET_CARD_HEAD, first_read_card


def test_relative_path_uses_current_worktree_and_requires_every_file(tmp_path):
    folder = tmp_path / "sub folder"
    folder.mkdir()
    file = folder / "실험.py"
    file.write_text("pass")
    prompt = "여기서 `sub folder/실험.py` 파일 고쳐줘"
    assert "sub folder/실험.py" in first_read_card(tmp_path, prompt)
    assert not first_read_card(tmp_path, prompt + " and src/missing.py")
    assert not first_read_card(tmp_path, prompt + " 그리고 저장소 전체 영향 범위도 조사해")
    file.unlink()
    assert not first_read_card(tmp_path, prompt)


def test_lookup_reports_only_unique_definitions_and_current_line(tmp_path):
    p = tmp_path / "a.py"
    p.write_text('"""\ndef exact_name():\n"""\nclass Test:\n    async def exact_name(self): pass\n')
    ask = "`exact_name` 함수 위치"
    assert "a.py:5" in first_read_card(tmp_path, ask)
    p.write_text("\n" + p.read_text())
    assert "a.py:6" in first_read_card(tmp_path, ask)
    d = tmp_path / "sub"
    d.mkdir()
    (d / "a.py").write_text("def exact_name(): pass\n")
    assert not first_read_card(tmp_path, ask)
    assert not first_read_card(tmp_path, "a.py 수정")
    assert first_read_card(tmp_path, "./a.py 확인").startswith(TARGET_CARD_HEAD)
    assert not first_read_card(tmp_path, "not_present()")
    assert not first_read_card(tmp_path, ask, budget=0)


@pytest.mark.parametrize("name", ["../secret.py", ".git/private.py", "ignored/m.py", "sub/credentials.json",
                                  "https://example.org/sub/m.py", "C:/temp/org.py"])
def test_excluded_paths_do_not_become_first_reads(tmp_path, name):
    (tmp_path / ".gitignore").write_text("ignored/")
    for d, f in [(".git", "private.py"), ("ignored", "m.py"), ("sub", "credentials.json")]:
        (tmp_path / d).mkdir()
        (tmp_path / d / f).write_text("pass")
    assert not first_read_card(tmp_path, f"`{name}`")


def test_scout_keeps_its_full_index(tmp_path):
    from types import SimpleNamespace
    from alture_jarvis.local_computer import LocalComputerTools

    (tmp_path / "sample.py").write_text("pass")
    index = Mock(CARD_BUDGET_SEC=15)
    index.repo_card.return_value = "full card"
    caller = SimpleNamespace(_resolve=lambda *a, **kw: tmp_path, code_index=index,
                             config=SimpleNamespace(code_scout_enabled=True))
    assert LocalComputerTools.repo_card(caller, str(tmp_path), "./sample.py") == "full card"
    index.refresh_if_needed.assert_called_once()
    index.prepare_after_target.assert_not_called()


def test_redirected_file_is_not_selected(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "other.py"
    outside.write_text("def outside_symbol(): pass")
    try:
        (repo / "redirect.py").symlink_to(outside)
    except OSError:
        pytest.skip("file symlinks unavailable")
    assert not first_read_card(repo, "./redirect.py")
    assert not first_read_card(repo, "outside_symbol()")


def test_normal_entry_returns_a_current_path_without_a_foreground_refresh(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from alture_jarvis.local_computer import LocalComputerTools

    root = tmp_path / "repo"
    root.mkdir()
    path = root / "new.py"
    path.write_text('"""New source."""')
    index = CodeIndex(tmp_path / "db")
    prepare = Mock()
    monkeypatch.setattr(index, "prepare_after_target", prepare)
    refresh = Mock(wraps=index.refresh)
    monkeypatch.setattr(index, "refresh", refresh)
    caller = SimpleNamespace(code_index=index, _resolve=lambda *a, **kw: root)
    assert "new.py" in LocalComputerTools.repo_card(caller, str(root), "./new.py")
    prepare.assert_called_once_with(root)
    refresh.assert_not_called()
    path.unlink()
    assert not LocalComputerTools.repo_card(caller, str(root), "./new.py").startswith(TARGET_CARD_HEAD)
    refresh.assert_called_once()


def test_background_refresh_is_shared_and_foreground_waits_for_results(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "test.py").write_text('"""Source."""\ndef target_name(): pass')
    index = CodeIndex(tmp_path / "db")
    entered, release = threading.Event(), threading.Event()
    original = index.refresh

    def slow(*args, **kw):
        entered.set()
        assert release.wait(5)
        return original(*args, **kw)

    refresh = Mock(side_effect=slow)
    monkeypatch.setattr(index, "refresh", refresh)
    index.prepare_after_target(root)
    try:
        assert entered.wait(5)
        index.prepare_after_target(root)
        waited = []
        worker = threading.Thread(target=lambda: waited.append(index.query(root, "target_name")))
        worker.start()
    finally:
        release.set()
    worker.join(10)
    assert waited and waited[0]["repo_map"]["matches"]
    assert refresh.call_count == 1


def test_background_failure_releases_the_root_for_retry(tmp_path, monkeypatch):
    index = CodeIndex(tmp_path / "db")
    refresh = Mock(side_effect=[OSError(), {"updated_files": 1}])
    monkeypatch.setattr(index, "refresh", refresh)
    index.prepare_after_target(tmp_path)
    assert index.refresh_if_needed(tmp_path, budget_sec=15) == {"updated_files": 1}
    assert refresh.call_count == 2
