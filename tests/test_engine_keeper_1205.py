"""12-05 복구와 슬롯 보호를 가짜 장치로 확인한다."""

from contextlib import nullcontext
from datetime import datetime
import json
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from alture_jarvis import engine_api, engine_runtime as er
from alture_jarvis.config import JarvisConfig
from alture_jarvis.engine_bridge import EngineBridge
from alture_jarvis.settings import SettingsService
from test_llama_engine_w1 import card


def test_engine_retries_after_repeated_loss_and_caps_delay(tmp_path, monkeypatch):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    monkeypatch.setattr(svc, "exe", Path(__file__))
    monkeypatch.setattr(svc, "model", Path(__file__))
    monkeypatch.setattr(er, "managed_files_ready", lambda _: True)
    monkeypatch.setattr(er, "listening", lambda _: None)
    monkeypatch.setattr(er, "owner_lock", lambda _: nullcontext())
    monkeypatch.setattr(svc, "_run", Mock(side_effect=RuntimeError("일시 장애")))
    steps = []
    views = []

    def wait(delay):
        steps.append(delay)
        if len(steps) <= 4:
            views.append(svc.keeper_status())
        if len(steps) >= 4:
            svc.stop_event.set()
        return svc.stop_event.is_set()

    monkeypatch.setattr(svc.stop_event, "wait", wait)
    svc._watch()
    assert steps == [60, 300, 900, 900]
    assert [s["consecutive_failures"] for s in views] == [1, 2, 3, 4]
    assert all(s["last_error"] and datetime.fromisoformat(s["next_attempt_at"]).tzinfo for s in views)


def test_permanent_missing_file_never_acquires_card(tmp_path, monkeypatch):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    svc.exe = tmp_path / "missing.exe"
    wait = Mock()
    monkeypatch.setattr(svc.stop_event, "wait", wait)
    svc._watch()
    wait.assert_not_called()
    health = svc.keeper_status()
    assert health["retryable"] is False and health["next_attempt_at"] is None


def test_legacy_journal_does_not_enable_watchdog(card):
    lease, events, host, _, _ = card
    lease.acquire()
    assert host.task == "Disabled"
    before = len(events)
    lease.restore()
    assert "enable" not in events[before:] and "run" not in events[before:]
    assert host.task == "Disabled" and host.daemon and not lease.journal.exists()


def test_lease_recovery_retries_then_clears_warning(tmp_path, monkeypatch):
    done = Mock()
    worker = er.LeaseRecovery(tmp_path, done)
    attempt = Mock(side_effect=[OSError("일시 장애"), None])
    monkeypatch.setattr(er, "recover", attempt)
    seen = []
    monkeypatch.setattr(worker.stopping, "wait", lambda delay: seen.append((delay, worker.status())) or False)
    worker._run()
    assert attempt.call_count == 2 and seen[0][0] == 60
    assert seen[0][1]["stage"] == "retry_wait" and seen[0][1]["last_error"]
    assert worker.status()["stage"] == "recovered" and worker.status()["last_error"] is None
    done.assert_called_once()


@pytest.mark.parametrize("choice", ["ollama", "llamacpp"])
def test_boot_with_lease_reaches_health_even_if_recovery_fails(tmp_path, monkeypatch, choice):
    from alture_jarvis import api, engine_runtime
    # 12-10: 깃허브 시험기(램 16GB)에서는 엔진 켜기 램 조건에 막혔다 — 이 PC 램과 상관없이 넉넉하다고 정한다.
    monkeypatch.setattr(engine_runtime, "memory_room", lambda: (48.0, 64.0))
    monkeypatch.setattr(engine_runtime, "installed_memory_gib", lambda: 64.0)
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    SettingsService(cfg).save_text_engine(choice)
    (cfg.data_dir / "engine_card_lease.json").write_text("{}")
    entered = threading.Event()

    def fail(_):
        entered.set()
        raise RuntimeError("복구 실패")

    monkeypatch.setattr(er, "recover", fail)
    monkeypatch.setattr(er.EngineService, "start", Mock())
    monkeypatch.setattr(er.EngineService, "stop", Mock())
    monkeypatch.setattr(api.JarvisRuntime, "start", lambda _: None)
    monkeypatch.setattr(api.JarvisRuntime, "stop", lambda _: None)
    monkeypatch.setattr(api.JarvisRuntime, "health", lambda _: {"ok": True})
    from alture_jarvis import pair_door
    monkeypatch.setattr(pair_door, "should_open", lambda _: False)
    with TestClient(engine_api.create_app(cfg), client=("127.0.0.1", 50000)) as c:
        if choice == "ollama":
            assert entered.wait(3)
            for _ in range(30):
                result = c.get("/health").json()
                if result.get("engine_recovery", {}).get("last_error"):
                    break
            assert result["ok"] and result["engine_recovery"]["consecutive_failures"] == 1
        else:
            assert c.get("/health").json()["engine_keeper"]["stage"] == "starting"
            assert not entered.is_set()


