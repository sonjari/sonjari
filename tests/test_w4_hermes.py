"""Profile, editor and host evidence fixtures for the Hermes connection."""

import os
from pathlib import Path

import pytest
import yaml

from alture_jarvis import hook_settings
from test_mcp_connect import _service


@pytest.fixture
def profile(tmp_path, monkeypatch):
    svc = _service(tmp_path)
    directory = svc.localappdata / "hermes"
    directory.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(directory))
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11434")
    monkeypatch.delenv("HERMES_DATA_DIR_SUFFIX", raising=False)
    svc.config.model_roles["chat"] = "local:target"
    svc.config.model_num_ctx["chat"] = 131072
    path = directory / "config.yaml"
    path.write_bytes(b"\xef\xbb\xbf# keep\r\nmodel:\r\n  provider: ollama-local\r\n"
                     b"  default: old # choice\r\n  context_length: 65536 # window\r\n"
                     b"mcp_servers: {}\r\nother: old\r\n")
    return svc, path


def link(source, target):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(source))
    else:
        source.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("disconnect", [False, True])
def test_bound_junction_retarget_never_writes(profile, disconnect):
    svc, path = profile
    first = path.parent.rename(path.parent.with_name("first"))
    second = first.with_name("second")
    second.mkdir()
    link(path.parent, first)
    plan = svc.preview_hermes()
    if disconnect:
        assert svc.connect_hermes(plan["plan_id"])["ok"]
    (second / path.name).write_bytes(path.read_bytes())
    def snapshot(directory):
        return {p.relative_to(directory): p.read_bytes() if p.is_file() else None for p in directory.rglob("*")}
    before = [snapshot(first), snapshot(second)]
    if os.name == "nt":
        path.parent.rmdir()
    else:
        path.parent.unlink()
    link(path.parent, second)
    result = svc.remove("hermes") if disconnect else svc.connect_hermes(plan["plan_id"])
    assert not result["ok"] and result["status"] == "conflict"
    assert [snapshot(first), snapshot(second)] == before


def test_recreated_parent_with_same_path_is_not_the_plan(profile):
    svc, path = profile
    plan = svc.preview_hermes()
    original = path.parent.rename(path.parent.with_name("previous"))
    path.parent.mkdir()
    path.write_bytes((original / path.name).read_bytes())
    result = svc.connect_hermes(plan["plan_id"])
    assert result["status"] == "conflict" and result["backups"] == []
    assert list(path.parent.iterdir()) == [path]


def test_external_save_in_publish_gap(profile, monkeypatch):
    svc, path = profile
    original = path.read_bytes()
    plan = svc.preview_hermes()
    publish = hook_settings._put_absent
    def save_first(src, dst):
        if src.suffix == ".new":
            dst.write_bytes(b"user: saved\n")
        publish(src, dst)
    monkeypatch.setattr(hook_settings, "_put_absent", save_first)
    result = svc.connect_hermes(plan["plan_id"])
    assert result["status"] == "conflict" and path.read_bytes() == b"user: saved\n"
    assert Path(result["backups"][0]).read_bytes() == original


@pytest.mark.parametrize("user_edit", [False, True])
def test_receipt_failure_and_restart(profile, monkeypatch, tmp_path, user_edit):
    from alture_jarvis import hermes_connect

    svc, path = profile
    original = path.read_bytes()
    plan = svc.preview_hermes()
    def disk_full(*args):
        if user_edit:
            path.write_bytes(path.read_bytes() + b"neighbor: mine\r\n")
        raise OSError("receipt unavailable")
    with monkeypatch.context() as patch:
        patch.setattr(hermes_connect, "_finish_receipt", disk_full)
        result = svc.connect_hermes(plan["plan_id"])
    assert result["status"] == "conflict"
    backup = Path(result["backups"][0])
    assert backup.read_bytes() == original
    saved = path.read_bytes()
    fresh = _service(tmp_path)
    retried = fresh.apply("hermes")
    if user_edit:
        assert retried["status"] == fresh.remove("hermes")["status"] == "conflict"
        assert saved.endswith(b"neighbor: mine\r\n")
    else:
        assert retried["ok"] and fresh.remove("hermes")["ok"]
        return
    assert path.read_bytes() == saved and backup.read_bytes() == original


