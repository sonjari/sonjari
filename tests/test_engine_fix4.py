"""마법사 직렬 실측·설치 보호·RAM 경계의 회귀."""
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from hashlib import sha256
from http.client import RemoteDisconnected
from io import BytesIO
from threading import Event, RLock, Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from alture_jarvis import engine_assets as assets, engine_runtime as engine, pack_ram
from alture_jarvis.engine_tune import EngineTuning, TuneProbe


class Reply(BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = headers or {}


class NoWait(Event):
    def wait(self, _):
        return self.is_set()


def sample_asset(payload=b"verified"):
    return assets.Asset("test.gguf", "https://huggingface.co/test.gguf", len(payload), sha256(payload).hexdigest())


def test_download_recovers_disconnect_and_http_503_at_the_saved_offset(tmp_path, monkeypatch):
    part = tmp_path / "receive.part"
    payload = b"verified"
    planned = sample_asset(payload)
    requests = []
    monkeypatch.setattr(assets, "CHUNK", 2)

    class Broken(Reply):
        def read(self, chunk):
            if self.tell():
                raise RemoteDisconnected()
            return super().read(chunk)

    def get(req):
        requests.append(req.get_header("Range"))
        if len(requests) == 1:
            return Broken(payload)
        if len(requests) == 2:
            raise HTTPError(req.full_url, 503, "temporary", {}, None)
        return Reply(payload[2:], 206, {"Content-Range": "bytes 2-7/8"})

    assets.receive_with_retry(planned, part, NoWait(), open_request=get)
    assert requests == [None, "bytes=2-", "bytes=2-"]
    assert part.read_bytes() == payload


def test_bad_hash_and_bad_origin_fail_without_retry(tmp_path):
    calls = []
    def get(request):
        calls.append(request)
        return Reply(b"bad data")

    with pytest.raises(assets.AssetError, match="checksum_mismatch"):
        assets.receive_with_retry(sample_asset(), tmp_path / "wrong.part", NoWait(), open_request=get)
    with pytest.raises(assets.AssetError, match="blocked_origin"):
        bad = assets.Asset("x", "https://example.com/x", 1, "0" * 64)
        assets.receive_with_retry(bad, tmp_path / "blocked.part", NoWait(), open_request=get)
    assert len(calls) == 1


@pytest.mark.parametrize(("target", "allowed"), [
    ("https://us.aws.cdn.hf.co/xet-bridge-us/model.gguf", True),
    ("https://us.aws.cdn.hf.co.example.com/model.gguf", False),
    ("http://us.aws.cdn.hf.co/model.gguf", False),
])
def test_only_the_official_https_cdn_redirect_is_allowed(target, allowed):
    redirect = assets._OfficialRedirect()
    source = Request("https://huggingface.co/model/resolve/revision/model.gguf")
    if allowed:
        assert redirect.redirect_request(source, None, 302, "Found", {}, target).full_url == target
    else:
        with pytest.raises(assets.AssetError, match="blocked_origin"):
            redirect.redirect_request(source, None, 302, "Found", {}, target)


def test_runtime_install_cannot_enter_while_live_engine_owns_card(tmp_path, monkeypatch):
    class FakeConnection:
        pid = 33

    monkeypatch.setattr(engine, "owner_lock", lambda _: nullcontext())
    monkeypatch.setattr(engine, "listening", lambda port: FakeConnection() if port == engine.ENGINE_PORT else None)
    with pytest.raises(assets.AssetError, match="engine_busy"):
        with engine.asset_install_guard(tmp_path):
            pytest.fail("실행 중인 엔진의 파일에 접근했다")


def test_existing_12gb_placements_still_do_not_use_moe_cache():
    candidates = engine.wizard_candidates(engine.SMALL)
    assert [(p.cpu_layers, p.moe_cache) for p in candidates[:3]] == [(22, 0), (26, 0), (28, 0)]
    assert all(p.window == 65536 for p in candidates)
    assert [(p.cpu_layers, p.moe_cache) for p in engine.profiles_for(12288)[:3]] == [(22, 0), (26, 0), (28, 0)]


def test_16gb_card_can_try_a_same_window_candidate_under_display_use():
    base, *variants = engine.wizard_candidates(engine.MEDIUM)
    assert engine.profile_problem(base, 16384, 1900, 20, 25) == "vram"
    for profile in variants:
        expected = "vram" if replace(profile, op_offload=True) == base else None
        assert profile.window == 100000 and engine.profile_problem(profile, 16384, 1900, 20, 25) == expected


def test_16gb_installed_ram_is_excluded_even_with_commit_headroom(monkeypatch):
    monkeypatch.setattr(engine, "installed_memory_gib", lambda: 16)
    assert engine.customer_ram_problem() == "physical_ram"
    monkeypatch.setattr(engine, "installed_memory_gib", lambda: 32)
    assert engine.customer_ram_problem() is None


def test_3d_yield_timeout_records_a_terminal_failure(monkeypatch):
    from alture_jarvis.gen3d.runner import Gen3DRunner

    @contextmanager
    def refuse(*args, **kwargs):
        raise pack_ram.HeavyBusy(["글 엔진 카드 비우기"])
        yield

    monkeypatch.setattr(pack_ram, "heavy_slot", refuse)
    saved, notified, next_jobs = [], [], []
    job = SimpleNamespace(job_id="3d", cancel_requested=False, error=None, state="queued")
    runner = SimpleNamespace(_heavy=RLock(), _lock=RLock(), _acquire_gpu=lambda _: pytest.fail("GPU 접근"),
                             _failure_receipt=lambda job, did: {"did": did, "not_done": []},
                             _save=lambda job: saved.append(job.state), _notify=notified.append,
                             _start_next_locked=lambda: next_jobs.append(True))
    Gen3DRunner._run(runner, job)
    assert saved == ["failed"] and notified == ["3d"] and next_jobs == [True]
    assert "그래픽카드" in job.error and job.error in job.receipt["not_done"]


def test_wizard_samples_serially_on_12gb_and_retains_winner(tmp_path, monkeypatch):
    tune = EngineTuning(tmp_path)
    candidates = engine.wizard_candidates(engine.SMALL)
    tune.configure("gpu", "driver", "model", "build", candidates)
    active, history = [], []

    @contextmanager
    def trial(profile, resources, busy):
        assert not active and not busy()
        active.append(profile)
        history.append(("start", active[0]))
        try:
            yield 8099
        finally:
            history.append(("stop", active.pop()))

    def sample(self, port, model, ctx, slot, repeat):
        assert len(active) == 1 and port == 8099
        history.append(("sample", active[0]))
        return {"ok": True, "prefill_tps": 480, "tokens_per_sec": {22: 36, 26: 48, 28: 43}[active[0].cpu_layers]}

    monkeypatch.setattr(TuneProbe, "run", sample)
    service = SimpleNamespace(tune_total=12288, stop_event=Event(), can_probe=lambda: True,
                              tuning_trial=trial, tuning_resources=lambda: (10500 if active else 1050, 18000, 22000))
    tune.measure(service, lambda: False)
    assert tune.winner() == candidates[1] and tune.cache.path.is_file()
    for profile in candidates:
        expected = 0 if profile.cpu_layers == -1 else 2
        assert history.count(("sample", profile)) == expected
        if expected:
            assert history.index(("stop", profile)) > history.index(("sample", profile))


def test_skip_during_serial_wizard_releases_the_only_trial(tmp_path, monkeypatch):
    tune = EngineTuning(tmp_path)
    tune.request_wizard()
    tune.configure("gpu", "driver", "model", "build", engine.wizard_candidates(engine.SMALL))
    entered, unloaded = Event(), Event()

    @contextmanager
    def trial(profile, resources, busy):
        try:
            yield 8099
        finally:
            unloaded.set()

    def sample(self, *args):
        entered.set()
        assert self.cancelled.wait(3)
        return {"ok": False}

    monkeypatch.setattr(TuneProbe, "run", sample)
    svc = SimpleNamespace(tune_total=12288, stop_event=Event(), can_probe=lambda: True,
                          tuning_trial=trial, tuning_resources=lambda: (1000, 19000, 22000))
    worker = Thread(target=tune.measure, args=(svc, lambda: False))
    worker.start()
    try:
        assert entered.wait(2)
        tune.skip_wizard()
    finally:
        worker.join(4)
    assert unloaded.is_set() and not worker.is_alive()
    assert tune.view["reason"] == "interrupted" and tune.winner() is None


def test_background_tuning_has_no_automatic_execution(tmp_path):
    assert engine.BACKGROUND_TUNING_DEFAULT is False
    tune = EngineTuning(tmp_path)
    tune.configure("gpu", "driver", "model", "build", engine.wizard_candidates(engine.SMALL))
    assert not tune.wizard_requested and tune.view["state"] == "disabled"


def test_low_ram_blocks_download_and_switch_without_touching_ollama(tmp_path, monkeypatch):
    from alture_jarvis import engine_api

    monkeypatch.setattr(engine, "installed_memory_gib", lambda: 16)
    monkeypatch.setattr(engine, "memory_room", lambda: (16, 40))
    monkeypatch.setattr(engine, "cuda_details", lambda: ("610.88", "8.6"))
    monkeypatch.setattr(engine_api, "device_memory", lambda: ("GPU", 12288, 1200))
    cfg = SimpleNamespace(data_dir=tmp_path, ollama_base_url="http://127.0.0.1:11434")
    setup = SimpleNamespace(is_satellite=False)
    store = SimpleNamespace(list_job_summaries=lambda *_: [])
    ctrl = engine_api.EngineSettings(SimpleNamespace(config=cfg, setup_service=setup, store=store))
    monkeypatch.setattr(ctrl.assets, "start", lambda: pytest.fail("받기 시작"))
    monkeypatch.setattr(ctrl, "route", lambda: pytest.fail("Ollama 전환"))
    with pytest.raises(engine_api.HTTPException) as download:
        ctrl.download("start")
    with pytest.raises(engine_api.HTTPException) as switch:
        ctrl.switch(True, wizard_tune=True)
    assert download.value.detail == switch.value.detail == "physical_ram"
    assert cfg.ollama_base_url.endswith(":11434")


def test_saved_engine_choice_falls_back_on_16_gib(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alture_jarvis import engine_api
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.settings import SettingsService

    monkeypatch.setattr(engine, "installed_memory_gib", lambda: 16)
    monkeypatch.setattr(engine_api, "device_memory", lambda: (None, None, None))
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                       control_token="fixture", ollama_base_url="http://127.0.0.1:11434")
    SettingsService(cfg).save_text_engine("llamacpp")
    with TestClient(engine_api.create_app(cfg, start_services=False)) as client:
        view = client.get("/v1/engine", headers={"X-JARVIS-TOKEN": "fixture"}).json()
    assert not view["enabled"] and view["fallback_error"] == "physical_ram"
    assert cfg.ollama_base_url.endswith(":11434")
