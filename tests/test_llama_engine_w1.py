"""No model or scheduler is launched. All actual HTTP traffic stays on ephemeral ports."""

import contextlib
import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest


def call(url, body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}), timeout=5) as res:
        return json.load(res)


@contextlib.contextmanager
def serving(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        t.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            t.join()


@pytest.fixture
def rig(tmp_path, monkeypatch):
    from alture_jarvis import engine_bridge as eb

    monkeypatch.setattr(eb.shutil, "disk_usage", lambda _: SimpleNamespace(free=32 * 1024**3))

    events, gate, entered = [], threading.Event(), threading.Event()

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            assert self.path == "/health"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.startswith("/slots/"):
                action = self.path.split("=")[1]
                name = data["filename"]
                events.append((action, int(self.path.split("/")[2].split("?")[0]), name))
                path = tmp_path / "engine_slots" / name
                if action == "save":
                    path.write_bytes(b"saved")
                if not path.is_file() or path.read_bytes() != b"saved":
                    self.send_error(400)
                    return
                out = {"n_saved" if action == "save" else "n_restored": 12}
            else:
                events.append(("chat", data["id_slot"], data))
                if data["messages"][-1]["content"] == "overflow":
                    # llama.cpp 가 창을 넘친 요청에 주는 답(12-09 · 다리가 이 원문을 하네스까지 넘겨야 한다)
                    reply = json.dumps({"error": {"code": 400, "type": "exceed_context_size_error",
                                                  "message": "the request exceeds the available context size, try increasing it"}})
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(reply.encode())
                    return
                if data["messages"][-1]["content"] == "hold":
                    entered.set()
                    gate.wait(4)
                if data.get("stream"):
                    self.send_response(200)
                    self.end_headers()
                    last = data["messages"][-1]["content"]
                    if last in ("fill", "short"):
                        # 12-10: 길이로 끝난 답 — 「fill」은 앞부분 + 쓴 것이 창(131072) 끝에 닿았고 「short」는 출력 한도다
                        timing = ({"prompt_n": 100000, "cache_n": 31000, "predicted_n": 72} if last == "fill"
                                  else {"prompt_n": 50, "cache_n": 0, "predicted_n": 72})
                        for frame in ({"choices": [{"delta": {"content": "반쪽"}, "finish_reason": "length"}]},
                                      {"choices": [], "timings": timing}):
                            self.wfile.write(b"data: " + json.dumps(frame).encode() + b"\n\n")
                        self.wfile.write(b"data: [DONE]\n\n")
                        return
                    frames = [
                        {"choices": [{"delta": {"reasoning_content": "thinking"}}]},
                        {"choices": [{"delta": {"content": "yes"}, "finish_reason": "stop"}]},
                        {
                            "choices": [],
                            "timings": {"cache_n": 19, "prompt_n": 7, "predicted_per_second": 81,
                                        "predicted_n": 12, "draft_n": 10, "draft_n_accepted": 8},
                            "usage": {"prompt_tokens": 26},
                        },
                    ]
                    for frame in frames:
                        self.wfile.write(b"data: " + json.dumps(frame).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                out = {
                    "choices": [{"message": {"content": "yes"}}],
                    "timings": {"prompt_n": 7, "cache_n": 19, "predicted_per_second": 81},
                }
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(out).encode())

    with serving(Fake) as upstream:

        def bridge(sha="a" * 16, slots=2, build="b12973", kv="f16", window=131072):
            return eb.EngineBridge(upstream, tmp_path, sha, build, kv, window, slots)

        b = bridge()
        yield SimpleNamespace(b=b, new=bridge, events=events, gate=gate, entered=entered, path=tmp_path)


def body(key, user="question"):
    return {
        "messages": [
            {"role": "system", "content": "private instruction " + key},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "tools": [{"function": {"name": "private_tool"}}],
    }


def ask(url, key, user="question"):
    return call(url + "/api/chat", body(key, user))


def test_lru_restore_and_receipts(rig):
    with serving(rig.b.handler()) as url:
        for k in "ABACBA":
            assert ask(url, k)["message"]["content"] == "yes"
    assert [(e[0], e[1]) for e in rig.events] == [
        ("chat", 0),
        ("chat", 1),
        ("chat", 0),
        ("save", 1),
        ("chat", 1),
        ("save", 0),
        ("restore", 0),
        ("chat", 0),
        ("save", 1),
        ("restore", 1),
        ("chat", 1),
    ]
    raw = (rig.path / "engine_calls.jsonl").read_text("utf8")
    row = json.loads(raw.splitlines()[-1])
    assert "private" not in raw and "question" not in raw
    assert row.keys() >= {
        "at",
        "slot",
        "front_key",
        "cache_n",
        "prompt_n",
        "restored",
        "preread_hit",
        "preread_tokens",
        "first_chunk_s",
        "gen_tps",
    }
    assert row["cache_n"] == 19 and row["prompt_n"] == 7 and row["restored"] > 0
    assert row["gen_tps"] == 81 and not row["preread_hit"]


def test_stale_identity_and_file_limit(rig):
    with serving(rig.b.handler()) as url:
        for k in "ABCDEFGHIJ":
            ask(url, k)
    from alture_jarvis.engine_bridge import SAVED_FRONTS_KEEP

    # 12-07: 보관 4 → 6(짝지은 맥 몫 둘). 넘치게 물어도 이만큼만 남는다.
    assert len(list((rig.path / "engine_slots").glob("*.bin"))) == SAVED_FRONTS_KEEP == 6
    rig.events.clear()
    with serving(rig.new("b" * 16).handler()) as url:
        ask(url, "C")
    assert [e[0] for e in rig.events] == ["chat"]
    assert not list((rig.path / "engine_slots").glob("*.bin"))


def test_low_disk_and_corrupt_restore(rig, monkeypatch):
    from alture_jarvis import engine_bridge as eb

    with serving(rig.b.handler()) as url:
        for k in "ABC":
            ask(url, k)
        (saved,) = (rig.path / "engine_slots").glob("*.bin")
        saved.write_bytes(b"broken")
        monkeypatch.setattr(eb.shutil, "disk_usage", lambda p: SimpleNamespace(free=1))
        rig.events.clear()
        assert ask(url, "A")["done"]
        assert [e[0] for e in rig.events] == ["restore", "chat"]
        assert not saved.exists()


@pytest.mark.parametrize("change", [{"build": "b12974"}, {"kv": "q8_0"}, {"window": 65536}])
def test_other_incompatible_snapshots(rig, change):
    with serving(rig.b.handler()) as url:
        ask(url, "A")
        rig.b.checkpoint(closing=True)
    assert list((rig.path / "engine_slots").glob("*.bin"))
    rig.events.clear()
    with serving(rig.new(**change).handler()) as url:
        ask(url, "A")
    assert [e[0] for e in rig.events] == ["chat"]
    assert not list((rig.path / "engine_slots").glob("*.bin"))


def test_busy_foreground_rejects_prime(rig):
    with serving(rig.b.handler()) as url:
        t = threading.Thread(target=ask, args=(url, "A", "hold"))
        t.start()
        try:
            assert rig.entered.wait(2)
            response = call(url + "/api/chat", body("B"), {"X-Sonjari-Prime": "1"})
            assert response["skipped"] and len(rig.events) == 1
        finally:
            rig.gate.set()
            t.join()


def test_default_ollama_wire_and_opt_in(monkeypatch):
    import httpx

    from alture_jarvis.engine_runtime import configure
    from alture_jarvis.ollama import OllamaClient

    cfg = SimpleNamespace(ollama_base_url="http://127.0.0.1:11434", model_roles={"chat": "original"})
    client = object.__new__(OllamaClient)
    client.config = cfg
    for method in ("_front_seen", "_make_room_for", "_note_prefix_break"):
        monkeypatch.setattr(client, method, lambda *_: None)
    sent = []

    def receive(req):
        sent.append((str(req.url), req.content))
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(receive)) as http:
        payload = {"model": cfg.model_roles["chat"], **body("A")}
        expected = (
            b'{"model":"original","messages":[{"role":"system","content":"private instruction A"},'
            b'{"role":"user","content":"question"}],"stream":false,'
            b'"tools":[{"function":{"name":"private_tool"}}]}'
        )
        client._post_chat(http, payload)
        assert not configure(cfg)
        client._post_chat(http, payload)
        assert sent[0] == ("http://127.0.0.1:11434/api/chat", expected)
        assert sent[0] == sent[1] and cfg.model_roles == {"chat": "original"}
    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "llamacpp")
    assert configure(cfg) and cfg.ollama_base_url.endswith(":11437")


