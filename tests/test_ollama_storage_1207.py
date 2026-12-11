"""받아 둔 모델 정리(2026-12-07) — 묶음 · 비는 크기 · 두 길(공식 문 / 파일) · 막기 · 되돌리기."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from alture_jarvis import ollama_storage
from alture_jarvis.ollama_storage import OllamaStorage, display_name, group_models, short_label

W1, W2, P = "sha256:" + "1" * 64, "sha256:" + "2" * 64, "sha256:" + "9" * 64
CFG_A, CFG_B, CFG_T = "sha256:" + "a" * 64, "sha256:" + "b" * 64, "sha256:" + "c" * 64


def _blob(root: Path, digest: str, size: int) -> Path:
    path = root / "blobs" / digest.replace(":", "-")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def _manifest(root: Path, parts: tuple[str, ...], config: str, layers: list[tuple[str, str]]) -> Path:
    path = root / "manifests" / Path(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "schemaVersion": 2, "config": {"digest": config, "size": 10},
        "layers": [{"mediaType": f"application/vnd.ollama.image.{kind}", "digest": d, "size": 1} for kind, d in layers],
    }), encoding="utf-8")
    return path


@pytest.fixture
def store(tmp_path: Path):
    """A(가중치 W1 + 그림 부속 P) · A 에서 만든 글만 읽기 이름(W1) · B(W2 + P). 개발 PC 의 모양을 줄인 것."""
    root = tmp_path / "models"
    for digest, size in ((W1, 1000), (W2, 700), (P, 50), (CFG_A, 5), (CFG_B, 6), (CFG_T, 7)):
        _blob(root, digest, size)
    _manifest(root, ("registry.ollama.ai", "library", "qwen-a", "9b"), CFG_A, [("model", W1), ("projector", P)])
    _manifest(root, ("registry.ollama.ai", "library", "sonjari-text-qwen-a", "latest"), CFG_T, [("model", W1)])
    _manifest(root, ("hf.co", "someone", "B-GGUF", "B-IQ3.gguf"), CFG_B, [("model", W2), ("projector", P)])
    return root


def _service(root: Path, tmp_path: Path, monkeypatch, *, chat: str = "other:1b", engine: bool = False,
             alive: bool = False, settings: dict[str, str] | None = None, pulls=None, deleted: list | None = None,
             base_url: str = "http://127.0.0.1:11434") -> OllamaStorage:
    values = {"JARVIS_CODE_EMBED_MODEL": "bge-m3", **(settings or {})}
    monkeypatch.setattr(ollama_storage, "setting", lambda name, default="": values.get(name, default))
    config = SimpleNamespace(ollama_base_url="http://127.0.0.1:11437" if engine else base_url,
                             data_dir=str(tmp_path / "data"), model_for=lambda role: chat)
    setup = SimpleNamespace(pulls=lambda: pulls or {})

    def get(url: str):
        if not alive:
            return None
        return {"version": "0.30"} if url.endswith("/api/version") else {"models": []}

    def delete(url: str, name: str) -> int:
        # 공식 문 흉내 — 이름표만 지우고 파일은 남긴다(OLLAMA_NOPRUNE 꼴). 남은 파일은 우리가 치워야 한다.
        deleted.append((url, name))
        for row in ollama_storage.read_manifests(root):
            if row["name"] == name:
                row["path"].unlink()
        return 200

    return OllamaStorage(config, setup=setup, root=root, get=get, delete=delete)


def test_names_follow_ollama():
    assert display_name(("registry.ollama.ai", "library", "qwen3.5", "9b")) == "qwen3.5:9b"
    assert display_name(("registry.ollama.ai", "user", "m", "latest")) == "user/m:latest"
    assert display_name(("hf.co", "u", "R-GGUF", "Q3_K_M")) == "hf.co/u/R-GGUF:Q3_K_M"
    assert short_label("hf.co/u/R-GGUF:File-IQ3.gguf") == "File-IQ3"
    assert short_label("hf.co/u/R-GGUF:Q3_K_M") == "R-GGUF:Q3_K_M"


def test_groups_count_only_bytes_nobody_else_uses(store: Path):
    """이름 하나씩 세면 「글만 읽기」 이름은 0 이다 — 묶음으로 세야 지우면 비는 크기가 나온다. 그림 부속은 B 도 써서 안 빈다."""
    groups = {g["label"]: g for g in group_models(store)}
    a = groups["qwen-a:9b"]
    assert sorted(a["names"]) == ["qwen-a:9b", "sonjari-text-qwen-a:latest"]
    assert a["frees_bytes"] == 1000 + 5 + 7
    assert a["size_bytes"] == 1000 + 50 + 5 + 7
    assert groups["B-IQ3"]["frees_bytes"] == 700 + 6


def test_remove_by_files_when_ollama_is_down(store: Path, tmp_path: Path, monkeypatch):
    """엔진이 켜져 Ollama 가 내려간 때 — 파일로 지운다. 같이 쓰는 그림 부속은 남는다."""
    service = _service(store, tmp_path, monkeypatch, engine=True)
    view = service.view()
    assert view["via"] == "files"
    a = next(g for g in view["groups"] if g["label"] == "qwen-a:9b")
    done = service.remove(a["key"], a["names"])
    assert done == {"ok": True, "removed": a["names"], "freed_bytes": 1012}
    assert not (store / "blobs" / W1.replace(":", "-")).exists()
    assert (store / "blobs" / P.replace(":", "-")).exists()
    assert [row["name"] for row in ollama_storage.read_manifests(store)] == ["hf.co/someone/B-GGUF:B-IQ3.gguf"]
    assert not (store / "manifests" / "registry.ollama.ai" / "library" / "qwen-a").exists()


def test_locked_file_rolls_back_everything(store: Path, tmp_path: Path, monkeypatch):
    """파일 하나라도 잠겨 있으면(돌고 있는 실행기) 옮긴 것을 되돌리고 이름표도 안 지운다 — 반쯤 지운 모델이 없다."""
    service = _service(store, tmp_path, monkeypatch, engine=True)
    a = next(g for g in service.view()["groups"] if g["label"] == "qwen-a:9b")
    real = Path.rename
    # 마지막으로 옮기는 파일을 잠근다 — 앞의 파일들은 이미 옮겨졌으니 되돌리기가 없으면 사라진다.
    last = sorted([W1, CFG_A, CFG_T])[-1].replace(":", "-")

    def rename(self, target):
        if self.name == last:
            raise PermissionError("in use")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    assert service.remove(a["key"], a["names"])["error"] == "in_use"
    monkeypatch.setattr(Path, "rename", real)
    assert len(ollama_storage.read_manifests(store)) == 3
    assert not list((store / "blobs").glob("*sonjari-removing*"))
    assert group_models(store)[0]["frees_bytes"] == 1012


def test_official_delete_then_prune_and_only_local(store: Path, tmp_path: Path, monkeypatch):
    """Ollama 가 답하면 공식 문으로 — 주소는 이 기기. 설정 주소가 집 PC(위성)여도 거기로 보내지 않는다."""
    deleted: list = []
    service = _service(store, tmp_path, monkeypatch, alive=True, deleted=deleted,
                       base_url="http://100.64.0.5:11434")
    b = next(g for g in service.view()["groups"] if g["label"] == "B-IQ3")
    done = service.remove(b["key"], b["names"])
    assert done["ok"] and done["freed_bytes"] == 706
    assert deleted == [("http://127.0.0.1:11434/api/delete", "hf.co/someone/B-GGUF:B-IQ3.gguf")]
    assert not (store / "blobs" / W2.replace(":", "-")).exists()
    assert (store / "blobs" / P.replace(":", "-")).exists()


@pytest.mark.parametrize("kwargs, reason", [
    ({"chat": "sonjari-text-qwen-a"}, "in_use"),
    ({"engine": True, "settings": {"JARVIS_OLLAMA_CHAT_MODEL": "qwen-a:9b"}}, "fallback"),
    ({"settings": {"JARVIS_CODE_EMBED_MODEL": "qwen-a:9b"}}, "embedding"),
])
def test_protected_groups_are_shown_but_not_removed(store: Path, tmp_path: Path, monkeypatch, kwargs, reason):
    service = _service(store, tmp_path, monkeypatch, **kwargs)
    a = next(g for g in service.view()["groups"] if g["label"] == "qwen-a:9b")
    assert a["protected"] == reason
    assert service.remove(a["key"], a["names"]) == {"ok": False, "error": "protected", "reason": reason}
    assert len(ollama_storage.read_manifests(store)) == 3


def test_selection_file_protects_engine_fallback(store: Path, tmp_path: Path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "model_selection.json").write_text(json.dumps({"chat_model": "qwen-a:9b"}), encoding="utf-8")
    from alture_jarvis import model_setup

    monkeypatch.setattr(model_setup, "SELECTION_NAME", "model_selection.json")
    service = _service(store, tmp_path, monkeypatch, engine=True)
    a = next(g for g in service.view()["groups"] if g["label"] == "qwen-a:9b")
    assert a["protected"] == "fallback"


def test_stale_screen_and_pulling_are_refused(store: Path, tmp_path: Path, monkeypatch):
    service = _service(store, tmp_path, monkeypatch, engine=True)
    a = next(g for g in service.view()["groups"] if g["label"] == "qwen-a:9b")
    assert service.remove(a["key"], a["names"][:1])["error"] == "changed"
    assert service.remove("sha256:nope", [])["error"] == "not_found"
    pulling = _service(store, tmp_path, monkeypatch, engine=True, pulls={"x": {"status": "pulling"}})
    assert pulling.view()["busy"] is True
    assert pulling.remove(a["key"], a["names"])["error"] == "pulling"
    assert len(ollama_storage.read_manifests(store)) == 3
