"""12·16GB 카드 배치 선택과 압박 하향을 가짜 엔진으로 검증한다."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from alture_jarvis import engine_runtime as er, engine_tune as tune, gpu_process_memory
from alture_jarvis.config import JarvisConfig


def test_argv_emits_the_offload_switch_only_when_requested():
    assert "--no-op-offload" not in er.engine_argv("engine", "model", er.SMALL, "slots")
    direct = replace(er.SMALL, op_offload=False)
    assert "--no-op-offload" in er.engine_argv("engine", "model", direct, "slots")


def test_argv_can_place_all_experts_on_cpu_with_a_shared_cache():
    profile = replace(er.SMALL, cpu_layers=-1, moe_cache=2048, moe_cpu_share=0.85)
    argv = er.engine_argv("engine", "model", profile, "slots")
    assert "-cmoe" in argv and "--n-cpu-moe" not in argv
    assert argv[argv.index("--moe-cache-mib") + 1] == "2048"
    assert argv[argv.index("--moe-cache-cpu-share") + 1] == "0.85"
    assert "--moe-cache-cpu-share" not in er.engine_argv("engine", "model", er.SMALL, "slots")


@pytest.mark.parametrize("base,total,old_count", [(er.SMALL, 12288, 3), (er.MEDIUM, 16384, 3)])
def test_wizard_keeps_existing_order_and_tries_both_offload_modes(base, total, old_count):
    candidates = er.wizard_candidates(base)
    originals = candidates[:old_count]
    assert originals[0] == base and all(getattr(p, "op_offload", True) for p in originals)
    if total == 12288:
        assert originals == (er.SMALL, er.SMALL_26, er.SMALL_28)
    else:
        assert [(p.cpu_layers, p.moe_cache) for p in originals] == [(24, 3000), (28, 768), (24, 0)]  # 12-08 16GB 첫 후보 24층
    for profile in originals:
        assert any(not getattr(other, "op_offload", True)
                   and replace(other, op_offload=True) == profile for other in candidates)
    ladder = er.profiles_for(total)
    low = ladder[-2]
    assert (low.cpu_layers, low.moe_cache, low.moe_cpu_share) == (-1, 2048, 0.85)
    assert low in candidates and ladder[-1].auto_fit
    assert low.window == base.window and low.kv == base.kv
    if total == 12288:
        assert ladder[:3] == originals and low.measured_vram_mib == 7245
    else:
        assert low.measured_vram_mib == 0 and low.estimated_vram_mib > 7245


def test_profile_label_shows_offload_and_cache_cpu_share():
    base = tune.profile_name(er.SMALL)
    direct = tune.profile_name(replace(er.SMALL, op_offload=False))
    low = tune.profile_name(replace(er.SMALL, cpu_layers=-1, moe_cpu_share=0.85))
    assert "켬" in base and "끔" in direct
    assert "전부" in low and "85%" in low


def rates(prefill, generate):
    return [{"prefill_tps": read, "tokens_per_sec": write} for read, write in zip(prefill, generate)]


BASE = rates([148, 152], [37, 37])


def test_tune_selects_the_12gb_read_only_win():
    assert tune.choose([BASE, rates([243, 252], [37, 38])]) == 1


def test_tune_rejects_a_read_win_with_slower_writing():
    assert tune.choose([BASE, rates([243, 252], [32, 35])]) == 0


def test_tune_keeps_base_on_a_tie():
    assert tune.choose([BASE, BASE]) == 0


def test_tune_ranks_clear_winners_by_workload_time_not_write_rate():
    faster_writes = rates([159, 161], [55, 56])
    faster_reads = rates([243, 252], [37, 38])
    assert tune.choose([BASE, faster_writes, faster_reads]) == 2


@pytest.mark.parametrize("dedicated,idle_at,expected", [
    ([1400, 1400, 1400], 0, True),
    ([1400, 1400, 1400, 1400], 99, False),
    ([1400, 1400, 1400, 1400], 25, True),
    ([1400, 2000, 1400, 1400], 0, False),
    ([1400, None, 1400, 1400], 0, False),
    ([1400, 1400, 2000], 0, False),
    ([2200, 2200, 2200], 0, False),
])
def test_monitor_requires_fresh_consecutive_card_samples_and_idle(tmp_path, monkeypatch, dedicated, idle_at, expected):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    svc.child = Mock(pid=127, **{"poll.return_value": None})
    svc.bridge = SimpleNamespace(dedicated_base_mib=2000, pushed_mib=0, ready=lambda: True,
                                 stale_reads=lambda: False, checkpoint=lambda: None)
    samples = iter(dedicated)
    times = []
    clock = 0

    def sample(_pid):
        times.append(clock)
        return next(samples)

    def wait(_seconds):
        nonlocal clock
        clock += 1
        return clock >= len(dedicated) * er.CARD_LOOK_SECONDS + 1

    monkeypatch.setattr(gpu_process_memory, "dedicated_mib", sample)
    monkeypatch.setattr(er.time, "monotonic", lambda: clock)
    monkeypatch.setattr(svc.stop_event, "wait", wait)
    svc.can_probe = lambda: clock >= idle_at
    result = svc._monitor(er.SMALL, lambda: False)
    if expected:
        assert result is getattr(er, "CARD_DOWNSHIFT", object())
        assert len(times) == (3 if idle_at == 0 else 4)
    else:
        assert result is None
    if dedicated[-1] == 2200:
        assert svc.bridge.dedicated_base_mib == 2200 and svc.bridge.pushed_mib == 0


def test_monitor_keeps_the_last_profile_running(tmp_path, monkeypatch):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    svc.child = Mock(**{"poll.return_value": None})
    svc.bridge = SimpleNamespace(ready=lambda: True, stale_reads=lambda: False, checkpoint=lambda: None)
    ticks = iter(range(40))
    clock = 0

    def wait(_seconds):
        nonlocal clock
        clock = next(ticks)
        return clock >= 35

    monkeypatch.setattr(er.time, "monotonic", lambda: clock)
    monkeypatch.setattr(svc.stop_event, "wait", wait)
    sample = Mock(return_value=700)
    monkeypatch.setattr(svc, "_look_card_push", sample)
    assert svc._monitor(er.SMALL_FIT, lambda: False, can_downshift=False) is None
    assert sample.call_count == 4


@pytest.mark.parametrize("stored_direct,projector,no_room,restart_after", [
    (False, False, False, False), (True, False, False, True),
    (False, True, False, False), (False, False, True, False),
])
def test_run_saves_and_moves_one_memory_rung_without_failure(
    tmp_path, monkeypatch, stored_direct, projector, no_room, restart_after,
):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    svc.lease = Mock()
    svc.projector = tmp_path / "projector.gguf" if projector else None
    if projector:
        svc.projector.touch()
    if stored_direct:
        preferred = replace(er.SMALL_26, op_offload=False)
        monkeypatch.setattr(svc.tune, "winner", lambda: preferred)
    monkeypatch.setattr(er, "gpu", lambda: ("test", 12288, 500))
    monkeypatch.setattr(er, "model_identity", lambda *_: ("a" * 16, "b" * 16, 123))
    monkeypatch.setattr(er, "build_identity", lambda _: "test")
    monkeypatch.setattr(er.psutil, "virtual_memory", lambda: SimpleNamespace(
        available=(13.5 if no_room and launches else 48) * 1024**3))
    monkeypatch.setattr(er, "listening", lambda _: SimpleNamespace(pid=127))
    monkeypatch.setattr(er, "ThreadingHTTPServer", Mock())
    monkeypatch.setattr(gpu_process_memory, "dedicated_mib", lambda _: 5000)
    monkeypatch.setattr(er.EngineBridge, "ready", lambda self: True)
    monkeypatch.setattr(er.EngineBridge, "probe_projector", lambda self: True)
    checkpoints, launches = [], []
    monkeypatch.setattr(er.EngineBridge, "checkpoint", lambda self, **opts: checkpoints.append(opts))
    svc.on_failure = lambda *_: pytest.fail("card pressure was treated as a failure")

    def launch(profile, _device):
        launches.append(profile)
        svc.child = Mock(pid=127, **{"poll.return_value": None})

    def monitor(_profile, _heavy, *, can_downshift=True):
        if len(launches) == 1:
            assert can_downshift
            svc.bridge.pushed_mib = 700
            return getattr(er, "CARD_DOWNSHIFT", "card pressure")
        if no_room:
            assert not can_downshift
        if restart_after and len(launches) == 2:
            return None
        svc.stop_event.set()
        return None

    monkeypatch.setattr(svc, "_launch", launch)
    monkeypatch.setattr(svc, "_monitor", monitor)
    svc._run(lambda: False)
    expected = [22, 22] if no_room else [26, 28] if stored_direct else [22, 26]
    if restart_after:
        expected.append(expected[-1])
    assert [p.cpu_layers for p in launches] == expected
    assert all(p.vision == projector for p in launches)
    assert checkpoints == [{"closing": True, "save": True}] * len(expected)
    pressure = svc.keeper_status()["card_pressure"]
    assert pressure["downshifts"] == (0 if no_room else 1)
    assert pressure["reason"] == ("next_profile_ram" if no_room else "dedicated_memory_pushed")
    assert pressure["pushed_mib"] == 700

