"""Only synthetic profiles. Exercise the same plan and receipt operations as the settings page."""

import json
import stat
import tomllib
from pathlib import Path

import pytest

from test_mcp_connect import _service


CLIENTS = ("gemini", "antigravity", "cursor", "codex", "hermes", "vscode")


def setup_profile(tmp_path, monkeypatch, client):
    from alture_jarvis.connect2 import Connections
    svc = _service(tmp_path, which=lambda name: name)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("GEMINI_CLI_HOME", raising=False)
    monkeypatch.delenv("GEMINI_HOME", raising=False)
    monkeypatch.delenv("HERMES_DATA_DIR_SUFFIX", raising=False)
    hermes = svc.localappdata / "hermes"
    monkeypatch.setenv("HERMES_HOME", str(hermes))
    paths = {"gemini": ".gemini/settings.json", "antigravity": ".gemini/config/mcp_config.json",
             "cursor": ".cursor/mcp.json", "codex": ".codex/config.toml",
             "vscode": ".vscode/mcp.json"}
    path = hermes / "config.yaml" if client == "hermes" else svc.home / paths[client]
    path.parent.mkdir(parents=True)
    return Connections(svc), path


def content(client, scenario):
    if scenario == "broken":
        return b'{"broken": ['
    if scenario == "empty":
        return b""
    key = "sonjari" if scenario == "collision" else "neighbor"
    if client == "codex":
        return f'# keep\r\n[mcp_servers."{key}"] # retained\r\ncommand = "other"\r\n'.encode()
    if client == "hermes":
        return f'# keep\r\nmcp_servers:\r\n  {key}:\r\n    command: other\r\n'.encode()
    return ('\ufeff{\r\n  "mcpServers": { "' + key + '": {"command": "other"} },\r\n'
            '  "theme": "dark"\r\n}\r\n').encode()


def target_for(manager, client):
    return next(row for row in manager.targets() if row["client"] == client)


@pytest.mark.parametrize("client", ["cursor", "codex", "gemini", "antigravity"])
def test_connect_migrates_both_old_names_and_only_previews_managed_fields(tmp_path, monkeypatch, client):
    manager, path = setup_profile(tmp_path, monkeypatch, client)
    neighbor = {"command": "private-neighbor"}
    if client == "codex":
        original = (b'[mcp_servers."ontelic"]\r\ncommand="private-old"\r\n'
                    b'[mcp_servers.alture-jarvis.env]\r\nFLAG="old"\r\n'
                    b'[mcp_servers.other] # keep\r\ncommand="private-neighbor"\r\n')
        def servers():
            return tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]
    else:
        original = (b'{"mcpServers":{"other":{"command":"private-neighbor"},'
                    b'"ontelic":{"command":"private-old"},"alture-jarvis":{}}}')
        def servers():
            return json.loads(path.read_bytes())["mcpServers"]

    path.write_bytes(original)
    profile = target_for(manager, client)["profile_id"]
    plan = manager.preview(profile)
    assert plan["can_connect"] and path.read_bytes() == original
    assert {"- ontelic", "- alture-jarvis"} <= set(plan["redacted_diff"].splitlines())
    assert "private-" not in json.dumps(plan)
    result = manager.connect(plan["plan_id"])
    assert Path(result["backups"][0]).read_bytes() == original
    assert servers() == {"sonjari": manager.service.entry(), "other": neighbor}
    rid = result["receipt_id"]
    assert manager.connect(plan["plan_id"])["receipt_id"] == rid
    assert manager.preview(profile)["redacted_diff"] == ""
    assert manager.verify(rid)["config_present"]
    assert manager.disconnect(rid)["ok"] and servers() == {"other": neighbor}
    if client == "codex":
        assert b'[mcp_servers.other] # keep\r\ncommand="private-neighbor"\r\n' in path.read_bytes()


def test_foreign_current_name_blocks_migration_before_either_old_name_is_removed(tmp_path, monkeypatch):
    manager, path = setup_profile(tmp_path, monkeypatch, "cursor")
    original = b'{"mcpServers":{"sonjari":{"command":"custom"},"ontelic":{},"alture-jarvis":{}}}'
    path.write_bytes(original)
    preview = manager.preview(target_for(manager, "cursor")["profile_id"])
    assert preview["error"] == "server_name_conflict"
    assert path.read_bytes() == original and not list(path.parent.glob("*.bak*"))


