"""A code job alternates thinking modes with identical tools and leading instructions."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from alture_jarvis import code_services, engine_runtime as er
from alture_jarvis.config import JarvisConfig
from alture_jarvis.ollama import OllamaClient
from test_llama_engine_w1 import rig, serving


@pytest.mark.parametrize("configured,env,saved,expected", [
    (131072, "", None, 262144), (65536, "", None, 65536),
    (131072, "", 131072, 131072), (131072, "131072", None, 131072),
    (524288, "", None, 262144),
])
def test_engine_window_policy(tmp_path, monkeypatch, configured, env, saved, expected):
    monkeypatch.setenv("JARVIS_ENGINE_ONE_SLOT", "0")  # 예전 24GB 구성(256K×3칸 공유)을 지키는 시험 — 12-08 부터 기본은 칸 1 · 100K · f16
    from alture_jarvis.settings import settings_path
    cfg = JarvisConfig(data_dir=tmp_path)
    cfg.ollama_num_ctx = configured
    if saved:
        settings_path(tmp_path).write_text(json.dumps({"values": {"ollama_num_ctx": saved}}))
    monkeypatch.setattr(er, "setting", lambda key, default="": env if key == "JARVIS_OLLAMA_NUM_CTX" else default)
    svc = er.EngineService(cfg)
    svc.projector = None  # Exercise the text window without probing a live projector on this PC.
    # Drive profile publication through normal startup, with the GPU and child mocked.
    svc.lease = Mock()
    monkeypatch.setattr(er, "model_identity", lambda path, progress: ("a" * 16, "b" * 16, 123))
    monkeypatch.setattr(er, "build_identity", lambda _: "test")
    monkeypatch.setattr(er.psutil, "virtual_memory", lambda: SimpleNamespace(available=32 * 1024**3))
    monkeypatch.setattr(er, "listening", lambda _: SimpleNamespace(pid=127))
    monkeypatch.setattr(er.EngineBridge, "ready", lambda self: True)
    monkeypatch.setattr(er, "gpu", lambda: ("test-device", 24576, 10000))
    child = Mock(pid=127)
    child.poll.return_value = None
    monkeypatch.setattr(svc, "_launch", lambda *_: setattr(svc, "child", child))
    published = []

    def publish(*args):
        published.append(cfg.num_ctx_for("code"))
        return Mock()

    monkeypatch.setattr(er, "ThreadingHTTPServer", publish)
    monkeypatch.setattr(svc.stop_event, "wait", lambda _: svc.stop_event.set() or True)
    svc._run(lambda: False)
    assert published == [expected]


@pytest.mark.parametrize("observed", [("medium", False), ("medium",)])
def test_code_fronts_survive_restart_and_match_real_bridge(rig, monkeypatch, observed):
    # 예전 쌍 데우기 길(`JARVIS_ENGINE_ONE_FRONT=0`) — 12-08 부터 기본은 앞부분 하나라 데울 쌍이 없다(`test_engine_one_front_1208`).
    monkeypatch.setenv("JARVIS_ENGINE_ONE_FRONT", "0")
    from alture_jarvis.engine_bridge import MODEL
    bridge = rig.new(slots=3, window=262144)
    cfg = JarvisConfig(data_dir=rig.path)
    roster = [{"type": "function", "function": {
        "name": f"tool_{i}", "description": "x" * 520, "parameters": {"type": "object"}
    }} for i in range(24)]

    def body(think):
        return {
            "model": MODEL,
            "messages": [{"role": "system", "content": "private instructions"},
                         {"role": "user", "content": "private question"}],
            "tools": roster, "think": think, "reasoning_effort": "medium",
            "preserve_thinking": bool(think), "options": {"num_ctx": 131072}, "stream": False,
        }

    monkeypatch.setattr(OllamaClient, "_uses_engine_bridge", lambda self: True)
    monkeypatch.setattr("alture_jarvis.pack_ram.heavy_busy", lambda: False)
    prior = OllamaClient(cfg)
    for think in observed:
        prior._front_seen(body(think))
    cold = OllamaClient(cfg)
    with serving(bridge.handler()) as url:
        cfg.ollama_base_url = url
        cold.refresh_front(roster, "different default system")
        primes = [cold.prime_front() for _ in range(2)]
        assert all(r.get("ok") for r in primes), primes
        assert all(r["resident_ctx"] == 262144 and r["requested_ctx"] == 131072 for r in primes)
        assert sum(row["derived"] for row in primes) == (len(observed) == 1)
        assert cold.prime_front()["skipped"] == "all_warm"
        job_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        token = code_services.code_job.set(job_id)
        try:
            for think in ("medium", False):
                reply = cold.chat_messages_stream(
                    body(think)["messages"], tools=roster, role="code",
                    model=MODEL, inference_profile="medium", think=bool(think),
                )
                assert reply["content"] == "yes"
        finally:
            code_services.code_job.reset(token)
        rows = [json.loads(s) for s in (rig.path / "engine_calls.jsonl").read_text().splitlines()]
        hot = [r for r in rows if not r["prime"] and r["lane"] == "large"]
        assert len(hot) == 2 and {r["slot"] for r in hot} == {0, 1}
        assert all(r["slot_hit"] and r["job_id"] == job_id for r in hot)
        calls = [json.loads(line) for line in (rig.path / "model_calls.jsonl").read_text().splitlines()]
        assert len({r["engine_call_id"] for r in hot}) == 2
        assert [r["engine_call_id"] for r in hot] == [c["engine_call_id"] for c in calls]
        assert {r["front_key"] for r in hot} == {r["front_key"] for r in primes}
        assert all(r["resident_ctx"] == 262144 and r["requested_ctx"] == 131072 for r in hot)
        # A fresh client must not truncate either resident conversation by replaying its prefix.
        before = len(rig.events)
        again = OllamaClient(cfg)
        again.watch_front_engine()
        assert not again.front_prime_due()
        assert len(rig.events) == before
        raw = (rig.path / "engine_calls.jsonl").read_text()
        assert "private question" not in raw and "private instructions" not in raw
        assert "tool_0" not in raw


def test_prime_protects_older_sibling_and_leaves_short_slot_alone(rig):
    bridge = rig.new(slots=3)
    with bridge.lease("a" * 32, False) as a:
        assert a[0] == 0
    with bridge.lease("c" * 32, False) as c:
        assert c[0] == 1
    with bridge.lease("b" * 32, True, metrics={"keep_front": "a" * 32}) as b:
        assert b[0] == 1
    assert [slot.key for slot in bridge.slots] == ["a" * 32, "b" * 32, ""]


def test_explicit_code_budget_under_a_shared_engine_model(tmp_path, monkeypatch):
    from alture_jarvis.engine_bridge import MODEL
    cfg = JarvisConfig(data_dir=tmp_path)
    cfg.ollama_num_ctx = 262144
    cfg.model_roles = {"chat": MODEL, "code": MODEL}
    cfg.model_num_ctx = {"code": 65536}
    client = OllamaClient(cfg)
    monkeypatch.setattr(client, "_uses_engine_bridge", lambda: True)
    monkeypatch.setattr(client, "_resident_context", lambda _: 262144)
    assert client.effective_num_ctx("code") == 65536
    assert client.effective_num_ctx("chat") == 262144
