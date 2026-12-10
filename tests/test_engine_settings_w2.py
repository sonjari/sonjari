import hashlib
import json
import re
from pathlib import Path

import pytest
from unittest.mock import Mock
from fastapi.testclient import TestClient

KEY = "qwen4-35b-a3b-iq3xxs"


def test_catalog_wire_and_engine_card():
    from alture_jarvis.model_catalog import CATALOG, by_key, by_tag
    # 12-07: Ollama Qwen4 시험판(새 줄)은 빼고 잰다 — 기존 줄의 화면 데이터가 그대로인지는 같은 지문으로 계속 잠근다.
    old = [m.public() for m in CATALOG if m.key not in (KEY, "qwen4-35b-a3b-ollama")]
    # 12-10: 화면 응답에서 「출처」를 비웠다(개발 PC 경로가 손님 화면에 보임 · 지인 PC) — 바뀐 칸은 sources 하나뿐(git diff 확인).
    assert hashlib.sha256(json.dumps(old, ensure_ascii=False).encode()).hexdigest() == "9352b1d201da29e5eb491d24c4ecaca3a8001d98874fca2c9d51afbb06f95f94"
    q = by_key(KEY)
    assert q.engine == q.public()["engine"] == "llamacpp"
    assert q.status == "verified" and q.public()["primary"] is True
    assert q.vision and not q.ollama_tag and by_tag("") is None
    assert q.checked_at == "2026-12-05" and q.memory_device == "RTX 3090"
    assert q.download_gb == 28.7 and q.ram_gb == 11.5
    assert len(q.public()["measurements"]) >= 4 and len(q.sources) >= 4
    assert ("13/13", "모의 폼 두 화면 · 저장값과 보존 조건 · 1회") in q.measurements
    assert ("13/13", "모의 창고 작업표 · 선택 순서와 최종 보관번호 확인 · 1회") in q.measurements
    assert ("10/10", "동시성 버그 수정 한 과제 · 기존 시험 3개와 독립 시험 7개") in q.measurements
    assert all(m.engine == "ollama" for m in CATALOG if m != q)


def test_every_engine_label_has_english():
    from alture_jarvis.engine_api import PAUSED_FEATURES
    from alture_jarvis.model_catalog import QWEN4
    ui = Path(__file__).resolve().parents[1] / "ui" / "src"
    dictionary = json.loads((ui / "i18n" / "en.json").read_text(encoding="utf8"))
    source = (ui / "workspace" / "EngineSection.tsx").read_text(encoding="utf8")
    labels = re.findall(r'\bt\("([^"]+)"', source)
    labels.extend([*PAUSED_FEATURES, QWEN4.caution, QWEN4.blurb, *(label for _, label in QWEN4.measurements)])
    assert all(label in dictionary and not re.search("[가-힣]", dictionary[label]) for label in labels)


def test_receipts_tail(tmp_path):
    from alture_jarvis.engine_api import receipt_summary
    file = tmp_path / "engine_calls.jsonl"
    assert receipt_summary(file) == (None, None)
    row = {"first_chunk_s": 4, "prompt_n": 1, "cache_n": 9, "status": "ok"}
    rows = [dict(row, first_chunk_s=99), row, dict(row, first_chunk_s=2, prompt_n=90, cache_n=0)]
    file.write_text("\n".join(map(json.dumps, rows + [dict(row, prime=True)] * 6 + [dict(row, status="error")])) + "\n{")
    assert receipt_summary(file) == (3, .09)
    file.write_text(json.dumps(dict(row, first_chunk_s=None, prompt_n=0, cache_n=0)))
    assert receipt_summary(file) == (None, None)


@pytest.mark.parametrize("operation", ["start_pull", "apply", "benchmark"])
def test_no_ollama_path(operation):
    from alture_jarvis.model_setup import SetupService
    service = Mock(is_satellite=False)
    args = (KEY, 32768) if operation == "apply" else (KEY,)
    assert getattr(SetupService, operation)(service, *args)["error"] == "engine_model"


def _roomy(monkeypatch, er):
    """12-10: 깃허브 시험기(램 16GB)에서는 엔진 켜기 램 조건에 막혔다 — 이 PC 램과 상관없이 넉넉하다고 정한다."""
    monkeypatch.setattr(er, "memory_room", lambda: (48.0, 64.0))
    monkeypatch.setattr(er, "installed_memory_gib", lambda: 64.0)