@pytest.mark.parametrize("server_key", ["sonjari", "alture-jarvis", "ontelic"])
def test_b1_receiptless_upgrade_in_place(profile, tmp_path, server_key):
    from alture_jarvis.mcp_connect import package_src
    svc, path = profile
    # 130eeec81681 server_entry, with installation-specific values from this fixture.
    fixture = f"""mcp_servers:
  {server_key}:
    command: '{svc.python}'
    args: [-m, alture_jarvis.mcp_server]
    env:
      PYTHONPATH: '{package_src()}'
      PYTHONIOENCODING: utf-8
      JARVIS_BASE_URL: http://127.0.0.1:{svc.config.port}
      JARVIS_TOKEN_FILE: '{Path(svc.config.data_dir) / "control.token"}'
      JARVIS_MCP_MAX_RISK: L1
  other: {{command: test}}
"""
    path.write_bytes(fixture.encode())
    plan = svc.preview_hermes()
    assert plan["can_connect"] and not plan["receipt_id"]
    assert not (Path(svc.config.data_dir) / "hermes-receipts").exists()
    result = svc.connect_hermes(plan["plan_id"])
    assert result["ok"] and result["receipt_id"] and result["backups"] == []
    assert svc.connect_hermes(plan["plan_id"])["receipt_id"] == result["receipt_id"]
    fresh = _service(tmp_path)
    assert fresh.verify("hermes")["rule"]["server_key"] == server_key
    assert path.read_bytes() == fixture.encode()
    assert fresh.disconnect_hermes(str(path), result["receipt_id"])["ok"]
    assert yaml.safe_load(path.read_bytes())["mcp_servers"] == {"other": {"command": "test"}}


@pytest.mark.parametrize("field", ["JARVIS_BASE_URL", "JARVIS_TOKEN_FILE", "PYTHONPATH",
                                   "JARVIS_MCP_MAX_RISK", "EXTRA", "command", "args", "url"])
def test_near_match_unowned_server_is_foreign(profile, field):
    svc, path = profile
    entry = svc.entry()
    if field in ("command", "args", "url"):
        entry[field] = ["-m", "different.module"] if field == "args" else "other"
    else:
        entry["env"][field] = "other"
    original = yaml.safe_dump({"mcp_servers": {"sonjari": entry}}).encode()
    path.write_bytes(original)
    for action in (svc.apply, svc.remove, svc.verify):
        result = action("hermes")
        assert result.get("error") == "server_name_conflict"
    assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]


def test_first_profile_rejects_external_create_after_preview(profile):
    svc, path = profile
    path.unlink()
    path.parent.rmdir()
    svc.which = lambda name: "hermes.exe" if name == "hermes" else None
    plan = svc.preview_hermes()
    assert plan["can_connect"] and not path.parent.exists()
    other = svc.home / "other"
    other.mkdir()
    link(path.parent, other)
    assert svc.connect_hermes(plan["plan_id"])["status"] == "conflict"
    assert list(other.iterdir()) == []


def test_first_profile_rechecks_parent_identity(profile):
    svc, path = profile
    path.unlink()
    path.parent.rmdir()
    svc.which = lambda name: "hermes.exe" if name == "hermes" else None
    plan = svc.preview_hermes()
    moved = svc.localappdata.rename(svc.localappdata.with_name("previous-local"))
    svc.localappdata.mkdir()
    assert svc.connect_hermes(plan["plan_id"])["status"] == "conflict"
    assert list(moved.iterdir()) == list(svc.localappdata.iterdir()) == []


