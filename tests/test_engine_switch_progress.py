import hashlib
from types import SimpleNamespace

from fastapi.testclient import TestClient

from alture_jarvis import engine_api as api, engine_runtime as er
from alture_jarvis.config import JarvisConfig


def test_identity_reports_actual_bytes_across_both_shards(tmp_path):
    first = tmp_path / "m-00001-of-00002.gguf"
    second = tmp_path / "m-00002-of-00002.gguf"
    a, b = b"a" * (4 * 1024**2 + 3), b"b"
    first.write_bytes(a)
    second.write_bytes(b)
    events = []
    result = er.model_identity(first, lambda *event: events.append(event))
    total = len(a) + len(b)
    hashes = [hashlib.sha256(buf).hexdigest() for buf in (a, b)]
    assert result == (hashes[0][:16], hashlib.sha256("".join(hashes).encode()).hexdigest()[:16], total)
    assert events == [("verify_model", n, total) for n in (0, 4 * 1024**2, len(a), total)]


def test_progress_route_auth_and_offline(tmp_path):
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path/"data", output_dir=tmp_path/"out",
                       control_token="fixture", voice_enabled=False, camera_enabled=False)
    with TestClient(api.create_app(cfg, start_services=False), client=("127.0.0.1", 50000)) as client:
        assert client.get("/v1/engine/progress").status_code == 401
        response = client.get("/v1/engine/progress", headers={"X-JARVIS-TOKEN":"fixture"})
        assert response.json() == {"stage": "off"}


def test_progress_during_switch_does_not_take_switch_lock(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path, ollama_num_ctx=131072, model_num_ctx={})
    control = api.EngineSettings(SimpleNamespace(config=config))
    control.lock = None  # Polling must still work while switch() owns its lock.
    svc = control.service = er.EngineService(config)
    svc._progress("verify_model", 512, 1024)
    assert control.progress() == {"stage": "verify_model", "read_bytes": 512, "total_bytes": 1024}
    svc._progress("load_engine")
    assert control.progress() == {"stage": "load_engine"}
    svc._progress("ready")
    svc.ready.set()
    assert control.progress() == {"stage": "ready"}
    svc.ready.clear()
    assert control.progress() == {"stage": "starting"}
    svc.stop_event.set()
    assert control.progress() == {"stage": "restoring_ollama"}
