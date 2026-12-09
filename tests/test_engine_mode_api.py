import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from alture_jarvis.config import JarvisConfig
from alture_jarvis.engine_api import EngineSettings, create_app


AUTH = {"X-Jarvis-Token": "fixture"}
PREPARE = "/v1/engine/prepare-mode"
VISIBLE = "/v1/engine/first-visible"


@pytest.fixture
def app_pair(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "ollama")
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                       control_token="fixture", camera_enabled=False, voice_enabled=False)

    def start():
        app = create_app(cfg, start_services=False)
        return TestClient(app), app.state.jarvis.store

    return start, cfg.data_dir / "first_visible.jsonl"


def test_chat_submission_releases_preparation_before_the_worker_runs(app_pair, monkeypatch):
    start, _ = app_pair
    client, store = start()
    runtime = client.app.state.jarvis
    cancel = Mock()
    monkeypatch.setattr(runtime.ollama, "cancel_mode_preparation", cancel)
    with client:
        job = runtime.enqueue("chat", "fixture", {"session_id": "test", "workspace_mode": "cowork"})
        assert store.get_job(job["id"])["status"] == "queued"
        cancel.assert_called_once_with()
        runtime.enqueue("fixture", "other", {})
        cancel.assert_called_once_with()


def intent():
    return {"client_id": str(uuid4()), "sequence": 1, "mode": "cowork"}


def test_prepare_requires_token_and_unavailable_without_engine(app_pair):
    start, path = app_pair
    client, _ = start()
    body = dict(intent(), scope="private-scope", draft="private-draft")
    for headers in [{}, {"X-Jarvis-Token": "other"}]:
        assert client.post(PREPARE, json=body, headers=headers).status_code == 401
    response = client.post(PREPARE, json=body, headers=AUTH)
    assert response.status_code == 202
    assert response.json() == {"state": "unavailable", "mode": "cowork", "sequence": 1}
    assert not path.exists()


def test_prepare_and_visible_reject_bad_wire_values(app_pair):
    start, path = app_pair
    client, _ = start()
    base = intent()
    for change in [{"mode": "other"}, {"sequence": 0}, {"sequence": 2**53}, {"client_id": "bad"},
                   {"scope": "x" * 129}]:
        assert client.post(PREPARE, json={**base, **change}, headers=AUTH).status_code == 422
    vis = dict(base, job_id=str(uuid4()), kind="tool", elapsed_ms=11.5)
    assert client.post(VISIBLE, json=vis).status_code == 401
    for change in [{"mode": "other"}, {"sequence": 0}, {"job_id": "bad"}, {"kind": "spinner"},
                   {"elapsed_ms": -0.1}, {"elapsed_ms": 86_400_001}, {"elapsed_ms": "NaN"}]:
        assert client.post(VISIBLE, json={**vis, **change}, headers=AUTH).status_code == 422
    assert client.post(VISIBLE, json=vis, headers=AUTH).status_code == 404
    assert not path.exists()


def test_prepare_forwards_ready_generation_and_live_catalog(app_pair, monkeypatch):
    start, path = app_pair
    ready = Event()
    ready.set()
    bridge = object()
    service = SimpleNamespace(ready=ready, bridge=bridge)
    init = EngineSettings.__init__
    prepare = Mock(return_value={"state": "queued"})

    def init_ready(control, runtime):
        init(control, runtime)
        control.service = service
        monkeypatch.setattr(runtime.ollama, "prepare_mode", prepare)

    monkeypatch.setattr(EngineSettings, "__init__", init_ready)
    client, _ = start()
    body = dict(intent(), scope="test-scope")
    response = client.post(PREPARE, json=body, headers=AUTH)
    assert response.status_code == 202 and response.json() == {"state": "queued"}
    assert prepare.call_args.args == (body["mode"], body["client_id"], 1)
    args = prepare.call_args.kwargs
    assert args["scope"] == "test-scope" and args["generation"] is bridge
    assert args["catalog"]() == client.app.state.jarvis.agent.tools.ollama_tools
    assert args["is_current"]()
    service.bridge = object()
    assert not args["is_current"]()
    assert not path.exists()


def test_visible_checks_job_even_on_retry_and_writes_only_render_fields(app_pair):
    start, path = app_pair
    client, store = start()
    job = store.create_job("chat", "private-title", {"workspace_mode": "code", "prompt": "private-job"})
    base = dict(intent(), job_id=job["id"], kind="tool", elapsed_ms=0)
    assert client.post(VISIBLE, json=base, headers=AUTH).status_code == 409
    not_chat = store.create_job("command", "test", {})
    assert client.post(VISIBLE, json={**base, "job_id": not_chat["id"]}, headers=AUTH).status_code == 404
    body = dict(base, mode="code", prompt="private-prompt", content="private-answer", scope="private-path")
    assert client.post(VISIBLE, json=body, headers=AUTH).json() == {"recorded": True}
    assert client.post(VISIBLE, json={**body, "elapsed_ms": 80}, headers=AUTH).json() == {"recorded": False}
    assert client.post(VISIBLE, json=base, headers=AUTH).status_code == 409
    answer = {**body, "kind": "answer", "elapsed_ms": 650.25}
    assert client.post(VISIBLE, json=answer, headers=AUTH).json() == {"recorded": True}
    raw = path.read_text(encoding="utf8")
    assert "private-" not in raw
    rows = list(map(json.loads, raw.splitlines()))
    assert [(r["kind"], r["elapsed_ms"]) for r in rows] == [("tool", 0.0), ("answer", 650.25)]
    assert all(set(r) == {"mode", "client_id", "sequence", "job_id", "kind", "elapsed_ms", "at"} for r in rows)


def test_recent_visible_retry_remains_idempotent_after_restart(app_pair):
    start, path = app_pair
    client, store = start()
    job = store.create_job("chat", "test", {})
    body = dict(intent(), job_id=job["id"], kind="answer", elapsed_ms=200.5)
    assert client.post(VISIBLE, json=body, headers=AUTH).json() == {"recorded": True}
    client.close()
    client, _ = start()
    assert client.post(VISIBLE, json=body, headers=AUTH).json() == {"recorded": False}
    assert len(path.read_text(encoding="utf8").splitlines()) == 1
