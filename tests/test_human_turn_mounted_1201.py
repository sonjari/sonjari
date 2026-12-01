"""본체 앱이 사람 차례 카드 경로를 단다 · 토큰 없이는 401 · 승인 통로 없이 확정은 거절 (12-01)."""
from fastapi.testclient import TestClient


def test_card_routes_are_mounted_and_guarded(tmp_path):
    from alture_jarvis.api import create_app
    from alture_jarvis.config import JarvisConfig
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out", control_token="t",
                       camera_enabled=False, vision_enabled=False, voice_enabled=False, tts_enabled=False)
    with TestClient(create_app(cfg, start_services=False)) as client:
        # 토큰 없이는 401(경로가 없으면 404 다 — 달렸는지가 여기서 갈린다).
        assert client.get("/v1/human-turns/x").status_code == 401
        assert client.post("/v1/ai-moves", json={}).status_code == 401
        assert client.post("/v1/human-turns", json={}, headers={"X-JARVIS-TOKEN": "t"}).status_code == 422