def test_card_profiles_and_guard(monkeypatch):
    monkeypatch.setenv("JARVIS_ENGINE_ONE_SLOT", "0")  # 예전 24GB 구성(256K×3칸 공유)을 지키는 시험 — 12-08 부터 기본은 칸 1 · 100K · f16
    from alture_jarvis.engine_runtime import engine_argv, profiles_for

    big, *fallback = profiles_for(24576)
    # 12-05: 24GB 는 슬롯 셋이 창 256K 를 함께 쓴다(대화 하나 256K · 앞부분 바뀔 때 디스크 저장·복원 30~40초를 없앰).
    assert big.slots == 3 and big.unified and big.context == 262144 and big.window == 262144 and fallback
    assert "--kv-unified" in engine_argv("x.exe", "m.gguf", big, "slots")
    small, *_ = profiles_for(16384)
    assert small.slots == 1 and small.kv == "f16"  # 12-08 16GB 기본 f16·24층(흉내 14,476MiB · 쓰기 +21%)
    assert profiles_for(12288)[0].window == 65536


def test_stream_reasoning_counters_and_generate(rig):
    with serving(rig.b.handler()) as url:
        data = {**body("A"), "stream": True, "think": "medium"}
        with urllib.request.urlopen(url + "/api/chat", json.dumps(data).encode(), timeout=3) as res:
            chunks = [json.loads(line) for line in res]
        assert chunks[0]["message"]["thinking"] == "thinking"
        # 12-09: 보낸 대화 전체 크기(새로 읽은 7 + 재사용 19)를 알린다 — 하네스가 이 값으로 글자 예산을 맞춘다.
        assert chunks[-1]["done"] and chunks[-1]["prompt_eval_count"] == 26
        # 12-10: 추측 디코딩 맞힘 수가 영수증에 남는다(설정을 운영 숫자로 고르려고)
        receipt = json.loads((rig.path / "engine_calls.jsonl").read_text("utf8").splitlines()[-1])
        assert (receipt["predicted_n"], receipt["draft_n"], receipt["draft_accepted"]) == (12, 10, 8)
        assert rig.events[-1][2]["chat_template_kwargs"]["reasoning_effort"] == "high"
        assert call(url + "/api/generate", {"prompt": "hello"})["response"] == "yes"
        assert call(url + "/api/show", {})["model_info"]["qwen4exp.context_length"] == 131072
        assert call(url + "/api/tags")["models"][0]["name"] == "qwen4-35b-a3b"
        assert call(url + "/api/ps")["models"][0]["context_length"] == 131072
        assert "version" in call(url + "/api/version")


