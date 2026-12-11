from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from contextlib import nullcontext

import httpx
import pytest

from alture_jarvis import ollama_qwen4
from alture_jarvis.config import JarvisConfig
from alture_jarvis.model_setup import SetupService, read_selection
from alture_jarvis.setup_profile import catalog_view


def test_apply_keeps_selected_model_and_window_even_with_cpu_spill(tmp_path, monkeypatch):
    from alture_jarvis import model_setup

    calls = []

    def bench(_url, tag, ctx, **_kwargs):
        calls.append((tag, ctx))
        return {"ok": True, "tokens_per_sec": 7.5, "load_sec": 1}

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    service = SetupService(config, get=lambda _url: {}, post=lambda *_args: {})
    monkeypatch.setattr(model_setup, "micro_bench", bench)
    monkeypatch.setattr(service, "settle_mtp", lambda *_args: {})
    monkeypatch.setattr(service, "_unload", lambda _tag: None)
    monkeypatch.setattr(service, "gpu_offload", lambda _tag: {
        "gpu_share": 0.78, "size": 10 * 2**30, "size_vram": 8 * 2**30,
    })
    result = service.apply("qwen3.5-4b", 32768, eyes=True)
    assert result["ok"], result
    assert calls == [(read_selection(config.data_dir)["chat_model"], 32768)]
    assert result["selection"]["chat_model"] == "qwen3.5:4b"
    assert result["bench"]["tokens_per_sec"] == 7.5
    assert result["spill"]["cpu_gib"] == 2


def test_card_only_estimate_does_not_hide_catalog_model():
    row = next(row for row in catalog_view({
        "gpus": [{"vendor": "nvidia", "vram_total_gb": 6, "vram_used_gb": 1}],
        "ram_gb": 32, "ram_free_gb": 25,
    }) if row["key"] == "qwen4-35b-a3b-ollama")
    assert not row["fits"]
    assert row["largest_fitting_ctx"]
    assert row["spill_possible"]


def test_real_combined_memory_failure_keeps_selection(tmp_path, monkeypatch):
    from alture_jarvis import model_setup

    calls = []
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    service = SetupService(config, get=lambda _url: {}, post=lambda *_args: {})
    monkeypatch.setattr(service, "settle_mtp", lambda *_args: {})
    monkeypatch.setattr(model_setup, "gpu_users", lambda: {})

    def bench(_url, tag, ctx, **_kwargs):
        calls.append((tag, ctx))
        return {"ok": False, "error": "model requires more system memory than is available"}

    monkeypatch.setattr(model_setup, "micro_bench", bench)
    monkeypatch.setattr(service, "_way_out", lambda _key: {"smaller": {"model_key": "qwen3.5-2b"}})
    result = service.apply("qwen3.5-4b", 32768, eyes=True)
    assert result["error"] == "model_out_of_memory"
    assert result["way_out"]["smaller"]["model_key"] == "qwen3.5-2b"
    assert calls == [("qwen3.5:4b", 32768)]
    assert read_selection(config.data_dir) is None


@pytest.mark.parametrize("corrupt", [False, True])
def test_native_import_checks_pins_and_preserves_original_split_names(tmp_path, monkeypatch, corrupt):
    content = (b"GGUF part one", b"GGUF part two")
    shards = tuple(replace(shard, size=len(raw), sha256=sha256(raw).hexdigest())
                   for shard, raw in zip(ollama_qwen4.SHARDS, content))
    monkeypatch.setattr(ollama_qwen4, "SHARDS", shards)
    monkeypatch.setattr(ollama_qwen4, "_source", lambda _data, shard: nullcontext(
        BytesIO(b"X" + content[0][1:] if corrupt else content[0]) if shard == shards[0] else BytesIO(content[1])))
    transferred = []
    created = []

    def serve(request):
        if request.method == "HEAD":
            return httpx.Response(404)
        transferred.append((request.url.path.rsplit("/", 1)[-1], request.read()))
        return httpx.Response(201)

    def create(_url, payload):
        created.append(payload)
        yield {"status": "success"}

    monkeypatch.setattr(ollama_qwen4.engine_http, "client", lambda *_args, **_kw:
                        httpx.Client(transport=httpx.MockTransport(serve)))
    if corrupt:
        with pytest.raises(RuntimeError, match="asset_hash_mismatch"):
            ollama_qwen4.import_shards("http://127.0.0.1:11436", tmp_path, create, lambda *_args: None)
        assert not created
    else:
        ollama_qwen4.import_shards("http://127.0.0.1:11436", tmp_path, create, lambda *_args: None)
        files = {shard.name: f"sha256:{shard.sha256}" for shard in shards}
        assert transferred == list(zip(files.values(), content))
        assert created == [{"model": ollama_qwen4.TAG, "files": files, "stream": True}]