@pytest.mark.parametrize("client", CLIENTS)
@pytest.mark.parametrize("scenario", ["empty", "neighbor", "broken", "collision", "readonly"])
def test_connect_matrix(tmp_path, monkeypatch, client, scenario):
    manager, path = setup_profile(tmp_path, monkeypatch, client)
    original = content(client, scenario)
    path.write_bytes(original)
    if scenario == "readonly":
        path.chmod(stat.S_IREAD)
    try:
        row = target_for(manager, client)
        preview = manager.preview(row["profile_id"])
        assert path.read_bytes() == original
        assert not list(path.parent.glob("*.bak*"))
        if client == "vscode" or scenario in {"broken", "collision", "readonly"}:
            assert not preview["can_connect"]
            assert not manager.connect(preview.get("plan_id", "missing"))["ok"]
            assert path.read_bytes() == original
            return
        assert preview["can_connect"] and preview["redacted_diff"]
        result = manager.connect(preview["plan_id"])
        rid = result["receipt_id"]
        assert manager.connect(preview["plan_id"])["receipt_id"] == rid
        assert Path(result["backups"][0]).read_bytes() == original
        assert manager.verify(rid)["config_present"]
        assert manager.verify(rid)["host_task_passed"] is None
        assert manager.disconnect(rid)["ok"] and manager.disconnect(rid)["ok"]
        if scenario == "neighbor":
            assert path.read_bytes() == original
    finally:
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


@pytest.mark.parametrize("client", CLIENTS)
@pytest.mark.parametrize("scenario", ["empty", "neighbor", "broken", "collision", "readonly"])
def test_receipt_matrix(tmp_path, monkeypatch, client, scenario):
    manager, path = setup_profile(tmp_path, monkeypatch, client)
    path.write_bytes(content(client, "neighbor"))
    plan = manager.preview(target_for(manager, client)["profile_id"])
    if client == "vscode":
        assert not plan["can_connect"] and manager.receipts() == []
        assert not manager.verify("absent")["ok"] and not manager.disconnect("absent")["ok"]
        return
    rid = manager.connect(plan["plan_id"])["receipt_id"]
    from alture_jarvis.connect2 import Connections
    manager = Connections(manager.service)
    assert rid in [r["receipt_id"] for r in manager.receipts()]
    if scenario in {"empty", "broken", "collision"}:
        path.write_bytes(content(client, scenario))
    if scenario == "readonly":
        path.chmod(stat.S_IREAD)
    before = path.read_bytes()
    try:
        check = manager.verify(rid)
        assert bool(check.get("config_present")) == (scenario in {"neighbor", "readonly"})
        removed = manager.disconnect(rid)
        assert removed["ok"] == (scenario in {"neighbor", "empty"})
        if scenario != "neighbor":
            assert path.read_bytes() == before
    finally:
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


def test_stale_plan_and_unknown_profile(tmp_path, monkeypatch):
    manager, path = setup_profile(tmp_path, monkeypatch, "cursor")
    path.write_text("{}")
    plan = manager.preview(target_for(manager, "cursor")["profile_id"])
    path.write_text('{"neighbor":123}')
    assert not manager.connect(plan["plan_id"])["ok"] and json.loads(path.read_bytes()) == {"neighbor": 123}
    assert not manager.preview(str(tmp_path / "unregistered"))["can_connect"]


def test_shared_gemini_directory_is_not_install_evidence(tmp_path, monkeypatch):
    manager, path = setup_profile(tmp_path, monkeypatch, "antigravity")
    manager.service.which = lambda _: None
    path.write_text("{}")
    assert not target_for(manager, "gemini")["detected"]
    assert target_for(manager, "antigravity")["detected"]