def test_inflight_prime_yields_before_upstream_headers(rig):
    results = []
    with serving(rig.b.handler()) as url:
        t = threading.Thread(
            target=lambda: results.append(
                call(url + "/api/chat", body("A", "hold"), {"X-Sonjari-Prime": "1"})
            )
        )
        t.start()
        try:
            assert rig.entered.wait(2)
            assert ask(url, "A")["done"]
            t.join(1)
            assert results and results[0]["skipped"]
        finally:
            rig.gate.set()
            t.join()


def test_idle_flush_restart_and_failed_save_preserves_previous(rig, monkeypatch):
    with serving(rig.b.handler()) as url:
        ask(url, "A")
        rig.b.checkpoint(closing=True)
    (first,) = (rig.path / "engine_slots").glob("*.bin")
    second = rig.new()
    with serving(second.handler()) as url:
        assert ask(url, "A")["done"]
        assert rig.events[-2][0] == "restore"

        def partial(index, action, name):
            (rig.path / "engine_slots" / name).write_bytes(b"half")
            raise OSError("write interrupted")

        monkeypatch.setattr(second, "action", partial)
        second.checkpoint(closing=True)
    assert first.read_bytes() == b"saved"
    assert not list(first.parent.glob("*.partial"))


def test_changed_second_shard_and_binary_build(tmp_path, monkeypatch):
    from alture_jarvis import engine_runtime as er

    a = tmp_path / "m-00001-of-00002.gguf"
    b = tmp_path / "m-00002-of-00002.gguf"
    a.write_bytes(b"one")
    b.write_bytes(b"two")
    old = er.model_identity(a)
    b.write_bytes(b"new")
    new = er.model_identity(a)
    assert old[0] == new[0] and old[1] != new[1]
    monkeypatch.setattr(
        er.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            stdout=b"", stderr=b"version: 0.0.0 (build 12973, commit 59b716523)\n"
        ),
    )
    assert er.build_identity(a).startswith("b12973-59b716523-")