def test_verify_existing_registration_issues_only_receipt(profile):
    svc, path = profile
    original = yaml.safe_dump({"mcp_servers": {"sonjari": svc.entry()}}).encode()
    path.write_bytes(original)
    assert svc.verify("hermes", receipt_id="stale")["error"] == "receipt_conflict"
    assert not (Path(svc.config.data_dir) / "hermes-receipts").exists()
    check = svc.verify("hermes")
    assert check["status"] == "pending_human_verify" and check["receipt_id"]
    assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]
    assert svc.apply("hermes")["receipt_id"] == check["receipt_id"]
    assert path.read_bytes() == original
    assert (path.parent / "skills/sonjari-guide/SKILL.md").is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows app execution alias")
@pytest.mark.parametrize("alias", ["ontelic-mcp.exe", "alture-jarvis-mcp.exe"])
def test_exact_packaged_alias_updates_only_owned_command(profile, monkeypatch, alias):
    from alture_jarvis import mcp_connect as mc
    svc, path = profile
    monkeypatch.setattr(svc, "_python_override", None)
    monkeypatch.setenv("LOCALAPPDATA", str(svc.localappdata))
    monkeypatch.setattr(mc.msix, "is_packaged", lambda: True)
    monkeypatch.setattr(mc.msix, "external_path", lambda p: p)
    monkeypatch.setattr(mc.msix, "hidden_from_other_apps", lambda *a, **kw: False)
    wanted = svc.entry()
    command = Path(wanted["command"])
    def fixture(executable):
        return yaml.safe_dump({"mcp_servers": {"ontelic": {**wanted, "command": str(executable)}}}).encode()
    foreign = fixture(svc.home / alias)
    path.write_bytes(foreign)
    assert svc.apply("hermes")["error"] == "server_name_conflict" and path.read_bytes() == foreign
    original = fixture(command.with_name(alias))
    path.write_bytes(original)
    result = svc.apply("hermes")
    assert result["receipt_id"] and Path(result["backups"][0]).read_bytes() == original
    assert yaml.safe_load(path.read_bytes()) == {"mcp_servers": {"ontelic": wanted}}


@pytest.mark.skipif(os.name != "nt", reason="Windows app execution alias")
@pytest.mark.parametrize("packaged_now", [True, False])
def test_upgrade_between_known_launchers(profile, monkeypatch, packaged_now):
    from alture_jarvis import mcp_connect as mc
    svc, path = profile
    monkeypatch.setenv("LOCALAPPDATA", str(svc.localappdata))
    monkeypatch.setattr(mc.msix, "is_packaged", lambda: not packaged_now)
    monkeypatch.setattr(mc.msix, "external_path", lambda p: p)
    monkeypatch.setattr(mc.msix, "hidden_from_other_apps", lambda *a, **kw: False)
    native_python = svc.python
    old = mc.server_entry(svc.config, python=native_python if packaged_now else None)
    monkeypatch.setattr(mc.msix, "is_packaged", lambda: packaged_now)
    monkeypatch.setattr(svc, "_python_override", None if packaged_now else native_python)
    original = yaml.safe_dump({"mcp_servers": {"sonjari": old}}).encode()
    path.write_bytes(original)
    result = svc.apply("hermes")
    assert result["receipt_id"] and Path(result["backups"][0]).read_bytes() == original
    assert yaml.safe_load(path.read_bytes())["mcp_servers"]["sonjari"] == svc.entry()


def test_retry_after_transient_busy_publishes_once(profile, monkeypatch):
    from alture_jarvis import mcp_connect as mc
    svc, path = profile
    original = path.read_bytes()
    publish = hook_settings._put_absent
    attempts = []
    def busy_once(src, dst):
        if src.suffix == ".new" and dst.name == path.name:
            attempts.append(src)
            if len(attempts) == 1:
                raise PermissionError
        publish(src, dst)
    monkeypatch.setattr(hook_settings, "_put_absent", busy_once)
    monkeypatch.setattr(mc.time, "sleep", lambda _: None)
    result = svc.apply("hermes")
    assert result["ok"] and len(attempts) == 2 and len(result["backups"]) == 1
    assert original == Path(result["backups"][0]).read_bytes()


