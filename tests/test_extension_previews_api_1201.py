"""확장 미리보기 API (12-01): 문서\Sonjari\extensions 아래만 · 정적 검사만 · 「허용」은 늘 꺼짐(대표 결정 가)."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "extensions"


def _client(tmp_path, monkeypatch):
    from alture_jarvis.api import create_app
    from alture_jarvis.config import JarvisConfig
    docs = tmp_path / "docs"
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                       documents_dir=docs, control_token="t")
    return TestClient(create_app(cfg, start_services=False)), docs


def test_lists_only_extension_folder_and_never_allows(tmp_path, monkeypatch):
    client, docs = _client(tmp_path, monkeypatch)
    target = docs / "extensions" / "python-text-count" / "1.0.0"
    shutil.copytree(EXAMPLES / "python-text-count" / "1.0.0", target)
    body = client.get("/v1/extensions/previews", headers={"X-Jarvis-Token": "t"}).json()
    assert body["can_allow"] is False and body["isolation_proven"] is False
    assert len(body["extensions"]) == 1
    row = body["extensions"][0]
    assert row["execution"] == "not_run" and row["status"] == "preview"
    assert row["folder"] == str(target)


def test_empty_when_no_folder_and_needs_token(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    assert client.get("/v1/extensions/previews").status_code == 401
    assert client.get("/v1/extensions/previews", headers={"X-Jarvis-Token": "t"}).json()["extensions"] == []
