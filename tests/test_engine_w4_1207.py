"""검증된 CUDA 배포판과 엔진 자산 삭제의 계약."""
import json
from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from alture_jarvis import engine_api, engine_assets as ea, engine_runtime as er
from alture_jarvis.config import JarvisConfig
from alture_jarvis.settings import read_text_engine


@pytest.mark.parametrize("capability", ["8.6", "8.9"])
def test_cuda12_preserves_legacy_directory_and_receipt(tmp_path, capability, monkeypatch):
    variant = ea.variant_for_capability(capability)
    assert variant.key == "cuda12"
    assets = ea.EngineAssets(tmp_path, variant=variant)
    assert assets.root == tmp_path / "llama-engine" / ea.BUILD
    assets.root.mkdir(parents=True)
    assets.component.write_text("{}", encoding="utf8")
    legacy = {"assets": {asset.name: asset.sha256 for asset in ea.ASSETS},
              "runtime": dict.fromkeys(ea.REQUIRED_RUNTIME, 1)}
    assets.receipt.write_text(json.dumps(legacy), encoding="utf8")
    sizes = {asset.name: asset.size for asset in ea.ASSETS if not asset.unpacked}
    monkeypatch.setattr(ea, "_size", lambda path: sizes.get(path.name, 1))
    assert assets.ready()
    assert assets.component_document({}) == {
        "build": ea.BUILD, "cuda": "12.4", "min_windows_driver": "551.61",
        "gpu_generations": {"8.6": "Ampere", "8.9": "Ada"}, "files": {},
    }


def test_blackwell_selects_its_own_archives_and_driver(tmp_path):
    variant = ea.variant_for_capability("12.0")
    assert variant.key == "cuda13"
    assets = ea.EngineAssets(tmp_path, variant=variant)
    assert assets.root != ea.asset_root(tmp_path)
    assert [asset.size for asset in assets.assets[:2]] == [234761071, 426314199]
    assert assets.assets[2:] == ea.MODELS[0].assets
    assert er.cuda_problem("620.99", "12.0") == "driver_old"
    assert er.cuda_problem(variant.min_driver, "12.0") is None
    assert er.cuda_problem(variant.min_driver, "7.5") == "gpu_generation"


def test_blackwell_download_and_service_use_the_same_variant(tmp_path, monkeypatch):
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path/"data", output_dir=tmp_path/"out",
                       control_token="fixture")
    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "ollama")
    monkeypatch.setattr(er, "manual_install", lambda: False)
    monkeypatch.setattr(er, "installed_memory_gib", lambda: 64)
    monkeypatch.setattr(er, "memory_room", lambda: (48, 48))
    monkeypatch.setattr(engine_api, "device_memory", lambda: ("fixture", 16384, 1024))
    monkeypatch.setattr(ea.shutil, "disk_usage", lambda path: SimpleNamespace(free=80 * 1024**3))
    started = []

    def start(installer):
        started.append(installer.root)
        return installer.status()

    monkeypatch.setattr(ea.EngineAssets, "start", start)
    app = engine_api.create_app(cfg, start_services=False)
    headers = {"X-Jarvis-Token": "fixture"}
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        monkeypatch.setattr(er, "cuda_details", lambda: ("620.99", "12.0"))
        path = "/v1/engine/assets"
        blocked = client.post(path, json={"action": "start"}, headers=headers)
        assert blocked.status_code == 409 and blocked.json()["detail"] == "driver_old"
        assert not started
        monkeypatch.setattr(er, "cuda_details", lambda: (ea.CUDA13.min_driver, "12.0"))
        allowed = client.post(path, json={"action": "start"}, headers=headers)
        assert allowed.status_code == 200 and allowed.json()["variant"] == "cuda13"
    assert started == [ea.asset_root(cfg.data_dir, ea.CUDA13)]
    service = er.EngineService(cfg)
    assert service.exe == started[0] / "bin" / ea.SERVER
    assert service.model == started[0] / ea.MODEL_NAME


