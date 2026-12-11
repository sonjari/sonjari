"""Stage isolation with loopback HTTP only. No GPU, daemon, scheduler or user settings."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import io
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import Mock

import pytest

from alture_jarvis import engine_bridge as eb, engine_runtime as er
from test_llama_engine_w1 import serving, call


@pytest.fixture(autouse=True)
def enough_disk(monkeypatch):
    monkeypatch.setattr(eb.shutil, "disk_usage", lambda _: SimpleNamespace(free=32 * 1024**3))


@contextmanager
def engine(folder, slots=3, *, hold_save=False):
    events = []
    entered, release = threading.Event(), threading.Event()

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.startswith("/slots/"):
                action = self.path.split("=")[1]
                name = req["filename"]
                events.append((action, name))
                if action == "save":
                    if hold_save:
                        entered.set()
                        release.wait(5)
                    (folder / "engine_slots" / name).write_bytes(b"state")
                time.sleep(.025)
                self.send_response(200)
                self.end_headers()
                state = {"n_saved": 100, "n_restored": 100, "timings": {f"{action}_ms": 19.0}}
                self.wfile.write(json.dumps(state).encode())
                return
            user = req["messages"][-1]["content"]
            events.append(("chat", req["id_slot"], user))
            if user == "hold":
                entered.set()
                release.wait(5)
            self.send_response(200)
            self.end_headers()
            chunks = [{"choices": [{"delta": {"content": "ok"}}]}]
            if user == "abort":
                chunks.append({"error": "interrupted"})
            else:
                chunks.append({"choices": [{"delta": {}, "finish_reason": "stop"}],
                               "timings": {"prompt_ms": 25.0, "prompt_n": 7, "cache_n": 99}})
            for chunk in chunks:
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
    with serving(Upstream) as upstream:
        bridge = eb.EngineBridge(upstream, folder, "a" * 16, "b12973", "f16", 262144, slots)
        with serving(bridge.handler()) as url:
            def ask(key, user="ok", *, short=False):
                text = key if short else key + (" large prefix" * 1600)
                messages = [{"role": "system", "content": text}, {"role": "user", "content": user}]
                return call(url + "/api/chat", {"messages": messages, "stream": False})
            yield bridge, ask, events, entered, release


def rows(path):
    return [json.loads(line) for line in (path / "engine_calls.jsonl").read_text().splitlines()]


def test_short_tasks_and_failed_stream_preserve_large_affinity(tmp_path):
    with engine(tmp_path) as (b, ask, events, _, _):
        ask("A")
        ask("B")
        ask("s", short=True)
        for slot in b.slots:
            slot.used -= 30
        b.checkpoint()
        events.clear()
        with pytest.raises(urllib.error.HTTPError):
            ask("A", "abort")
        ask("t", short=True)
        ask("B")
        ask("A")
        assert [e[1] for e in events if e[0] == "chat"] == [0, 2, 1, 0]
        assert not any(e[0] in ("save", "restore") for e in events)
        failed, *_, recovered = rows(tmp_path)[-4:]
        assert failed["status"] == "error" and failed["first_chunk_s"] is not None
        assert recovered["restore_s"] == 0 and recovered["slot_hit"]


def test_an_unrelated_resident_slot_runs_during_eviction_io(tmp_path):
    with engine(tmp_path, slots=2, hold_save=True) as (_, ask, _, entered, release):
        ask("A")
        ask("B")
        with ThreadPoolExecutor(2) as pool:
            evict = pool.submit(ask, "C")
            try:
                assert entered.wait(2)
                assert pool.submit(ask, "B").result(timeout=1)["done"]
            finally:
                release.set()
            assert evict.result(timeout=2)["done"]
        ask("A")
        r = rows(tmp_path)[-1]
        assert r["save_s"] >= .02 and r["restore_s"] >= .02
        assert r["server_save_s"] == r["server_restore_s"] == .019
        assert r["first_chunk_s"] >= r["queue_s"] + r["save_s"] + r["restore_s"]
        assert r["prefill_s"] == .025 and r["server_queue_s"] is None


def test_queued_same_key_and_separate_short_call(tmp_path):
    with engine(tmp_path) as (bridge, ask, _, entered, release):
        with ThreadPoolExecutor(3) as pool:
            held = pool.submit(ask, "A", "hold")
            try:
                assert entered.wait(2)
                queued = pool.submit(ask, "A")
                with bridge.condition:
                    assert bridge.condition.wait_for(lambda: bridge.foreground == 2, timeout=2)
                assert pool.submit(ask, "s", short=True).result(timeout=1)["done"]
                time.sleep(.045)
            finally:
                release.set()
            assert held.result()["done"] and queued.result()["done"]
        r = rows(tmp_path)[-1]
        assert r["slot_hit"] and r["queue_s"] >= .035
        assert r["prefill_s"] == .025 and r["total_s"] >= r["first_chunk_s"] >= r["queue_s"]


def test_preload_only_matching_heavy_snapshots_before_first_turn(tmp_path, monkeypatch):
    monkeypatch.setattr(eb, "PRELOAD_MIN_BYTES", 4, raising=False)
    with engine(tmp_path) as (bridge, ask, _, _, _):
        ask("A")
        ask("B")
        ask("s", short=True)
        bridge.checkpoint(closing=True)
        bridge._file("0" * 32).write_bytes(b"s")
    with engine(tmp_path) as (bridge, ask, events, _, _):
        assert bridge.preload(lambda: True) == 0 and not events
        assert bridge.preload(lambda: False) == 2
        assert [e[0] for e in events] == ["restore", "restore"]
        events.clear()
        ask("s", short=True)
        ask("A")
        ask("B")
        assert all(e[0] == "chat" for e in events)
        assert rows(tmp_path)[-1]["restore_s"] == 0


def test_server_diagnostics_rotate_and_unified_idle_policy(tmp_path):
    path = tmp_path / "logs" / "engine_server.log"
    good = b"0.12.001.001 I slot   operator(): id  1 | task 17 | restored context checkpoint (n_tokens = 123)\n"
    raw = io.BytesIO(good * 70 + b'{"prompt": "private prompt"}\n'
                     + b"0.00.10 I slot operator(): id 1 | task 17 | prompt: private prompt cache\n")
    er.capture_server_log(raw, path, limit=640)
    files = list(path.parent.glob("engine_server.log*"))
    assert 1 < len(files) <= 3 and all(f.stat().st_size <= 640 for f in files)
    logs = b"".join(f.read_bytes() for f in files)
    assert b"restored context checkpoint" in logs and b"private prompt" not in logs
    argv = er.engine_argv("x", "m", er.LARGE, tmp_path)
    assert argv[argv.index("-lv") + 1] == "4" and "--no-cache-idle-slots" in argv
    assert "--no-cache-idle-slots" not in er.engine_argv("x", "m", er.SINGLE, tmp_path)


def test_failed_restore_counts_time_and_retains_snapshot_on_service_error(tmp_path, monkeypatch):
    with engine(tmp_path, slots=1) as (bridge, ask, _, _, _):
        ask("A")
        ask("B")
        saved = next(bridge.folder.glob("*.bin"))
        original = bridge.action

        def fail_restore(index, action, name):
            if action == "restore":
                time.sleep(.025)
                raise urllib.error.HTTPError("http://localhost", 503, "busy", {}, None)
            return original(index, action, name)

        monkeypatch.setattr(bridge, "action", fail_restore)
        assert ask("A")["done"]
        r = rows(tmp_path)[-1]
        assert r["restore_s"] >= .025 and r["restored"] == 0 and saved.is_file()


def test_morning_replay_matches_receipts_and_gates_warm_switches(tmp_path):
    with engine(tmp_path) as (bridge, _, _, _, _), serving(bridge.handler()) as url:
        script = Path(__file__).resolve().parents[1] / "scripts" / "measure_engine_tail.py"
        result = subprocess.run(
            [sys.executable, str(script), "--port", str(urlsplit(url).port),
             "--rounds", "1", "--prefix-lines", "700", "--receipts", str(tmp_path / "engine_calls.jsonl")],
            capture_output=True, text=True, timeout=20,
        )
        assert result.returncode == 0, result.stderr + result.stdout
        assert "same: n=2/2" in result.stdout and "switch: n=2/2" in result.stdout
        entries = rows(tmp_path)
        assert len({entry["probe_id"] for entry in entries}) == len(entries) == 10


def test_partial_startup_restore_rechecks_card_before_publishing_bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ENGINE_ONE_SLOT", "0")  # 예전 24GB 구성(256K×3칸 공유)을 지키는 시험 — 12-08 부터 기본은 칸 1 · 100K · f16
    monkeypatch.setattr(er, "setting", lambda name, default: default)
    monkeypatch.setattr(er, "DEFAULT_MODEL", str(tmp_path / "test-model.gguf"))
    svc = er.EngineService(SimpleNamespace(data_dir=tmp_path, ollama_num_ctx=131072, model_num_ctx={}))
    svc.lease = Mock()
    monkeypatch.setattr(er, "model_identity", lambda path, progress: ("a" * 16, "b" * 16, 123))
    monkeypatch.setattr(er, "build_identity", lambda _: "b12973")
    monkeypatch.setattr(er.psutil, "virtual_memory", lambda: SimpleNamespace(available=32 * 1024**3))
    monkeypatch.setattr(er, "listening", lambda _: SimpleNamespace(pid=127))
    monkeypatch.setattr(eb.EngineBridge, "ready", lambda self: True)
    monkeypatch.setattr(eb.EngineBridge, "window_matches", lambda self, expected: True)
    profiles, published = [], []
    used = 14000

    def launch(profile, _device):
        nonlocal used
        profiles.append(profile)
        used = 14000
        svc.child = Mock(pid=127)
        svc.child.poll.return_value = None

    def preload(_bridge, _stopping):
        nonlocal used
        if profiles[-1] is er.LARGE:
            used = 24400
        return 0

    def publish(*_args):
        published.append(profiles[-1] if profiles else None)
        return Mock()

    monkeypatch.setattr(svc, "_launch", launch)
    monkeypatch.setattr(eb.EngineBridge, "preload", preload, raising=False)
    monkeypatch.setattr(er, "gpu", lambda: ("GPU-id", 24576, used))
    monkeypatch.setattr(er, "ThreadingHTTPServer", publish)
    monkeypatch.setattr(svc.stop_event, "wait", lambda _: svc.stop_event.set() or True)
    svc._run(lambda: False)
    assert profiles == [er.LARGE, er.SINGLE] and published == [er.SINGLE]