def test_engine_api_fake_lifecycle(tmp_path, monkeypatch):
    from alture_jarvis import engine_api as api, engine_runtime as er
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.settings import read_text_engine
    _roomy(monkeypatch, er)
    model = tmp_path / "model-00001-of-00002.gguf"
    exe = tmp_path / "llama-server.exe"
    model.touch()
    exe.touch()
    monkeypatch.setenv("JARVIS_LLAMA_MODEL", str(model))
    monkeypatch.setenv("JARVIS_LLAMA_EXE", str(exe))
    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "ollama")
    monkeypatch.setattr(api, "device_memory", lambda: ("GPU test", 24000, 22500))
    calls = []
    def start(svc):
        calls.append("on")
        svc.active_profile = er.LARGE
        svc.ready.set()
    def stop(svc):
        calls.append("off")
        svc.ready.clear()
    monkeypatch.setattr(er.EngineService, "start", start)
    monkeypatch.setattr(er.EngineService, "stop", stop)
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path/"data", output_dir=tmp_path/"out",
                       control_token="fixture", voice_enabled=False, tts_enabled=False, camera_enabled=False)
    old = cfg.ollama_base_url, cfg.model_roles.copy(), cfg.ollama_num_ctx
    app = api.create_app(cfg, start_services=False)
    def post(c, enabled):
        return c.post("/v1/engine", headers={"X-JARVIS-TOKEN":"fixture"}, json={"enabled":enabled})
    with TestClient(app) as c:
        assert c.get("/v1/engine").status_code == c.post("/v1/engine",json={"enabled":True}).status_code == 401
        get = lambda: c.get("/v1/engine", headers={"X-JARVIS-TOKEN":"fixture"}).json()
        assert not get()["installed"] and get()["paused_features"]
        assert post(c, True).status_code == 409 and not calls
        model.with_name("model-00002-of-00002.gguf").touch()
        runtime = app.state.jarvis
        monkeypatch.setattr(runtime.ollama_keeper, "_thread", Mock())
        assert post(c, True).status_code == 409 and not calls
        monkeypatch.setattr(runtime.ollama_keeper, "_thread", None)
        assert get()["installed"] and post(c, True).status_code == 200
        status = get()
        assert status["model"]["primary"] and status["model"]["status"] == "verified"
        assert status["running"] and status["slots"] == 3 and status["window"] == 262144  # 12-05 슬롯 셋 · 창 256K 공유
        assert status["threshold_mib"] == 23700 and status["first_chunk_s"] is None
        assert cfg.ollama_base_url == er.BRIDGE_URL and read_text_engine(cfg.data_dir) == "llamacpp"
        runtime.settings.patch({"user_label": "fixture"})
        assert read_text_engine(cfg.data_dir) == "llamacpp"
        assert post(c,True).status_code == 200 and calls == ["on"]
        assert post(c,False).status_code == 200 and calls == ["on","off"]
        assert read_text_engine(cfg.data_dir) == "ollama" and old == (cfg.ollama_base_url,cfg.model_roles,cfg.ollama_num_ctx)


def test_saved_choice_is_applied_on_desktop_restart(tmp_path, monkeypatch):
    from alture_jarvis import engine_api as api, engine_runtime as er
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.settings import SettingsService
    _roomy(monkeypatch, er)
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path/"data", output_dir=tmp_path/"out",
                       control_token="fixture", voice_enabled=False, camera_enabled=False)
    SettingsService(cfg).save_text_engine("llamacpp")
    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "ollama")
    monkeypatch.setattr(api, "device_memory", lambda: (None, None, None))
    monkeypatch.setattr(er.EngineService, "start", lambda _: pytest.fail("no real startup in factory test"))
    with TestClient(api.create_app(cfg, start_services=False)) as c:
        view = c.get("/v1/engine", headers={"X-JARVIS-TOKEN":"fixture"}).json()
        assert view["enabled"] and not view["running"]
        assert view["total_mib"] is None and view["threshold_mib"] is None
        assert cfg.ollama_base_url == er.BRIDGE_URL