@pytest.mark.parametrize("complete", [True, False])
def test_blackwell_checks_zip_before_model_and_records_real_file_metadata(tmp_path, monkeypatch, complete):
    monkeypatch.setattr(ea.shutil, "disk_usage", lambda path: SimpleNamespace(free=8 * 1024**3))
    entries = {
        # 실제 공식 ZIP처럼 CUDA DLL은 cudart 묶음에만 있다(12-07 실물 목록).
        "llama.zip": {name: name.encode() for name in ea.CUDA13.required_runtime if "64_13" not in name},
        "cudart.zip": {"cudart64_13.dll": b"cudart", "cublas64_13.dll": b"cublas"},
    }
    if complete:
        entries["cudart.zip"]["cublasLt64_13.dll"] = b"lt"
    bodies = {"fixture.gguf": b"model"}
    for filename, files in entries.items():
        archive = BytesIO()
        with ZipFile(archive, "w") as writable:
            for name, body in files.items():
                writable.writestr(name, body)
        bodies[filename] = archive.getvalue()
    assets = {name: ea.Asset(name, ea.GITHUB + name, len(body), sha256(body).hexdigest(),
                            1024 if name in entries else 0) for name, body in bodies.items()}
    variant = replace(ea.CUDA13, archives=tuple(assets[name] for name in entries))
    installer = ea.EngineAssets(tmp_path, variant=variant, assets=(*variant.archives, assets["fixture.gguf"]))
    opened = []

    def request(req):
        name = Path(req.full_url).name
        opened.append(name)
        response = BytesIO(bodies[name])
        response.status = 200
        response.headers = {}
        return response

    if not complete:
        with pytest.raises(ea.AssetError, match="runtime_incomplete"):
            installer.install(stop=Event(), open_request=request)
        assert opened == list(entries)
        assert not installer.ready()
    else:
        installer.install(stop=Event(), open_request=request)
        assert installer.ready() and installer.verify_runtime()
        metadata = json.loads(installer.component.read_text(encoding="utf8"))
        assert metadata["archive_unpacked"] == {archive: sum(map(len, files.values()))
                                                 for archive, files in entries.items()}
        assert metadata["files"]["cublasLt64_13.dll"] == {"size": 2, "sha256": sha256(b"lt").hexdigest()}
        (installer.root / "bin" / "cublasLt64_13.dll").write_bytes(b"xx")
        assert not installer.verify_runtime()


def test_delete_requires_auth_and_idle_clears_managed_files_and_selects_ollama(tmp_path, monkeypatch):
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path/"data", output_dir=tmp_path/"out",
                       control_token="fixture")
    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "ollama")
    app = engine_api.create_app(cfg, start_services=False)
    control = app.state.desktop_engine
    monkeypatch.setattr(er, "asset_install_guard", lambda data: nullcontext())
    monkeypatch.setattr(engine_api, "device_memory", lambda: (None, None, None))
    assets = control.assets
    assets.root.mkdir(parents=True, exist_ok=True)
    (assets.root / "shard.gguf.part").write_bytes(b"fixture")
    cuda13 = ea.asset_root(cfg.data_dir, ea.CUDA13)
    cuda13.mkdir()
    (cuda13 / "binary").write_bytes(b"cuda13")
    other = assets.root.parent / "other-version"
    other.mkdir()
    (other / "keep").write_bytes(b"unrelated")
    before_url = cfg.ollama_base_url
    path = "/v1/engine/assets"
    headers = {"X-Jarvis-Token": "fixture"}
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.delete(path).status_code == 401
        assert client.get("/v1/engine", headers=headers).json()["assets"]["delete_bytes"] == 13
        service = SimpleNamespace()
        try:
            control.service = service
            assert client.delete(path, headers=headers).status_code == 409
        finally:
            control.service = None
        with monkeypatch.context() as patch:
            patch.setattr(assets, "installing", lambda: True)
            assert client.delete(path, headers=headers).status_code == 409
        assert (assets.root / "shard.gguf.part").is_file()
        response = client.delete(path, headers=headers)
        assert response.status_code == 200
        assert response.json()["assets"]["delete_bytes"] == 0
    assert not assets.root.exists() and not cuda13.exists() and (other / "keep").is_file()
    assert read_text_engine(cfg.data_dir) == "ollama" and cfg.ollama_base_url == before_url
