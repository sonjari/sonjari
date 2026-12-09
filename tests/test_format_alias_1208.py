"""문서 쓰기의 형식 별명(`markdown` · `word` · `excel`)을 실제 형식으로 받는다 (2026-12-08)."""
from pathlib import Path

from alture_jarvis.config import JarvisConfig
from alture_jarvis.local_computer import LocalComputerTools


def _tools(tmp_path: Path, monkeypatch) -> LocalComputerTools:
    monkeypatch.setattr("alture_jarvis.local_computer.os.startfile", lambda p: None, raising=False)
    return LocalComputerTools(JarvisConfig(
        runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
        documents_dir=tmp_path / "documents", local_computer_enabled=True,
    ))


def test_markdown_alias_writes_an_md_file(tmp_path: Path, monkeypatch) -> None:
    tools = _tools(tmp_path, monkeypatch)
    target = tools.documents_root / "보고서.md"
    tools.write_document_file({"path": str(target), "format": "markdown", "text": "# 제목\n\n본문", "__job_id": "j"})
    assert target.read_text(encoding="utf-8").startswith("# 제목")


def test_excel_alias_writes_xlsx(tmp_path: Path, monkeypatch) -> None:
    tools = _tools(tmp_path, monkeypatch)
    target = tools.documents_root / "표.xlsx"
    tools.write_document_file({"path": str(target), "format": "Excel", "rows": [["도시", "인구"], ["부산", "3,224,242"]],
                          "__job_id": "j"})
    assert target.is_file() and target.read_bytes()[:2] == b"PK"
