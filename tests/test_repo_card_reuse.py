import ast
import sqlite3
from unittest.mock import Mock

from alture_jarvis.code_index import CodeIndex


def test_repeated_card_reuses_only_graph_and_tracks_external_edits(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    first = root / "one.py"
    first.write_text('"""Index card."""\ndef unique_func(): pass\n', encoding="utf8")
    (root / "two.py").write_text("unique_func()\n", encoding="utf8")
    index = CodeIndex(tmp_path / "store")
    index.refresh(root)
    build = Mock(wraps=index._reference_graph)
    search = Mock(wraps=index.search_chunks)
    monkeypatch.setattr(index, "_reference_graph", build)
    monkeypatch.setattr(index, "search_chunks", search)
    assert index.repo_card(root, "first")
    assert index.repo_card(root, "second")
    assert build.call_count == 1
    assert [call.args[1] for call in search.call_args_list] == ["first", "second"]
    with sqlite3.connect(index._database_path(root)) as writer:
        writer.execute("DELETE FROM chunks")
        writer.rollback()
    assert index.repo_card(root) and build.call_count == 1
    # A legacy process can update chunks directly, without notifying this instance.
    with sqlite3.connect(index._database_path(root)) as writer:
        writer.execute("DELETE FROM chunks")
        for tokenizer in CodeIndex.FTS_TOKENIZERS:
            writer.execute(f"DELETE FROM chunk_fts_{tokenizer}")
    assert index.repo_card(root) == ""
    assert build.call_count == 2
    first.write_text('"""Replacement chapter."""\ndef changed_func(): pass\n', encoding="utf8")
    CodeIndex(index.storage_root).refresh(root)
    assert "Replacement chapter" in index.repo_card(root)
    assert build.call_count == 3


def test_empty_or_mismatched_vector_index_needs_no_embedding(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "one.py").write_text('"""A vector candidate."""', encoding="utf8")
    index = CodeIndex(tmp_path / "store")
    index.refresh(root)
    embed = Mock(return_value=[[1.0, 0.0]])
    monkeypatch.setattr(index, "_embed", embed)
    assert index.semantic_search(root, "candidate") == []
    embed.assert_not_called()
    with sqlite3.connect(index._database_path(root)) as db:
        index._ensure_embed_table(db)
        db.execute("INSERT INTO chunk_vectors SELECT id, ?, ? FROM chunks LIMIT 1",
                   ("some-other-model", index._pack([1.0, 0.0])))
    assert index.semantic_search(root, "candidate") == []
    embed.assert_not_called()
    with sqlite3.connect(index._database_path(root)) as db:
        db.execute("UPDATE chunk_vectors SET model=?", (index.EMBED_MODEL,))
    assert index.semantic_search(root, "candidate")[0]["path"] == "one.py"
    embed.assert_called_once()


def test_card_during_another_writers_commit_uses_one_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "one.py").write_text('"""Before edit."""\ndef shared_name(): pass\n', encoding="utf8")
    (root / "two.py").write_text("shared_name()\n", encoding="utf8")
    index = CodeIndex(tmp_path / "store")
    index.refresh(root)
    original = index._reference_graph

    def commit_before_graph_read(db):
        with sqlite3.connect(index._database_path(root)) as writer:
            writer.execute("UPDATE chunks SET doc='After edit.' WHERE kind='module'")
        # A committed write from the second connection cannot split this card in two.
        assert db.execute("SELECT doc FROM chunks WHERE kind='module'").fetchone() == ("Before edit.",)
        return original(db)

    with monkeypatch.context() as patcher:
        patcher.setattr(index, "_reference_graph", commit_before_graph_read)
        assert "Before edit." in index.repo_card(root)
    assert "After edit." in index.repo_card(root)


def test_old_index_without_revision_can_read_and_then_upgrade(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "one.py").write_text('"""Existing module."""', encoding="utf8")
    index = CodeIndex(tmp_path / "store")
    index.refresh(root)
    with sqlite3.connect(index._database_path(root)) as db:
        for event in ("INSERT", "UPDATE", "DELETE"):
            db.execute(f"DROP TRIGGER IF EXISTS graph_changed_{event}")
        db.execute("DROP TABLE index_meta")
    assert "Existing module." in index.repo_card(root)
    index.refresh(root)
    build = Mock(wraps=index._reference_graph)
    monkeypatch.setattr(index, "_reference_graph", build)
    assert index.repo_card(root) == index.repo_card(root)
    build.assert_called_once()


def test_changed_python_parsed_once_including_invalid_source(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    valid = '"""Single parse."""\ndef example(): return 12\n'
    invalid = "def unfinished(\n"
    (root / "one.py").write_text(valid, encoding="utf8")
    (root / "two.py").write_text(invalid, encoding="utf8")
    parse = Mock(wraps=ast.parse)
    monkeypatch.setattr(ast, "parse", parse)
    index = CodeIndex(tmp_path / "store")
    assert index.refresh(root)["updated_files"] == 2
    for source in (valid, invalid):
        assert sum(call.args[0] == source for call in parse.call_args_list) == 1
    with sqlite3.connect(index._database_path(root)) as db:
        assert db.execute("SELECT 1 FROM chunks WHERE symbol='example'").fetchone()
        assert db.execute("SELECT 1 FROM chunks WHERE path='two.py' AND text LIKE '%unfinished%'").fetchone()