@pytest.mark.parametrize("client", ["gemini", "antigravity", "cursor", "codex"])
def test_absent_file_and_external_edits(tmp_path, monkeypatch, client):
    manager, path = setup_profile(tmp_path, monkeypatch, client)
    profile = target_for(manager, client)["profile_id"]
    first = manager.connect(manager.preview(profile)["plan_id"])
    assert first["backups"] == []
    assert manager.disconnect(first["receipt_id"])["ok"] and not path.exists()
    if client == "codex":
        original = b'# keep\r\n[mcp_servers."neighbor"] # note\r\ncommand = "private-neighbor"\r\n'
        external = b'\r\n[profiles."next"] # new\r\nmodel="other"\r\n'
    elif client == "cursor":
        original = b'{"mcpServers":{"neighbor":{"command":"private-neighbor"}},"flag":true}'
        external = b''
    else:
        original = (b'\xef\xbb\xbf{\r\n// keep\r\n"mcpServers": {/* path */ "neighbor":'
                    b'{"command":"private-neighbor//"},},\r\n"flag":true,\r\n}\r\n')
        if client == "gemini":
            original = original.replace(b'},}', b'}}').replace(b'true,\r\n}', b'true\r\n}')
        external = b''
    path.write_bytes(original)
    plan = manager.preview(profile)
    assert "private-neighbor" not in json.dumps(plan)
    rid = manager.connect(plan["plan_id"])["receipt_id"]
    assert not manager.disconnect(first["receipt_id"])["ok"]
    path.write_bytes(path.read_bytes().replace(b'# keep', b'# edited').replace(b'// keep', b'// edited') + external)
    assert manager.disconnect(rid)["ok"]
    assert path.read_bytes() == original.replace(b'# keep', b'# edited').replace(b'// keep', b'// edited') + external


def test_http_plan_receipt_lifecycle(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alture_jarvis import mcp_connect
    from alture_jarvis.api import create_app
    manager, path = setup_profile(tmp_path, monkeypatch, "cursor")
    path.write_text("{}")
    svc = manager.service
    monkeypatch.setattr(mcp_connect, "ConnectService", lambda *args, **kwargs: svc)
    base = "/v1/setup/connect"
    with TestClient(create_app(svc.config, start_services=False)) as http:
        assert http.get(base + "/targets").status_code in {401, 403}
        http.headers["X-JARVIS-TOKEN"] = svc.config.control_token
        rows = http.get(base + "/targets").json()["targets"]
        profile = next(r for r in rows if r["client"] == "cursor")
        plan = http.post(base + "/preview", json={"profile_id": profile["profile_id"]}).json()
        url = base + "/plans/" + plan["plan_id"] + "/connect"
        assert http.post(url, json={"match_model": "true"}).status_code == 422
        rid = http.post(url, json={}).json()["receipt_id"]
        receipt = http.get(base + "/receipts").json()["receipts"][0]
        assert receipt["receipt_id"] == rid and receipt["selected"] is False
        check = http.post(base + "/receipts/" + rid + "/verify").json()
        assert check["config_present"] and check["server_lists_tools"] is check["host_task_passed"] is None
        assert http.delete(base + "/receipts/" + rid).json()["ok"]
        assert http.get(base + "/receipts").json()["receipts"] == [] and path.read_text() == "{}"


def test_alternate_codex_home_is_preview_only(tmp_path, monkeypatch):
    manager, path = setup_profile(tmp_path, monkeypatch, "codex")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "another home"))
    preview = manager.preview(target_for(manager, "codex")["profile_id"])
    assert not preview["can_connect"] and preview["error"] == "profile_unconfirmed"
    assert not path.exists()


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_documented_default_profiles(tmp_path, monkeypatch, platform):
    import sys
    from alture_jarvis.connect2 import Connections
    service = _service(tmp_path)
    service.home.mkdir()
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.delenv("HERMES_DATA_DIR_SUFFIX", raising=False)
    monkeypatch.setattr(sys, "platform", platform)
    profiles = {p.client: p.path for p in Connections(service).profiles()}
    hermes_dir = service.localappdata / "hermes" if platform == "win32" else service.home / ".hermes"
    assert profiles == {
        "hermes": hermes_dir / "config.yaml", "gemini": service.home / ".gemini/settings.json",
        "antigravity": service.home / ".gemini/config/mcp_config.json", "vscode": None,
        "cursor": service.home / ".cursor/mcp.json", "codex": service.home / ".codex/config.toml",
    }