def test_gpu_fallback_heavy_pause_resume(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_ENGINE_ONE_SLOT", "0")  # 예전 24GB 구성(256K×3칸 공유)을 지키는 시험 — 12-08 부터 기본은 칸 1 · 100K · f16
    from unittest.mock import Mock

    from alture_jarvis import engine_runtime as er

    monkeypatch.setattr(er, "DEFAULT_MODEL", str(tmp_path / "test-model.gguf"))
    svc = er.EngineService(SimpleNamespace(data_dir=tmp_path, ollama_num_ctx=131072, model_num_ctx={}))
    svc.lease = Mock()
    monkeypatch.setattr(er, "model_identity", lambda path, progress: ("a" * 16, "b" * 16, 123))
    monkeypatch.setattr(er, "build_identity", lambda _: "b12973")
    monkeypatch.setattr(er.psutil, "virtual_memory", lambda: SimpleNamespace(available=32 * 1024**3))
    monkeypatch.setattr(er, "ThreadingHTTPServer", lambda *a: Mock())
    monkeypatch.setattr(er, "listening", lambda _: SimpleNamespace(pid=124))
    monkeypatch.setattr(er.EngineBridge, "ready", lambda self: True)
    monkeypatch.setattr(er.EngineBridge, "window_matches", lambda self, expected: True)
    profiles = []
    stopped = []
    flag = {"heavy": False}

    def launch(profile, device):
        profiles.append(profile)
        svc.child = Mock(pid=124)
        svc.child.poll.return_value = None
        svc.child.terminate.side_effect = lambda: stopped.append(profile)

    monkeypatch.setattr(svc, "_launch", launch)
    monkeypatch.setattr(er, "gpu", lambda: ("GPU-id", 24576, 24400 if len(profiles) == 1 else 14000))

    def wait(_):
        if svc.ready.is_set() and len(profiles) == 2:
            flag["heavy"] = True
        elif flag["heavy"] and not svc.ready.is_set():
            flag["heavy"] = False
        elif svc.ready.is_set() and len(profiles) == 3:
            svc.stop_event.set()
        return svc.stop_event.is_set()

    monkeypatch.setattr(svc.stop_event, "wait", wait)
    svc._run(lambda: flag["heavy"])
    assert profiles == [er.LARGE, er.SINGLE, er.SINGLE] and stopped == profiles
    svc.lease.acquire.assert_called_once()
    assert svc.lease.restore.call_count == 2


@pytest.fixture
def card(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from alture_jarvis import engine_runtime as er

    if sys.platform != "win32":
        pytest.skip("Windows port reservation and scheduled task")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    lease = er.CardLease(tmp_path)
    events = []
    argv = [r"C:\test install\ollama.exe", "serve", "--example", "two words"]
    host = SimpleNamespace(task="Ready", daemon=True, tray=True, answer=True, foreign=False,
                           models=[{"name": "resident"}], delayed_port=False)

    def task(action):
        if action == "state":
            return host.task
        events.append(action)
        if action in ("enable", "disable"):
            host.task = "Ready" if action == "enable" else "Disabled"
        if action == "run":
            assert json.loads(lease.journal.read_text())["phase"] == "restoring"
            host.daemon = not host.delayed_port

    def spawn(command, **kwargs):
        assert command == argv
        assert not kwargs.get("shell")
        host.restarted_model_location = kwargs["env"].get("OLLAMA_MODELS")
        events.append("spawn")
        host.daemon = True
        return SimpleNamespace(pid=123)

    def stop(name):
        events.append("stop_" + name)
        setattr(host, name, False)
        if name == "tray" and getattr(host, "tray_owns_daemon", False):
            host.daemon = False

    proc = Mock(pid=123)
    proc.name.return_value = "ollama.exe"
    proc.exe.return_value = argv[0]
    proc.cmdline.return_value = argv
    proc.environ.return_value = {}
    proc.create_time.return_value = 5.0
    proc.children.return_value = []
    proc.terminate.side_effect = lambda: stop("daemon")
    tray = Mock(pid=321)
    tray.info = {"name": "ollama app.exe"}
    tray.name.return_value = "ollama app.exe"
    tray.terminate.side_effect = lambda: stop("tray")
    sock = Mock()
    sock.bind.side_effect = lambda addr: events.append("bind")
    sock.close.side_effect = lambda: events.append("close")

    def api(path, body=None, **kwargs):
        if path == "/api/ps":
            return {"models": list(host.models)}
        if path == "/api/generate":
            assert body == {"model": "resident", "stream": False, "keep_alive": 0}
            host.models.clear()
            events.append("unload")
            return {}
        assert path == "/api/version" and body is None
        events.append("version")
        if host.daemon and host.answer:
            return {"version": "test"}
        raise OSError("offline")

    def listener(port):
        if host.foreign:
            return SimpleNamespace(pid=999)
        return SimpleNamespace(pid=123) if host.daemon else None

    def process(pid):
        if pid == 999:
            return Mock(**{"name.return_value": "other.exe"})
        if pid == 123 and host.daemon:
            return proc
        raise er.psutil.NoSuchProcess(pid)

    monkeypatch.setattr(er, "watchdog", task)
    monkeypatch.setattr(er, "listening", listener)
    monkeypatch.setattr(er.psutil, "Process", process)
    monkeypatch.setattr(er.psutil, "process_iter", lambda *a, **kw: [tray] if host.tray else [])
    monkeypatch.setattr(er.socket, "socket", lambda *a, **kw: sock)
    monkeypatch.setattr(er.socket, "has_dualstack_ipv6", lambda: False)
    monkeypatch.setattr(er.subprocess, "Popen", spawn)
    monkeypatch.setattr(er, "ollama_call", api)
    return lease, events, host, proc, sock


@pytest.mark.parametrize("initial", ["Ready", "Disabled"])
def test_ollama_restored_without_reenabling_watchdog(card, initial):
    lease, events, host, proc, sock = card
    host.task = initial
    lease.acquire()
    assert not host.daemon and host.task == "Disabled"
    assert events.index("stop_tray") < events.index("stop_daemon") < events.index("bind")
    assert events.index("drain") < events.index("stop_tray")
    assert events.index("unload") < events.index("stop_daemon")
    sock.listen.assert_not_called()
    proc.suspend.assert_not_called()
    lease.restore()
    assert events.index("close") < events.index("spawn") < events.index("version", events.index("spawn"))
    assert events.count("spawn") == 1 and host.task == "Disabled"
    assert "enable" not in events and "run" not in events
    assert not lease.journal.exists()


def test_switch_progress_follows_the_daemon_operations(card):
    lease, events, *_ = card
    lease.progress = events.append
    lease.acquire()
    try:
        assert events.index("pause_watchdog") < events.index("disable")
        assert events.index("unload_ollama") < events.index("unload")
        assert events.index("unload") < events.index("stop_ollama") < events.index("stop_daemon")
    finally:
        lease.restore()


@pytest.mark.parametrize("original", [r"X:\modelo", None])
def test_restore_preserves_the_old_servers_model_location(card, monkeypatch, original):
    lease, _, host, proc, _ = card
    monkeypatch.setenv("OLLAMA_MODELS", r"X:\different-models")
    proc.environ.return_value = {} if original is None else {"OLLAMA_MODELS": original}
    lease.acquire()
    lease.restore()
    assert host.restarted_model_location == original


def test_engine_does_not_wake_previously_absent_daemon(card):
    lease, events, host, _, _ = card
    host.daemon = False
    lease.acquire()
    assert not host.tray and "bind" in events
    lease.restore()
    assert host.task == "Disabled" and not host.daemon
    assert "run" not in events and "spawn" not in events


def test_engine_restore_timeout_journal_and_recovery(card, monkeypatch):
    from alture_jarvis import engine_runtime as er

    lease, events, host, _, _ = card
    lease.acquire()
    host.answer = False
    host.delayed_port = True
    monkeypatch.setattr(er, "RESTORE_TIMEOUT", 0, raising=False)
    with pytest.raises(RuntimeError, match="11434"):
        lease.restore()
    state = json.loads(lease.journal.read_text())
    assert state["phase"] == "restoring" and "11434" in state["restore_error"]
    assert host.task == "Disabled" and events.count("spawn") == 1
    with pytest.raises(RuntimeError, match="11434"):
        er.CardLease(lease.journal.parent).restore()
    assert events.count("spawn") == 1
    host.answer = True
    host.daemon = True
    er.CardLease(lease.journal.parent).restore()
    assert events.count("spawn") == 1 and not lease.journal.exists()


def test_engine_foreign_listener_untouched(card):
    lease, events, host, _, _ = card
    host.foreign = True
    with pytest.raises(RuntimeError, match="11434"):
        lease.acquire()
    assert host.task == "Disabled" and host.daemon and host.tray
    assert "bind" not in events and not lease.journal.exists()


def test_restore_leaves_externally_changed_task_alone(card):
    lease, events, host, _, _ = card
    host.task = "Disabled"
    lease.acquire()
    host.task = "Ready"
    lease.restore()
    assert host.task == "Ready" and "run" not in events and "spawn" in events


def test_tray_exit_with_orphan_runner_aborts_card_handoff(card, monkeypatch):
    from unittest.mock import Mock
    from alture_jarvis import engine_runtime as er

    lease, events, host, proc, _ = card
    host.tray_owns_daemon = True
    runner = Mock(**{"name.return_value": "llama-server.exe"})
    proc.children.return_value = [runner]
    monkeypatch.setattr(er.psutil, "wait_procs", lambda procs, timeout: ([], list(procs)))
    with pytest.raises(RuntimeError, match="runner"):
        lease.acquire()
    assert host.daemon and host.task == "Disabled" and "bind" not in events


def test_api_selects_engine_and_suppresses_strata_watch(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from alture_jarvis import strata_runtime
    from alture_jarvis.api import create_app
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis import engine_runtime
    from alture_jarvis.engine_runtime import EngineService

    # 12-10: 깃허브 시험기(램 16GB)에서는 엔진 켜기 램 조건에 막혔다 — 이 PC 램과 상관없이 넉넉하다고 정한다.
    monkeypatch.setattr(engine_runtime, "memory_room", lambda: (48.0, 64.0))
    monkeypatch.setattr(engine_runtime, "installed_memory_gib", lambda: 64.0)

    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "llamacpp")
    cfg = JarvisConfig(
        runtime_root=tmp_path,
        data_dir=tmp_path / "data",
        output_dir=tmp_path / "out",
        control_token="test-token",
        camera_enabled=False,
        voice_enabled=False,
        tts_enabled=False,
    )

    def forbidden(*args):
        pytest.fail("no real service should be started")

    monkeypatch.setattr(strata_runtime, "start_watch", forbidden)
    monkeypatch.setattr(EngineService, "start", forbidden)
    with TestClient(create_app(cfg, start_services=False)) as client:
        assert cfg.ollama_base_url.endswith(":11437") and not cfg.ollama_autostart
        assert cfg.model_for("chat") == "qwen4-35b-a3b"
        res = client.post("/v1/strata/retry", headers={"X-JARVIS-TOKEN": "test-token"})
        assert res.json()["error"] == "llamacpp_selected"


def test_context_overflow_detail_reaches_the_harness(rig):
    """12-09 운영 판 f7dcc30e: 창을 넘친 요청이 「engine request failed」만 남겨 하네스가 접고 다시 부를 수 없었다."""
    with serving(rig.b.handler()) as url:
        data = {**body("O", "overflow"), "stream": True}
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(url + "/api/chat", json.dumps(data).encode(), timeout=3)
        assert caught.value.code == 400
        text = caught.value.read().decode()
        assert "engine request failed" in text and "exceeds the available context size" in text
    receipts = [json.loads(line) for line in (rig.path / "engine_calls.jsonl").read_text("utf8").splitlines()]
    assert receipts[-1]["status"] == "error" and "exceed_context_size" in receipts[-1]["error_detail"]

@pytest.mark.parametrize(("last", "reason"), [("fill", "context_full"), ("short", "length")])
def test_length_at_the_window_edge_is_named_context_full(rig, last, reason):
    """12-10 운영 판 a1483179: 99,063토큰(창 100K)에서 「length」로 빈 답 — 출력 한도와 창 참을 가른다."""
    with serving(rig.b.handler()) as url:
        data = {**body("F", last), "stream": True}
        with urllib.request.urlopen(url + "/api/chat", json.dumps(data).encode(), timeout=3) as res:
            chunks = [json.loads(line) for line in res]
    assert chunks[-1]["done"] and chunks[-1]["done_reason"] == reason
