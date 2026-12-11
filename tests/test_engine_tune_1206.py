"""엔진 기본값, 조용한 측정, 호환성·복귀 경계의 회귀."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from alture_jarvis import engine_runtime as er
from alture_jarvis import engine_assets as ea


def test_fit_and_manual_placements_are_mutually_exclusive(tmp_path):
    from dataclasses import replace

    with pytest.raises(ValueError):
        er.engine_argv("engine", "model", replace(er.SMALL, auto_fit=True), tmp_path)


def test_card_ram_and_commit_gate():
    assert er.profile_problem(er.SMALL, 12288, 1875, 16, 24) == "vram"
    assert er.profile_problem(er.SMALL, 12288, 1000, 16, 8) == "commit"
    assert er.profile_problem(er.SMALL_28, 12288, 1875, 16, 16) is None
    assert er.profile_problem(er.SMALL, 12288, 1000, 10, 40) == "ram"


def test_component_manifest_rejects_same_size_runtime_replacement(tmp_path, monkeypatch):
    monkeypatch.setattr(ea, "REQUIRED_RUNTIME", (ea.SERVER,))
    assets = ea.EngineAssets(tmp_path, assets=())
    binary = assets.root / "bin" / ea.SERVER
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"aaa")
    meta = {"size": 3, "sha256": hashlib.sha256(b"aaa").hexdigest()}
    assets.receipt.write_text(json.dumps({"assets": {}, "runtime": {ea.SERVER: 3}}), encoding="utf8")
    assets.component.write_text(json.dumps(assets.component_document({ea.SERVER: meta})), encoding="utf8")
    assert assets.verify_runtime()
    binary.write_bytes(b"bbb")
    assert not assets.verify_runtime()


def test_tune_needs_replicates_clear_win_and_prefill_guard():
    from alture_jarvis.engine_tune import choose

    fit = lambda gen, pre: {"tokens_per_sec": gen, "prefill_tps": pre}
    base = [fit(38, 450), fit(40, 465)]
    assert choose([base, [fit(100, 500)]]) == 0
    assert choose([base, [fit(42, 455), fit(41, 450)]]) == 0
    assert choose([base, [fit(56, 255), fit(58, 270)]]) == 0
    assert choose([base, [fit(56, 540), fit(58, 530)]]) == 1


def test_tune_key_invalidates_for_gpu_driver_model_and_binary(tmp_path):
    from alture_jarvis.engine_tune import TuneCache, tune_key

    base = tune_key("gpu", "551.61", "gguf0", "runtime0", [er.SMALL, er.SMALL_28])
    cache = TuneCache(tmp_path)
    cache.save(base, 1, "faster", [])
    assert cache.load(base, 2)["selected"] == 1
    for changed in (("gpu2", "551.61", "gguf0", "runtime0"),
                    ("gpu", "551.62", "gguf0", "runtime0"),
                    ("gpu", "551.61", "gguf1", "runtime0"),
                    ("gpu", "551.61", "gguf0", "runtime1")):
        assert cache.load(tune_key(*changed, [er.SMALL, er.SMALL_28]), 2) is None
    assert cache.load(base, 1) is None


def test_engine_model_wizard_dispatches_to_existing_calls():
    from alture_jarvis.model_setup import SetupService
    from alture_jarvis.model_catalog import QWEN4

    setup = object.__new__(SetupService)
    setup.config = SimpleNamespace(satellite_mode="brain")
    setup.engine_bench = lambda retune=False: {"ok": True, "retune": retune}
    setup.engine_pull = lambda apply: {"ok": True, "apply": apply}
    assert setup.benchmark(QWEN4.key, retune=True) == {"ok": True, "retune": True}
    assert setup.start_pull(QWEN4.key, 65536) == {"ok": True, "apply": True}


def test_failed_desktop_engine_restores_ollama_route_without_saving_preference(tmp_path, monkeypatch):
    from alture_jarvis import engine_api as api
    from alture_jarvis.config import JarvisConfig

    cfg = JarvisConfig(data_dir=tmp_path, ollama_base_url="http://localhost:11434")
    keeper = SimpleNamespace(enabled=True, pause_for_engine=lambda: True)
    runtime = SimpleNamespace(config=cfg, ollama_keeper=keeper, setup_service=SimpleNamespace())
    ctrl = api.EngineSettings(runtime)
    monkeypatch.setattr(api, "_select", lambda mode: None)
    monkeypatch.setattr(er, "configure", lambda c: setattr(c, "ollama_base_url", er.BRIDGE_URL))
    ctrl.route()
    svc = ctrl.service
    ctrl.fallback(svc, "엔진 기동 실패")
    assert ctrl.service is None
    assert ctrl.fallback_error == "엔진 기동 실패"
    assert cfg.ollama_base_url == "http://localhost:11434"


def test_native_timings_use_the_existing_wizard_bench():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from alture_jarvis.engine_tune import TuneProbe

    observed = []

    class Stub(BaseHTTPRequestHandler):
        def do_POST(self):
            observed.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            payload = json.dumps({"content": "1, 2, 3", "timings": {"predicted_n": 32, "predicted_ms": 800,
                                  "prompt_n": 250, "prompt_ms": 500}}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Stub) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            result = TuneProbe().run(server.server_port, er.MODEL, 65536, 0, 0)
        finally:
            server.shutdown()
            thread.join()
    assert result["ok"] and result["tokens_per_sec"] == 40 and result["prefill_tps"] == 500
    path, body = observed[0]
    assert path == "/completion" and body["n_predict"] == 32 and not body["cache_prompt"]


