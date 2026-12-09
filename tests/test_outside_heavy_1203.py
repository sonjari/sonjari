"""바깥 굽기 표시 · 굽는 중 빌려주기 (2026-12-03 저녁 맥 손자리 「서버에 닿지 못함」).

그날: 손자리 밖 3D 굽기 스크립트가 15초마다 27B 를 `ollama stop` 으로 내렸고, 손자리는 굽는 줄 몰라 워치독이 5분마다 도로 올렸다.
그 사이 맥이 빌리러 온 요청은 모델이 내려지며 끊겼다(`upstream_unreachable: ReadError` 만 받음).
고침: ① 밖에서도 「굽는 중」을 거는 파일(`pack_ram.outside_heavy`) ② 굽는 중 · 모델이 카드에 없으면 올리지 않고 503 「굽는 중」
③ 끊겼을 때 까닭을 사람 말로.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from alture_jarvis import pack_ram
from alture_jarvis.api import create_app
from alture_jarvis.config import JarvisConfig

LAN = ("192.168.0.20", 51000)
MODEL = "swift:27b"


@pytest.fixture()
def marker_dir(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "heavy"
    monkeypatch.setenv("JARVIS_HEAVY_OUTSIDE_DIR", str(folder))
    return folder


def _mark(folder: Path, name: str = "bake", age_sec: float = 0.0) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("", encoding="utf-8")
    stamp = time.time() - age_sec
    os.utime(path, (stamp, stamp))
    return path


# ── ① 바깥 표시 ─────────────────────────────────────────────────────────────────


def test_no_marker_folder_is_not_busy(marker_dir: Path):
    assert not marker_dir.exists()
    assert pack_ram.outside_heavy() == []
    assert pack_ram.heavy_busy() is False


def test_fresh_marker_makes_busy_and_health_reports_it(marker_dir: Path):
    from alture_jarvis.ollama import _heavy_busy_safe

    _mark(marker_dir, "mv1")
    assert pack_ram.outside_heavy() == ["mv1"]
    assert pack_ram.heavy_busy() is True
    assert _heavy_busy_safe() is True   # /health 의 heavy_work — 워치독이 이 값을 보고 모델을 안 깨운다


def test_stale_marker_from_a_dead_script_lets_go(marker_dir: Path):
    """스크립트가 죽어 지우지 못해도 2분 뒤 저절로 풀린다 — 영원히 「굽는 중」으로 남지 않는다."""
    _mark(marker_dir, "dead", age_sec=pack_ram.OUTSIDE_FRESH_SEC + 30)
    assert pack_ram.outside_heavy() == []
    assert pack_ram.heavy_busy() is False


def test_inside_flag_still_works_without_marker(marker_dir: Path):
    with pack_ram.heavy_work():
        assert pack_ram.heavy_busy() is True
    assert pack_ram.heavy_busy() is False


# ── ② 굽는 중 빌려주기 ───────────────────────────────────────────────────────────


def _upstream(monkeypatch, *, resident: list[str], fail: Exception | None = None) -> list[str]:
    """가짜 Ollama — 받은 길을 적는다. fail 이면 대화 길에서 그 예외를 낸다."""
    seen: list[str] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:  # type: ignore[no-untyped-def]
        path = request.url.path
        seen.append(path)
        if path.endswith("/api/ps"):
            return httpx.Response(200, json={"models": [{"name": n} for n in resident]}, request=request)
        if path.endswith("/api/tags"):
            return httpx.Response(200, json={"models": []}, request=request)
        if fail is not None:
            raise fail
        return httpx.Response(200, json={"done": True}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return seen


def _paired(tmp_path: Path):
    data = tmp_path / "data"
    app = create_app(JarvisConfig(runtime_root=tmp_path, data_dir=data, output_dir=tmp_path / "outputs",
                                  control_token="test-token", camera_enabled=False, vision_enabled=False,
                                  voice_enabled=False, tts_enabled=False, profile_path=data / "JARVIS_PROFILE.md",
                                  ollama_base_url="http://127.0.0.1:11434", model_roles={"chat": MODEL}),
                     start_services=False)
    return app


def _token(lan: TestClient, home: TestClient) -> str:
    asked = lan.post("/v1/pair/request", json={"name": "MAC", "device_id": "dev-1"}).json()
    code = home.get("/v1/pair/pending", headers={"X-JARVIS-TOKEN": "test-token"}).json()["requests"][0]["code"]
    return lan.post("/v1/pair/confirm", json={"request_id": asked["request_id"], "code": code}).json()["token"]


def _chat(lan: TestClient, token: str) -> httpx.Response:
    return lan.post("/v1/llm/api/chat", headers={"X-Sonjari-Device": token}, json={"model": MODEL, "messages": []})


def test_baking_and_model_not_on_card_refuses_without_loading(tmp_path: Path, monkeypatch, marker_dir: Path):
    seen = _upstream(monkeypatch, resident=[])
    _mark(marker_dir, "mv1")
    app = _paired(tmp_path)
    with TestClient(app, client=LAN) as lan, TestClient(app) as home:
        token = _token(lan, home)
        answer = _chat(lan, token)
        assert answer.status_code == 503
        assert answer.json()["error"].startswith("home_busy:")
        assert "굽는 중" in answer.json()["error"]
        assert answer.json()["busy"] == ["mv1"]
        # 목록 · 상태 묻기는 그대로 된다(모델을 올리지 않는다)
        assert lan.get("/v1/llm/api/tags", headers={"X-Sonjari-Device": token}).status_code == 200
    assert not any(p.endswith("/api/chat") for p in seen), "굽는 중인데 대화를 Ollama 로 넘겨 모델을 올렸다"


def test_baking_but_model_already_on_card_is_used(tmp_path: Path, monkeypatch, marker_dir: Path):
    seen = _upstream(monkeypatch, resident=[MODEL])
    _mark(marker_dir, "mv1")
    app = _paired(tmp_path)
    with TestClient(app, client=LAN) as lan, TestClient(app) as home:
        assert _chat(lan, _token(lan, home)).status_code == 200
    assert any(p.endswith("/api/chat") for p in seen)


def test_not_baking_relays_as_before(tmp_path: Path, monkeypatch, marker_dir: Path):
    seen = _upstream(monkeypatch, resident=[])
    app = _paired(tmp_path)
    with TestClient(app, client=LAN) as lan, TestClient(app) as home:
        assert _chat(lan, _token(lan, home)).status_code == 200
    assert any(p.endswith("/api/chat") for p in seen)
    assert not any(p.endswith("/api/ps") for p in seen), "굽지 않을 때는 상태를 따로 묻지 않는다(한 번 더 오가지 않게)"


# ── ③ 끊긴 까닭을 사람 말로 ─────────────────────────────────────────────────────


def test_dropped_connection_says_why(tmp_path: Path, monkeypatch, marker_dir: Path):
    _upstream(monkeypatch, resident=[], fail=httpx.ReadError("closed"))
    app = _paired(tmp_path)
    with TestClient(app, client=LAN) as lan, TestClient(app) as home:
        answer = _chat(lan, _token(lan, home))
    assert answer.status_code == 502
    error = answer.json()["error"]
    assert error.startswith("upstream_unreachable: ReadError")   # 기계가 가르는 앞부분은 그대로
    assert "연결을 끊었습니다" in error
