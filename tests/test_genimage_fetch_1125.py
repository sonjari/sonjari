"""그림 모델 받기(기본 기능 · 2026-11-25) — 목록 · 이 기계용 · 가짜 네트워크로 받은 뒤 바로 준비됨 · 해시 틀림 · 이미 있으면 안 받음 · 맥 실행기 이름 · API.

네트워크는 가짜(`test_pack_models_1114.Net`). 설계 `docs/설계_그림모델받기_2026-11-25.ko.md`.
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from alture_jarvis.genimage import fetch
from alture_jarvis.pack_models import ModelError, ModelFetcher, parse_models

from test_pack_models_1114 import Net

REPO = Path(__file__).resolve().parents[1]
WIN, MAC = ("win", "x64"), ("macos", "arm64")


@pytest.fixture(autouse=True)
def _short_paths(monkeypatch):
    import alture_jarvis.pack_models as pm
    monkeypatch.setattr(pm, "_hf_temp_too_long", lambda target, windows=None: False)


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buffer.getvalue()


class _Config:
    def __init__(self, tmp: Path, **over):
        self.data_dir = tmp / "data"
        self.pack_files_dir = ""
        self.genimage_models_dir = ""
        self.genvideo_bin_dir = ""
        self.genvideo_models_dir = ""
        self.genvideo_ltx_dir = ""
        self.model_mirror = ""
        self.__dict__.update(over)


# ── 목록 ──

def test_the_list_pins_every_source_and_hash():
    assert {m["id"] for m in fetch.MODELS} >= {"sdcpp-cuda-win", "sdcpp-cudart-win", "klein-4b-q8", "klein-text-q8", "klein-vae"}
    for m in fetch.MODELS:
        assert len(m["sha256"]) == 64, m["id"]
        assert m["size"] > 0 and m["license"], m["id"]
        if "hf" in m["source"]:
            assert len(m["source"]["revision"]) == 40, f"{m['id']}: 허깅페이스는 커밋으로 못 박는다(main 금지)"
            assert len(m["source"]["include"]) == 1
    # 무게 칸 셋이 그림 러너의 역할 셋과 같다 — 받고 나서 「없다」가 되지 않게.
    from alture_jarvis.genimage import commands
    assert set(fetch.ROLES.values()) == set(commands.NEEDS)
    names = {m["id"]: m["source"]["include"][0] for m in fetch.MODELS if "hf" in m["source"]}
    from alture_jarvis.genimage.runner import find_files  # 받을 파일 이름이 러너의 무늬에 걸리나
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for model_id, name in names.items():
            (Path(tmp) / model_id).mkdir()
            (Path(tmp) / model_id / name).write_bytes(b"x")
        assert set(find_files([Path(tmp)])) == set(commands.NEEDS)


def test_the_windows_runner_is_the_same_file_as_the_video_pack():
    video = {m["id"]: m for m in json.loads((REPO / "packs" / "genvideo" / "pack.json").read_text(encoding="utf-8"))["models"]}
    for m in fetch.MODELS_RAW:
        if m["id"] in video:
            assert m["source"] == video[m["id"]]["source"] and m["sha256"] == video[m["id"]]["sha256"]


def test_an_hf_hash_needs_one_plain_file():
    bad = {"id": "w", "kind": "weights", "source": {"hf": "a/b", "include": ["*.gguf"], "revision": "c" * 40},
           "sha256": "a" * 64, "size": 1, "license": "MIT"}
    with pytest.raises(ModelError):
        parse_models("x", [bad])


def test_license_names_have_english():
    from alture_jarvis import ui_i18n

    def hangul(text: str) -> bool:
        return any("가" <= ch <= "힣" for ch in text)

    texts = [m["license"] for m in fetch.MODELS] + ["실행기(sd-cli)가 없다 — 그림 모델 받기에서 받는다"]
    assert any(hangul(t) for t in texts)
    for text in texts:
        assert not hangul(ui_i18n.translate_text(text)), text


# ── 받기(가짜 네트워크) ──

EXE_ZIP = _zip({"sd-master/sd-cli.exe": b"EXE" * 10})
DLL_ZIP = _zip({"cudart64_12.dll": b"DLL"})
FILES = {"klein-4b-q8": b"KLEIN" * 20, "klein-text-q8": b"QWEN" * 20, "klein-vae": b"VAE" * 20}


def _small_models(tamper: str = "") -> tuple[dict, ...]:
    """진짜 목록과 출처 · 이름은 같고 크기 · 해시만 가짜 바이트에 맞춘 것."""
    raw = json.loads(json.dumps(fetch.MODELS_RAW))
    for m in raw:
        body = EXE_ZIP if m["id"] == "sdcpp-cuda-win" else DLL_ZIP if m["id"] == "sdcpp-cudart-win" else FILES.get(m["id"], b"MAC")
        m["size"], m["sha256"] = len(body), hashlib.sha256(body).hexdigest()
        if m["id"] == tamper:
            m["sha256"] = hashlib.sha256(b"something else").hexdigest()
    return parse_models(fetch.PACK_ID, raw)


def _net() -> Net:
    routes: dict[str, bytes] = {}
    for m in fetch.MODELS:
        s = m["source"]
        if "github_release" in s:
            routes[f"https://github.com/{s['github_release']}/releases/download/{s['tag']}/{s['asset']}"] = (
                EXE_ZIP if m["id"] == "sdcpp-cuda-win" else DLL_ZIP)
        elif "hf" in s:
            name, body = s["include"][0], FILES[m["id"]]
            tree = [{"type": "file", "path": name, "size": len(body)}]  # LFS 해시를 안 주는 서버여도 우리 sha256 이 잡는다
            routes[f"https://huggingface.co/api/models/{s['hf']}/tree/{s['revision']}?recursive=true"] = json.dumps(tree).encode()
            routes[f"https://huggingface.co/{s['hf']}/resolve/{s['revision']}/{name}"] = body
    return Net(routes)


class _Packs:
    def __init__(self, models):
        self.packs = {fetch.PACK_ID: type("P", (), {"models": models})()}


def _fetcher(tmp_path, config, *, models=None, net=None, here=WIN, snapshot=None):
    return ModelFetcher(_Packs(models or _small_models()), config.data_dir, opener=net or _net(), hf_snapshot=snapshot,
                        free_bytes=lambda _p: 10**12, platform=here, configured=fetch.configured_finder(config, platform="win32"))


def test_fetch_on_a_clean_windows_pc_makes_the_image_tool_ready(tmp_path, monkeypatch):
    """영상 팩을 안 켠 손님 PC: 받기 한 번 → ImageRunner.ready() 가 ok(실행기 · 모델 셋을 받은 자리에서 찾는다)."""
    import alture_jarvis.genvideo.commands as vc
    monkeypatch.setattr(vc.sys, "platform", "win32")
    config = _Config(tmp_path)
    from alture_jarvis.genimage.runner import ImageRunner
    from alture_jarvis.genimage_tools import genimage_dirs

    bins, roots = genimage_dirs(config)
    runner = ImageRunner(tmp_path / "out", bins, roots, gpus=lambda: [])
    assert not runner.ready()["ok"]
    f = _fetcher(tmp_path, config)
    before = f.status(fetch.PACK_ID)
    assert before["needs_fetch"] and before["to_download_bytes"] > 0
    f.fetch(fetch.PACK_ID, wait=True)
    after = f.status(fetch.PACK_ID)
    assert after["state"] == "done" and after["all_ready"], after["error"]
    assert runner.ready()["ok"], runner.ready()["problems"]
    assert runner.exe().name == "sd-cli.exe"
    # 맥 실행기 칸이 있으면 윈도우에서는 받지 않는다
    assert all(m["state"] != "downloading" for m in after["models"])


def test_a_wrong_hf_file_is_deleted_and_not_marked_ready(tmp_path):
    config = _Config(tmp_path)
    f = _fetcher(tmp_path, config, models=_small_models(tamper="klein-vae"))
    f.fetch(fetch.PACK_ID, wait=True)
    st = f.status(fetch.PACK_ID)
    assert st["state"] == "failed" and "sha256_mismatch" in st["error"]
    vae = next(m for m in st["models"] if m["id"] == "klein-vae")
    assert vae["state"] == "failed"
    assert not list((config.data_dir / "models" / "genimage" / "klein-vae").glob("*.safetensors"))


def test_the_hub_library_path_is_hash_checked_too(tmp_path):
    """허브 라이브러리로 받은 파일도 sha256 을 대조한다(11-25 전에는 이 길이 해시를 안 봤다)."""
    def snapshot(**kw):
        Path(kw["local_dir"]).mkdir(parents=True, exist_ok=True)
        name = kw["allow_patterns"][0]
        Path(kw["local_dir"], name).write_bytes(b"tampered")

    config = _Config(tmp_path)
    f = _fetcher(tmp_path, config, snapshot=snapshot)
    f.fetch(fetch.PACK_ID, wait=True)
    st = f.status(fetch.PACK_ID)
    assert st["state"] == "failed" and "sha256_mismatch" in st["error"]


def test_the_video_pack_runner_is_reused_not_downloaded_again(tmp_path, monkeypatch):
    import alture_jarvis.genvideo.commands as vc
    monkeypatch.setattr(vc.sys, "platform", "win32")
    config = _Config(tmp_path)
    video = config.data_dir / "tools" / "genvideo"
    (video / "sdcpp").mkdir(parents=True)
    (video / "sdcpp" / "sd-cli.exe").write_bytes(b"x")
    (video / "sdcpp-cudart").mkdir()
    (video / "sdcpp-cudart" / "cudart64_12.dll").write_bytes(b"x")
    net = _net()
    f = _fetcher(tmp_path, config, net=net)
    st = f.status(fetch.PACK_ID)
    rows = {m["id"]: m for m in st["models"]}
    assert rows["sdcpp-cuda-win"]["configured"] and rows["sdcpp-cudart-win"]["configured"]
    assert st["to_download_bytes"] == sum(len(v) for v in FILES.values())
    f.fetch(fetch.PACK_ID, wait=True)
    assert not [u for u, _h in net.calls if "github.com" in u], "영상 팩 실행기가 있으면 다시 받지 않는다"


def test_a_half_written_file_in_our_own_folder_is_not_counted_as_there(tmp_path):
    """그림 기능이 받는 자기 자리의 파일은 해시 대조 끝(.ready.json)으로만 「있음」 — 설정한 자리 판정에서 뺀다."""
    config = _Config(tmp_path)
    own = config.data_dir / "models" / "genimage" / "klein"
    own.mkdir(parents=True)
    (own / "flux-2-klein-4b-Q8_0.gguf").write_bytes(b"half")
    st = _fetcher(tmp_path, config).status(fetch.PACK_ID)
    klein = next(m for m in st["models"] if m["id"] == "klein-4b-q8")
    assert not klein["configured"] and klein["state"] != "ready"


def test_a_configured_model_folder_counts(tmp_path):
    config = _Config(tmp_path, genimage_models_dir=str(tmp_path / "mine"))
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "Qwen3-4B-Q8_0.gguf").write_bytes(b"x")
    st = _fetcher(tmp_path, config).status(fetch.PACK_ID)
    assert next(m for m in st["models"] if m["id"] == "klein-text-q8")["configured"]


def test_a_mac_takes_only_the_metal_runner_and_the_weights(tmp_path, monkeypatch):
    """맥: 윈도우 실행기 · CUDA 런타임은 받지 않고, 메탈 sd-cli(확장자 없음 · 실행 권한)로 러너가 준비된다."""
    import alture_jarvis.genvideo.commands as vc
    monkeypatch.setattr(vc.sys, "platform", "darwin")
    mac_zip = _zip_exec({"sd-cli": b"MACH" * 10, "LICENSE.txt": b"MIT"})
    raw = json.loads(json.dumps(fetch.MODELS_RAW))
    routes = _net().routes
    for m in raw:
        if m["id"] == "sdcpp-metal-mac":
            m["size"], m["sha256"] = len(mac_zip), hashlib.sha256(mac_zip).hexdigest()
            s = m["source"]
            routes[f"https://github.com/{s['github_release']}/releases/download/{s['tag']}/{s['asset']}"] = mac_zip
        elif m["id"] in FILES:
            m["size"], m["sha256"] = len(FILES[m["id"]]), hashlib.sha256(FILES[m["id"]]).hexdigest()
    net = Net(routes)
    config = _Config(tmp_path)
    f = ModelFetcher(_Packs(parse_models(fetch.PACK_ID, raw)), config.data_dir, opener=net, hf_snapshot=None,
                     free_bytes=lambda _p: 10**12, platform=MAC, configured=fetch.configured_finder(config, platform="darwin"))
    st = f.status(fetch.PACK_ID)
    rows = {m["id"]: m["state"] for m in st["models"]}
    assert rows["sdcpp-cuda-win"] == rows["sdcpp-cudart-win"] == "not_for_this_machine"
    f.fetch(fetch.PACK_ID, wait=True)
    assert f.status(fetch.PACK_ID)["all_ready"], f.status(fetch.PACK_ID)["error"]
    assert not [u for u, _h in net.calls if "leejet/stable-diffusion.cpp/releases" in u], "맥에 윈도우 실행기를 받으면 안 된다"
    from alture_jarvis.genimage.runner import ImageRunner
    from alture_jarvis.genimage_tools import genimage_dirs
    bins, roots = genimage_dirs(config)
    runner = ImageRunner(tmp_path / "out", bins, roots, gpus=lambda: [])
    assert runner.ready()["ok"], runner.ready()["problems"]
    assert runner.exe().name == "sd-cli"


def test_the_metal_runner_is_listed_last_so_weights_come_first():
    ids = [m["id"] for m in fetch.MODELS if m["platform"].startswith("macos") or not m["platform"]]
    assert ids[-1] == "sdcpp-metal-mac"


def _zip_exec(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o755 if name == "sd-cli" else 0o644) << 16
            zf.writestr(info, data)
    return buffer.getvalue()


# ── 실행기 이름 ──

def test_find_exe_uses_the_platform_name(tmp_path, monkeypatch):
    import alture_jarvis.genvideo.commands as vc
    (tmp_path / "sd-cli").write_bytes(b"mach-o")
    monkeypatch.setattr(vc.sys, "platform", "darwin")
    assert vc.find_exe([tmp_path]) == tmp_path / "sd-cli"
    monkeypatch.setattr(vc.sys, "platform", "win32")
    assert vc.find_exe([tmp_path]) is None
    (tmp_path / "sd-cli.exe").write_bytes(b"MZ")
    assert vc.find_exe([tmp_path]) == tmp_path / "sd-cli.exe"
    assert fetch.exe_name("darwin") == "sd-cli" and fetch.exe_name("win32") == "sd-cli.exe"


# ── API ──

def test_the_api_routes_status_fetch_cancel(tmp_path):
    from fastapi.testclient import TestClient

    from alture_jarvis.api import create_app
    from alture_jarvis.config import JarvisConfig

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="test-token", camera_enabled=False, vision_enabled=False, voice_enabled=False,
                          tts_enabled=False, packs_dir=tmp_path / "packs")
    app = create_app(config, start_services=False)
    runtime = app.state.jarvis
    runtime.genimage_models = _fetcher(tmp_path, _Config(tmp_path))
    auth = {"X-JARVIS-TOKEN": "test-token"}
    with TestClient(app) as client:
        assert client.get("/v1/genimage/models").status_code == 401
        before = client.get("/v1/genimage/status", headers=auth).json()
        assert before["ready"] is False and before["models"]["needs_fetch"] is True
        assert {m["id"] for m in before["models"]["models"]} >= {"klein-4b-q8", "klein-vae"}
        started = client.post("/v1/genimage/models/fetch", headers=auth).json()
        assert started["ok"] is True
        runtime.genimage_models.join(fetch.PACK_ID, 10)
        done = client.get("/v1/genimage/models", headers=auth).json()
        assert done["all_ready"] is True, done["error"]
        assert client.post("/v1/genimage/models/cancel", headers=auth).json()["ok"] is True


def test_the_api_refuses_when_the_disk_is_short(tmp_path):
    from fastapi.testclient import TestClient

    from alture_jarvis.api import create_app
    from alture_jarvis.config import JarvisConfig

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="test-token", camera_enabled=False, vision_enabled=False, voice_enabled=False,
                          tts_enabled=False, packs_dir=tmp_path / "packs")
    app = create_app(config, start_services=False)
    runtime = app.state.jarvis
    runtime.genimage_models = ModelFetcher(_Packs(_small_models()), tmp_path / "data", opener=_net(), hf_snapshot=None,
                                           free_bytes=lambda _p: 1, platform=WIN)
    with TestClient(app) as client:
        r = client.post("/v1/genimage/models/fetch", headers={"X-JARVIS-TOKEN": "test-token"})
        assert r.status_code == 507 and r.json()["detail"]["error"] == "not_enough_disk"