def test_late_permission_error_keeps_intent_and_external_save(profile, monkeypatch, tmp_path):
    svc, path = profile
    original = path.read_bytes()
    publish = hook_settings._publish
    def late_error(*args, **kwargs):
        publish(*args, **kwargs)
        path.write_bytes(path.read_bytes() + b"neighbor: saved\r\n")
        raise PermissionError
    monkeypatch.setattr(hook_settings, "_publish", late_error)
    result = svc.apply("hermes")
    assert result["status"] == "conflict" and original == Path(result["backups"][0]).read_bytes()
    assert _service(tmp_path).apply("hermes")["error"] == "receipt_conflict"
    assert path.read_bytes().endswith(b"neighbor: saved\r\n")


@pytest.mark.parametrize("match", [False, True])
def test_only_selected_model_scalars_change(profile, monkeypatch, match):
    svc, path = profile
    monkeypatch.setenv("OLLAMA_MAX_LOADED_MODELS", "1")
    original = path.read_bytes()
    plan = svc.preview_hermes()
    overlap = plan["model_overlap"]
    assert overlap["sonjari"] == {"name": "local:target", "context_length": 131072}
    assert "OLLAMA_MAX_LOADED_MODELS" in overlap["warning"] and overlap["choice"]["default"] is False
    assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]
    result = svc.connect_hermes(plan["plan_id"], match_model=match)
    assert result["ok"] and Path(result["backups"][0]).read_bytes() == original
    connected = path.read_bytes()
    expected = original.replace(b"old # choice", b'"local:target" # choice').replace(b"65536", b"131072") if match else original
    assert connected.split(b"mcp_servers:")[0] == expected.split(b"mcp_servers:")[0]
    assert connected.endswith(b"other: old\r\n")
    path.write_bytes(connected + b"neighbor: mine\r\n")
    assert svc.remove("hermes")["ok"]
    assert path.read_bytes() == expected + b"neighbor: mine\r\n"


@pytest.mark.parametrize("change", ["remote", "same", "window_only"])
def test_overlap_boundaries(profile, change):
    svc, path = profile
    raw = path.read_bytes().replace(b"default: old", b"default: local:target")
    if change == "same":
        raw = raw.replace(b"65536", b"131072")
    if change == "remote":
        raw = raw.replace(b"provider: ollama-local", b"provider: ollama-local\r\n  base_url: https://remote.invalid/v1")
    path.write_bytes(raw)
    plan = svc.preview_hermes()
    assert bool(plan["model_overlap"]) == (change == "window_only")


def test_verify_returns_host_task_without_spawning(profile, monkeypatch):
    svc, path = profile
    assert svc.apply("hermes")["ok"]
    monkeypatch.setattr(svc, "_verify_entry", lambda *_: pytest.fail("stdio probe"))
    check = svc.verify("hermes")
    assert check["status"] == "pending_human_verify" and check["label"] == "연결 확인"
    assert check["host_task_passed"] is None and "공식 연동" not in str(check)
    assert "chat" in check["command"]["argv"] and check["command"]["env"]["HERMES_HOME"] == str(path.parent)
    assert "sonjari_task_status" in check["query"] and "job_id" in check["query"]
    assert check["rule"]["expected_h1"] == "Example Domain"
    assert check["rule"]["match"] == ["profile", "server_key", "job_id"]
    assert check["rule"]["job"] == {"origin": "mcp", "status": "completed"}


