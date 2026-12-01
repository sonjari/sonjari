from alture_jarvis.guide_skill import GuideSkillService
from test_w3_hook_owners import service_at


def test_codex_block_survives_guide_install_and_refresh(tmp_path):
    service = service_at(tmp_path)
    path = tmp_path / ".codex" / "AGENTS.md"
    path.parent.mkdir()
    original = b"my line\r\n\r\n  second  \n"
    path.write_bytes(original)
    guide = GuideSkillService(home=tmp_path, state_dir=service.config.data_dir)
    toggle = lambda on: service.set_delegation_hook("codex", on)
    assert toggle(True)["ok"] and toggle(True)["ok"]
    assert path.read_bytes().startswith(original)
    assert toggle(False)["ok"] and path.read_bytes() == original
    assert toggle(True)["ok"]
    assert guide.install_note("codex", [])["ok"]
    guide.refresh_installed([])
    assert original in path.read_bytes()
    assert path.read_bytes().count(b"<!-- sonjari-delegate:start -->") == 1
    assert toggle(False)["ok"]
    guide.install_note("codex", [])
    assert original in path.read_bytes() and b"sonjari-delegate:start" not in path.read_bytes()


def test_scan_distinguishes_missing_or_partial_hook(tmp_path):
    service = service_at(tmp_path)
    scan = service.scan()
    assert scan["delegation_hook"]["enabled"] is False
    assert not service.settings_path().exists()
    assert service.set_delegation_hook("claude_code", True)["ok"]
    assert service.scan()["delegation_hook"]["installed"]
    assert service.set_delegation_hook("unsupported", True)["ok"] is False


def test_opt_in_http_contract(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alture_jarvis import mcp_connect
    from alture_jarvis.api import create_app
    from test_mcp_connect import _config

    service = service_at(tmp_path / "home")
    monkeypatch.setattr(mcp_connect, "ConnectService", lambda *args, **kwargs: service)
    config = _config(tmp_path)
    with TestClient(create_app(config, start_services=False)) as client:
        target = "/v1/setup/connect/delegation-hook"
        args = {"client": "codex", "enabled": True}
        assert client.put(target, json=args).status_code in (401, 403)
        client.headers["X-JARVIS-TOKEN"] = config.control_token
        assert client.put(target, json={**args, "enabled": "false"}).status_code == 422
        assert client.put(target, json={**args, "client": "cursor"}).status_code == 422
        assert client.put(target, json=args).json()["delegation_hook"]["installed"]
        scan = client.get("/v1/setup/connect/scan").json()
        assert next(c for c in scan["clients"] if c["id"] == "codex")["delegation_hook"]["enabled"]
        assert not scan["delegation_hook"]["enabled"] and not service.settings_path().exists()
        assert client.put(target, json={**args, "enabled": False}).json()["ok"]
        assert not (service.home / ".codex" / "AGENTS.md").exists()


