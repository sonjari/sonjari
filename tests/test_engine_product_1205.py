"""손님 설치와 카드 양보를 네트워크·GPU 없이 검증한다."""
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from alture_jarvis import engine_api, engine_runtime as er, pack_ram
from alture_jarvis.config import JarvisConfig
from test_llama_engine_w1 import card
from test_satellite_relay_1116 import LAN, _config


def test_customer_paths_and_vram_tiers(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ENGINE_ONE_SLOT", "0")  # 예전 24GB 구성(256K×3칸 공유)을 지키는 시험 — 12-08 부터 기본은 칸 1 · 100K · f16
    monkeypatch.setattr(er, "setting", lambda key, default="": default)
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    assert tmp_path in svc.exe.parents and tmp_path in svc.model.parents
    for mib, window in [(24576,262144), (16384,100000), (12288,65536)]:
        profiles = er.profiles_for(mib)
        assert profiles and {p.window for p in profiles} == {window}
    assert not er.profiles_for(10240)
    assert "--no-mmproj-offload" in er.engine_argv("x", "m", er.LARGE_VISION, tmp_path, projector="eyes")
    assert er.LARGE_VISION.window == er.LARGE.window
    tiny_profiles = er.profiles_for(12288)
    manual = er.engine_argv("x", "m", tiny_profiles[0], tmp_path)
    assert manual[manual.index("--n-cpu-moe") + 1] == "22"
    assert [p.cpu_layers for p in tiny_profiles] == [22, 26, 28, -1, 0]
    small = er.engine_argv("x", "m", tiny_profiles[-1], tmp_path)
    assert small[small.index("--fit") + 1] == "on" and "-ot" not in small and "-ngl" not in small


def test_customer_without_watchdog_can_acquire_and_restore(card, monkeypatch):
    lease, _, host, _, _ = card
    monkeypatch.setattr(er, "watchdog", lambda action: "Absent" if action == "state" else pytest.fail(action))
    lease.acquire()
    assert not host.daemon
    lease.restore()
    assert host.daemon and not lease.journal.exists()


def test_gpu_slot_waits_for_engine_and_counts_animator(monkeypatch):
    monkeypatch.setattr(pack_ram, "outside_heavy", lambda: [])
    reached = []
    def yield_card(timeout):
        reached.append(timeout)
        assert pack_ram.heavy_busy()
        return True
    with pack_ram.engine_yield(yield_card):
        with pack_ram.heavy_slot("애니 블렌더", wait=False, exclusive=False):
            assert pack_ram.heavy_busy() and len(reached) == 1
        assert not pack_ram.heavy_busy()
    with pack_ram.heavy_slot("애니 블렌더", wait=False, exclusive=False):
        assert not pack_ram.heavy_busy()


def test_gpu_slot_timeout_releases_slot_and_does_not_bake(monkeypatch):
    monkeypatch.setattr(pack_ram, "outside_heavy", lambda: [])
    with pack_ram.engine_yield(lambda timeout: False):
        with pytest.raises(pack_ram.HeavyBusy):
            with pack_ram.heavy_slot("3D 굽기", wait=True, exclusive=True):
                pytest.fail("카드가 비기 전에 굽기 시작")
        assert not pack_ram.heavy_busy()
    with pack_ram.heavy_slot("그림 굽기", wait=False, exclusive=True):
        pass


def _asset_module():
    from alture_jarvis import engine_assets
    return engine_assets


class Response(BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = headers or {}


def test_asset_resume_rejects_wrong_range(tmp_path):
    ea = _asset_module()
    data = b"abcdef"
    asset = ea.Asset("test.bin", "https://huggingface.co/file", len(data), sha256(data).hexdigest())
    part = tmp_path / "test.bin.part"
    part.write_bytes(b"abc")
    opener = Mock(return_value=Response(b"def", 206, {"Content-Range":"bytes 2-5/6"}))
    with pytest.raises(ea.AssetError, match="range_mismatch"):
        ea.receive(asset, part, Event(), opener)
    assert part.read_bytes() == b"abc"
    opener.return_value = Response(b"def", 206, {"Content-Range":"bytes 3-5/6"})
    ea.receive(asset, part, Event(), opener)
    assert part.read_bytes() == data
    assert dict(opener.call_args.args[0].header_items())["Range"] == "bytes=3-"


def test_asset_cancel_digest_and_space(tmp_path, monkeypatch):
    ea = _asset_module()
    asset = ea.Asset("test.bin", "https://huggingface.co/file", 3, sha256(b"abc").hexdigest())
    part = tmp_path / "test.bin.part"
    opener = Mock(return_value=Response(b"bad"))
    with pytest.raises(ea.AssetError, match="checksum_mismatch"):
        ea.receive(asset, part, Event(), opener)
    assert not part.exists()
    part.write_bytes(b"a")
    stop = Event()
    stop.set()
    with pytest.raises(ea.Cancelled):
        ea.receive(asset, part, stop, opener)
    assert part.read_bytes() == b"a" and opener.call_count == 1
    install = ea.EngineAssets(tmp_path)
    monkeypatch.setattr(ea.shutil, "disk_usage", lambda p: SimpleNamespace(free=0))
    with pytest.raises(ea.AssetError, match="disk_space"):
        install.install(stop=Event(), open_request=opener)
    assert not install.ready() and opener.call_count == 1


def test_install_all_files_and_atomic_receipt(tmp_path, monkeypatch):
    ea = _asset_module()
    exe = BytesIO()
    with zipfile.ZipFile(exe, "w") as z:
        z.writestr("llama-server.exe", b"exe")
    archive = exe.getvalue()
    data = {"server.zip": archive, "shard.gguf": b"model", "mmproj.gguf": b"eyes"}
    assets = tuple(ea.Asset(name, "https://huggingface.co/" + name, len(value),
                            sha256(value).hexdigest(), 3 if name.endswith(".zip") else 0)
                   for name, value in data.items())
    install = ea.EngineAssets(tmp_path, assets=assets)
    monkeypatch.setattr(ea, "REQUIRED_RUNTIME", ("llama-server.exe",))
    monkeypatch.setattr(ea.shutil, "disk_usage", lambda p: SimpleNamespace(free=8*1024**3))
    with pytest.raises(ea.AssetError):
        install.install(stop=Event(), open_request=lambda req: Response(data[Path(req.full_url).name])
                        if not req.full_url.endswith("mmproj.gguf") else Response(b"oops"))
    assert not install.ready()
    calls = []
    def request(req):
        name = Path(req.full_url).name
        calls.append(name)
        return Response(data[name])
    install.install(stop=Event(), open_request=request)
    assert install.ready() and calls == ["mmproj.gguf"]
    assert (install.root / "bin" / "llama-server.exe").read_bytes() == b"exe"
    (install.root / "bin" / "llama-server.exe").unlink()
    assert not install.ready()


def test_assets_endpoint_is_authenticated_and_cancel_calls_worker(tmp_path, monkeypatch):
    # 12-10: 받기 전에 카드 조건을 본다 — 카드 없는 깃허브 시험기에서는 409(조건 미달)가 맞는 답이라 카드를 정해 준다.
    monkeypatch.setattr(engine_api, "device_memory", lambda: ("GPU test", 24576, 23000))
    monkeypatch.setattr(engine_api.er, "cuda_details", lambda: ("610.88", "8.6"))
    monkeypatch.setattr(engine_api.er, "memory_room", lambda: (48.0, 64.0))
    monkeypatch.setattr(engine_api.er, "installed_memory_gib", lambda: 64.0)
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path/"data", output_dir=tmp_path/"out", control_token="fixture")
    app = engine_api.create_app(cfg, start_services=False)
    worker = app.state.desktop_engine.assets
    # 12-10: 깃허브 시험기는 디스크 여유가 모델 받기 몫보다 작아 받기 전 조건(disk_space)에 막혔다.
    monkeypatch.setattr(worker, "disk_free", lambda: 10**13)
    start, cancel = Mock(return_value={"status":"downloading"}), Mock(return_value={"status":"cancelling"})
    monkeypatch.setattr(worker, "start", start)
    monkeypatch.setattr(worker, "cancel", cancel)
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        assert c.post("/v1/engine/assets", json={"action":"start"}).status_code == 401
        headers = {"X-Jarvis-Token":"fixture"}
        assert c.post("/v1/engine/assets", headers=headers, json={"action":"start"}).json()["status"] == "downloading"
        assert c.post("/v1/engine/assets", headers=headers, json={"action":"cancel"}).json()["status"] == "cancelling"
        start.assert_called_once()
        cancel.assert_called_once()


def test_paired_embedding_uses_its_own_model_and_respects_card_yield(tmp_path, monkeypatch):
    from alture_jarvis.api import create_app
    from alture_jarvis.code_index import CodeIndex

    calls = []

    async def respond(_, request):
        calls.append((request.url.port, request.url.path))
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models":[{"name":"fixture-chat"}]}, request=request)
        return httpx.Response(200, json={"done":True}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    monkeypatch.setattr(pack_ram, "outside_heavy", lambda: [])
    monkeypatch.setattr(CodeIndex, "EMBED_MODEL", "fixture-embed")
    monkeypatch.setattr(CodeIndex, "EMBED_BASE_URL", "http://127.0.0.1:11435")
    app = create_app(_config(tmp_path, tmp_path/"data", ollama_base_url=er.BRIDGE_URL), start_services=False)
    with TestClient(app, client=LAN) as lan, TestClient(app) as home:
        req = lan.post("/v1/pair/request", json={"name":"위성","device_id":"fixture"}).json()
        code = home.get("/v1/pair/pending", headers={"X-JARVIS-TOKEN":"test-token"}).json()["requests"][0]["code"]
        token = lan.post("/v1/pair/confirm", json={"request_id":req["request_id"], "code":code}).json()["token"]
        headers = {"X-Sonjari-Device":token}
        embed = "/v1/llm/api/embed"
        assert lan.post(embed, headers=headers, json={"model":"fixture-chat","input":"문장"}).status_code == 400
        assert lan.post(embed, headers=headers, json={"model":"fixture-embed","input":"문장"}).status_code == 200
        assert calls == [(11435, "/api/embed")]
        with pack_ram.heavy_work():
            assert lan.post(embed, headers=headers, json={"model":"fixture-embed","input":"문장"}).status_code == 503
            chat = "/v1/llm/api/chat"
            assert lan.post(chat, headers=headers, json={"model":"fixture-chat","messages":[]}).status_code == 503
        assert calls == [(11435, "/api/embed")]