def test_b1_provider_model_and_catalogue_key(profile):
    svc, path = profile
    fixture = (b"model:\r\n  provider: custom:ollama-local\r\n  default: old # chosen\r\n"
               b"  ollama_num_ctx: 131072\r\nproviders:\r\n  ollama-local:\r\n"
               b"    api: http://localhost:11434/v1\r\n    model: old # route\r\n"
               b"    models:\r\n      old: {context_length: 131072} # entry\r\n"
               b"  another: {model: old}\r\nmcp_servers: {}\r\n")
    path.write_bytes(fixture)
    assert svc.apply("hermes")["ok"]
    original = path.read_bytes()
    plan = svc.preview_hermes()
    result = svc.connect_hermes(plan["plan_id"], match_model=True)
    assert result["ok"] and Path(result["backups"][0]).read_bytes() == original
    expected = original.replace(b"old #", b'"local:target" #').replace(b'      old:', b'      "local:target":')
    assert path.read_bytes() == expected and svc.preview_hermes()["model_overlap"] is None


def test_http_requires_explicit_choice_and_live_plan(profile, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alture_jarvis import mcp_connect
    from alture_jarvis.api import create_app

    svc, path = profile
    original = path.read_bytes()
    monkeypatch.setattr(mcp_connect, "ConnectService", lambda *a, **kw: svc)
    app = create_app(svc.config, start_services=False)
    base = "/v1/setup/connect/hermes"
    with TestClient(app, headers={"X-JARVIS-TOKEN": svc.config.control_token}) as http:
        plan = http.post(base + "/preview", json={"config_path": str(path)}).json()
        url = base + "/plans/" + plan["plan_id"] + "/connect"
        assert http.post(url, json={"match_model": "yes"}).status_code == 422
        assert path.read_bytes() == original
        svc.clock = lambda: plan["expires"]
        assert http.post(url, json={"match_model": True}).json()["status"] == "conflict"
        assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]


def test_receipt_does_not_own_modified_entry(profile, tmp_path):
    svc, path = profile
    assert svc.apply("hermes")["ok"]
    saved = path.read_bytes().replace(b"JARVIS_MCP_MAX_RISK", b"MY_CHANGED_POLICY")
    path.write_bytes(saved)
    fresh = _service(tmp_path)
    assert fresh.remove("hermes")["error"] == "server_name_conflict"
    assert path.read_bytes() == saved


def test_named_profile_cannot_leave_hermes_root(profile):
    svc, default = profile
    other = svc.localappdata / "unrelated"
    other.mkdir()
    path = other / "config.yaml"
    path.write_bytes(b"mcp_servers: {}\n")
    profiles = default.parent / "profiles"
    profiles.mkdir()
    selected = profiles / "work"
    link(selected, other)
    result = svc.preview_hermes(str(selected / path.name))
    assert result["error"] == "invalid_config_path" and not result["can_connect"]
    assert list(other.iterdir()) == [path]


def test_stale_receipt_cannot_disconnect_reinstall(profile):
    svc, path = profile
    first = svc.apply("hermes")["receipt_id"]
    assert svc.disconnect_hermes(str(path), first)["ok"]
    assert svc.disconnect_hermes(str(path), first)["ok"]
    second = svc.apply("hermes")["receipt_id"]
    saved = path.read_bytes()
    assert first != second
    assert svc.disconnect_hermes(str(path), first)["status"] == "conflict"
    assert path.read_bytes() == saved
    assert svc.disconnect_hermes(str(path), second)["ok"]


def test_publication_denied_restores_original_and_backup(profile, monkeypatch):
    svc, path = profile
    original = path.read_bytes()
    publish = hook_settings._put_absent
    def deny_new(src, dst):
        if src.suffix == ".new":
            raise PermissionError
        publish(src, dst)
    monkeypatch.setattr(hook_settings, "_put_absent", deny_new)
    result = svc.apply("hermes")
    assert result["error"] == "config_write_failed"
    assert path.read_bytes() == Path(result["backups"][0]).read_bytes() == original