def test_generation_probe_never_uses_a_warm_slot_or_eviction(tmp_path, monkeypatch):
    bridge = EngineBridge("http://127.0.0.1:9", tmp_path, "a" * 16, "실측".encode().hex(), "f16", 262144, 3)
    for index, slot in enumerate(bridge.slots[:2]):
        slot.key = str(index)
        slot.dirty = slot.warm = True
    before = [vars(s).copy() for s in bridge.slots]
    calls = []

    def native(path, body=None, *, timeout):
        calls.append((path, body, timeout))
        if path == "/slots":
            result = [{"id":0,"is_processing":False,"n_prompt_tokens":1500},
                      {"id":1,"is_processing":False,"n_prompt_tokens":1600},
                      {"id":2,"is_processing":False}]
        else:
            assert bridge.slots[2].busy
            result = {"tokens_predicted": 1}
        return nullcontext(SimpleNamespace(read=lambda: json.dumps(result)))

    monkeypatch.setattr(bridge, "_open", native)
    assert bridge.probe_generation() is True
    assert [r[0] for r in calls] == ["/slots", "/completion"]
    assert calls[1][1]["id_slot"] == 2 and calls[1][1]["n_predict"] == 1
    assert calls[1][1]["cache_prompt"] is False and calls[1][2] <= 5
    assert [vars(s) for s in bridge.slots] == before and not list(bridge.folder.iterdir())
    calls.clear()
    bridge.context = 3200
    assert bridge.probe_generation() is None and [r[0] for r in calls] == ["/slots"]
    calls.clear()
    bridge.slots[2].key = "짧은 호출"
    assert bridge.probe_generation() is None and not calls


def test_generation_probe_rejects_native_slot_occupancy_and_times_out(tmp_path, monkeypatch):
    bridge = EngineBridge("http://127.0.0.1:9", tmp_path, "a" * 16, "시험".encode().hex(), "f16", 262144, 1)
    result = [{"id":0,"is_processing":False,"n_prompt_tokens":20}]
    requests = []

    def native(path, body=None, *, timeout):
        requests.append(path)
        if path == "/slots":
            return nullcontext(SimpleNamespace(read=lambda: json.dumps(result)))
        raise TimeoutError()

    monkeypatch.setattr(bridge, "_open", native)
    assert bridge.probe_generation() is None and requests == ["/slots"]
    result[0]["n_prompt_tokens"] = 0
    assert bridge.probe_generation() is False and not bridge.slots[0].busy
    result[0]["is_processing"] = True
    assert bridge.probe_generation() is False and requests[-1] == "/slots"


def test_generation_failures_survive_healthy_http_checks(tmp_path, monkeypatch):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    clock = 0
    probes = []

    def tick(_):
        nonlocal clock
        clock += 1
        return False

    def probe():
        probes.append(clock)
        return None if len(probes) == 2 else False

    monkeypatch.setattr(er.time, "monotonic", lambda: clock)
    monkeypatch.setattr(svc.stop_event, "wait", tick)
    svc.child = Mock(**{"poll.return_value": None})
    svc.bridge = Mock(**{"ready.return_value": True, "probe_generation.side_effect": probe})
    svc.can_probe = lambda: clock >= 620
    assert "1토큰" in svc._monitor(er.LARGE, lambda: False)
    assert probes == [620, 1220, 1820, 2420]
    assert svc.keeper_status()["generation_probe"]["consecutive_failures"] == 3


def test_keeper_decision_and_exact_command_line(tmp_path):
    path = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_keeper.ps1"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    ps = r'''
param($Keeper, $StateFile)
$ErrorActionPreference = "Stop"
. $Keeper -FunctionsOnly
$clock = 1000000
$s = New-KeeperState
if ((Get-KeeperDecision $s $clock "down" $false) -ne "observe") { throw "첫 누락" }
if ((Get-KeeperDecision $s ($clock + 59) "down" $false) -ne "observe") { throw "너무 가까운 누락" }
if ((Get-KeeperDecision $s ($clock + 60) "down" $false) -ne "restart") { throw "두 번째 누락" }
if ((Get-KeeperDecision $s ($clock + 61) "working" $true) -ne "working") { throw "작업 중" }
if ((Get-KeeperDecision $s ($clock + 62) "down" $true) -ne "heavy") { throw "굽는 중" }
$s.LastWorking = 0
$s.Attempts = @($clock)
if ((Get-KeeperDecision $s ($clock + 120) "down" $false) -ne "cooldown") { throw "냉각" }
$s.Attempts = @(($clock - 1800), ($clock - 1200), ($clock - 601))
if ((Get-KeeperDecision $s $clock "down" $false) -ne "limit") { throw "상한" }
Save-KeeperState $s $StateFile
$s.FirstDown = 1234
Save-KeeperState $s $StateFile
$readback = Get-Content -Raw -LiteralPath $StateFile | ConvertFrom-Json
if ($readback.FirstDown -ne 1234 -or $readback.Attempts.Count -ne 3) { throw "상한 기록 유실" }
$entry = "C:\work path\scripts\task_entry.py"
$p = [pscustomobject]@{Name="python.exe";CommandLine='"C:\path\python.exe" "' + $entry + '"'}
if (!(Test-KeeperBackend $p $entry)) { throw "본체를 놓침" }
foreach ($q in @("supertonic", "ollama.exe", "llama-server.exe", "python.exe+mcp")) {
    $wrong = [pscustomobject]@{Name=$q;CommandLine=$p.CommandLine}
    if (Test-KeeperBackend $wrong $entry) { throw "형제 오탐" }
}
$p.CommandLine = '"C:\path\python.exe" -m alture_jarvis.mcp_server "' + $entry + '"'
if (Test-KeeperBackend $p $entry) { throw "MCP 오탐" }
'''
    test = tmp_path / "keeper_test.ps1"
    test.write_text(ps, encoding="utf-8-sig")
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                          "-File", str(test), str(path), str(tmp_path / "state.json")],
                         capture_output=True, timeout=25)
    assert res.returncode == 0, res.stderr.decode(errors="replace")

