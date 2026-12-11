"""Qwen4 preview uses the pinned Unsloth shards and rejects unsupported Ollama versions."""
from __future__ import annotations

from alture_jarvis import model_catalog, ollama_qwen4
from alture_jarvis.model_catalog import EXTERNAL_BY_TIER, by_key, ollama_at_least


def test_catalog_has_qwen4_on_ollama_as_unmeasured_trial():
    model = by_key("qwen4-35b-a3b-ollama")
    assert model is not None and model.ollama_tag == ollama_qwen4.TAG and model.engine == "ollama"
    view = model.public()
    assert view["status"] == "external" and view["vram_measured"] is False   # 화면이 「추정 · 미검증」으로
    assert view["min_ollama"] == "0.40.21"
    assert "시험판" in model.name and "시험판" in model.caution
    assert all("qwen4-35b-a3b-ollama" not in keys for keys in EXTERNAL_BY_TIER.values())   # 저절로 권하지 않는다


def test_version_compare():
    assert ollama_at_least("0.40.21", "0.40.21")
    assert ollama_at_least("0.40.22-rc0", "0.40.21")
    assert ollama_at_least("v0.41.0", "0.40.21")
    assert ollama_at_least("1.0", "0.40.21")
    assert not ollama_at_least("0.40.20", "0.40.21")
    assert not ollama_at_least("0.40.13", "0.40.21")
    assert not ollama_at_least("", "0.40.21")
    assert not ollama_at_least("unknown", "0.40.21")


def _setup(tmp_path, version, pulls):
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.model_setup import SetupService as ModelSetup

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    def get(url):
        if url.endswith("/api/version"):
            return {"version": version} if version is not None else None
        return {}
    def stream(url, body, *a, **k):
        pulls.append(body["model"])
        return iter([{"status": "success"}])
    return ModelSetup(config, get=get, stream=stream, post=lambda *a, **k: {})


def test_old_ollama_is_refused_before_any_download(tmp_path, monkeypatch):
    pulls: list[str] = []
    setup = _setup(tmp_path, "0.40.13", pulls)
    result = setup.start_pull("qwen4-35b-a3b-ollama")
    assert result == {"ok": False, "error": "ollama_too_old", "need": "0.40.21", "have": "0.40.13"}
    assert pulls == []


def test_unknown_version_is_refused_and_new_version_imports_pinned_shards(tmp_path, monkeypatch):
    pulls: list[str] = []
    setup = _setup(tmp_path, None, pulls)
    assert setup.start_pull("qwen4-35b-a3b-ollama")["error"] == "ollama_too_old"
    monkeypatch.setattr(ollama_qwen4, "import_shards", lambda *_: pulls.append(ollama_qwen4.TAG))
    setup2 = _setup(tmp_path, "0.40.21", pulls)
    assert setup2.start_pull("qwen4-35b-a3b-ollama")["ok"] is True
    import time
    for _ in range(50):
        if pulls:
            break
        time.sleep(0.02)
    assert pulls == [ollama_qwen4.TAG]


def test_models_without_a_minimum_never_ask_the_version(tmp_path):
    asked: list[str] = []
    setup = _setup(tmp_path, "0.1.0", [])
    original = setup._get
    setup._get = lambda url: (asked.append(url), original(url))[1]
    setup.start_pull("qwen3.5-9b")
    assert not any(u.endswith("/api/version") for u in asked)
    assert model_catalog.by_key("qwen3.5-9b").min_ollama == ""
