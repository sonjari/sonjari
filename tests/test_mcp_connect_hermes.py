"""헤르메스 연결은 임시 프로필과 가짜 CLI에서만 시험한다."""

import codecs
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml
from test_mcp_connect import _config

from alture_jarvis import mcp_connect
from alture_jarvis.mcp_connect import SERVER_NAME, ConnectService


@pytest.fixture
def service(tmp_path, monkeypatch):
    home = tmp_path / "사용자 폴더"
    local = home / "AppData" / "Local"
    for name, path in (("HERMES_HOME", home / ".hermes"), ("HOME", home), ("USERPROFILE", home), ("LOCALAPPDATA", local),
                       ("APPDATA", home / "AppData" / "Roaming")):
        monkeypatch.setenv(name, str(path))

    def run(cmd, **kwargs):
        assert cmd == ["hermes.exe", "--version"]
        return subprocess.CompletedProcess(cmd, 0, "Hermes Agent v1.2.3\n", "")

    return ConnectService(_config(home), which=lambda name: "hermes.exe" if name == "hermes" else None,
                          run=run, processes=list, python=str(home / "실행 폴더" / "python.exe"))


def _row(service):
    return next(row for row in service.scan()["clients"] if row["id"] == "hermes")


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_new_install_previews_the_same_entry_it_writes_once(service, monkeypatch):
    service.home.mkdir(parents=True, exist_ok=True)  # OS user root exists before the first profile.
    entry = {**service.entry(), "args": ["사용자 인자", "# 인자"], "env": {"OPTION": "on"}}
    monkeypatch.setattr(mcp_connect, "server_entry", lambda *args, **kwargs: entry)
    row = _row(service)
    assert row["installed"] and "1.2.3" in row["version"]
    preview = row["preview"]
    path = Path(preview["path"])
    assert yaml.safe_load(preview["yaml"]) == {"mcp_servers": {SERVER_NAME: entry}}
    assert not path.exists() and not row["registered"]
    assert service.apply("hermes")["backups"] == []
    assert yaml.safe_load(path.read_bytes())["mcp_servers"] == {SERVER_NAME: entry}
    assert _row(service)["registered"]
    original = path.read_bytes()
    assert service.apply("hermes")["backups"] == [] and path.read_bytes() == original
    assert service.remove("hermes")["ok"]
    assert yaml.safe_load(path.read_bytes())["mcp_servers"] == {}
    assert service.remove("hermes")["backups"] == []
    assert not _row(service)["registered"]


def test_windows_requires_a_choice_and_only_changes_the_selected_file(service, monkeypatch):
    monkeypatch.setattr(mcp_connect.sys, "platform", "win32")
    local = service.localappdata / "hermes" / "config.yaml"
    home = service.home / ".hermes" / "config.yaml"
    monkeypatch.setenv("HERMES_HOME", str(local.parent))
    _write(home, b"# home\n")
    _write(local, b"# local\n")
    row = _row(service)
    assert row["preview"]["path"] == str(local)
    assert set(row["preview"]["candidates"]) == {str(home), str(local)}
    assert not row["can_apply"] and row["reason"] == "config_path_required"
    for action in (service.apply, service.remove):
        result = action("hermes")
        assert not result["ok"] and result["error"] == "config_path_required"
        assert set(result["config_paths"]) == {str(home), str(local)}
        assert result["paths"] == result["backups"] == []
        assert home.read_bytes() == b"# home\n" and local.read_bytes() == b"# local\n"
    selected = f"hermes:{local}"
    assert service.apply(selected)["paths"] == [str(local)]
    assert yaml.safe_load(local.read_bytes())["mcp_servers"][SERVER_NAME] == service.entry()
    assert service.remove(selected)["paths"] == [str(local)]
    assert yaml.safe_load(local.read_bytes())["mcp_servers"] == {}
    assert home.read_bytes() == b"# home\n"


@pytest.mark.parametrize("layout", [
    "mcp_servers: # servers\r\n    other: {command: 'hello'}  # keep\r\n",
    'mcp_servers: {other: {command: "hello"}} # keep\r\n',
])
def test_round_trip_preserves_comments_other_servers_and_backups(service, layout):
    path = service.home / ".hermes" / "config.yaml"
    original = codecs.BOM_UTF8 + ("# 첫 줄\r\n" + layout + "prompt: |-\r\n  # literal\r\n").encode()
    _write(path, original)
    service.clock = lambda: 1_780_000_000
    first = service.apply("hermes")
    assert first["ok"] and Path(first["backups"][0]).read_bytes() == original
    connected = path.read_bytes()
    assert b"# keep\r\n" in connected
    assert yaml.safe_load(connected)["mcp_servers"]["other"] == {"command": "hello"}
    removed = service.remove("hermes")
    assert removed["ok"] and Path(removed["backups"][0]).read_bytes() == connected
    assert Path(first["backups"][0]).read_bytes() == original
    assert path.read_bytes() == original


@pytest.mark.parametrize("original", [
    b"mcp_servers: [broken", b"mcp_servers: []\n", b"- root list\n", b"\xff\xfe\xff",
    b"mcp_servers: {}\nmcp_servers: {}\n", b"---\na: 1\n---\nb: 2\n",
    b"setting: !!bool invalid\n",
])
def test_unreadable_or_ambiguous_config_is_never_written(service, original):
    path = service.home / ".hermes" / "config.yaml"
    _write(path, original)
    assert not _row(service)["can_apply"]
    for action in (service.apply, service.remove):
        assert action("hermes")["error"] == "config_not_yaml"
    assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]


def test_verification_requires_matching_settings_and_host_job(service, monkeypatch):
    path = service.home / ".hermes" / "config.yaml"
    original = b"mcp_servers: {sonjari: {command: stale}}\n"
    _write(path, original)
    monkeypatch.setattr(service, "_verify_entry", lambda *_: pytest.fail("등록 전에 stdio를 실행함"))
    assert service.verify("hermes")["error"] == "server_name_conflict"
    result = service.apply("hermes")
    assert not result["ok"] and result["error"] == "server_name_conflict"
    assert result["paths"] == result["backups"] == []
    assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]
    path.unlink()  # 사용자가 충돌을 해소한 뒤에만 등록할 수 있다.
    assert service.verify("hermes")["error"] == "not_registered"
    assert service.apply("hermes")["ok"]

    check = service.verify("hermes", timeout=2)
    assert check["status"] == "pending_human_verify" and check["host_task_passed"] is None
    assert "job_id" in check["rule"]["match"] and check["rule"]["expected_h1"] == "Example Domain"


def test_msix_refuses_a_hidden_new_config_without_switching_paths(service, monkeypatch):
    monkeypatch.setattr(mcp_connect.sys, "platform", "win32")
    monkeypatch.setenv("JARVIS_FAKE_PACKAGE_FAMILY_NAME", "test_family")
    path = service.localappdata / "hermes" / "config.yaml"
    monkeypatch.setenv("HERMES_HOME", str(path.parent))
    path.parent.mkdir(parents=True)
    row = _row(service)
    assert not row["can_apply"] and row["reason"] == "msix_new_file_hidden"
    result = service.apply("hermes")
    assert result["error"] == row["reason"] and yaml.safe_load(result["manual"])["mcp_servers"]
    assert not path.exists() and not (service.home / ".hermes").exists()


def test_no_install_and_unavailable_cli_version(service):
    service.which = lambda _: None
    assert not _row(service)["installed"]
    assert service.apply("hermes")["error"] == "not_installed"
    (service.home / ".hermes").mkdir(parents=True)
    row = _row(service)
    assert row["installed"] and not row["version"] and row["can_apply"]


def test_shared_yaml_anchor_cannot_change_another_setting(service):
    path = service.home / ".hermes" / "config.yaml"
    original = b"defaults: &shared {other: {command: test}}\nmcp_servers: *shared\n"
    _write(path, original)
    assert not _row(service)["can_apply"]
    assert service.apply("hermes")["error"] == "yaml_edit_unsupported"
    assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]


def test_foreign_server_options_and_comments_survive_connect_and_disconnect(service):
    path = service.home / ".hermes" / "config.yaml"
    original = (b"mcp_servers:\n  sonjari: # my server\n    command: old\n"
                b"    trust: untrusted # my policy\n  # next server\n  other: {command: echo}\n")
    _write(path, original)
    for action in (service.apply, service.remove):
        result = action("hermes")
        assert not result["ok"] and result["error"] == "server_name_conflict"
        assert result["paths"] == result["backups"] == []
        assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]


def test_a_failed_atomic_replace_preserves_the_config_and_backup(service, monkeypatch):
    from alture_jarvis import hook_settings
    path = service.home / ".hermes" / "config.yaml"
    original = b"mcp_servers: {}\n"
    _write(path, original)

    publish = hook_settings._put_absent
    def locked(src, dst):
        if src.suffix == ".new":
            raise PermissionError()
        publish(src, dst)

    monkeypatch.setattr(hook_settings, "_put_absent", locked)
    monkeypatch.setattr(mcp_connect, "_REPLACE_RETRY_SEC", ())
    result = service.apply("hermes")
    assert result["error"] == "config_write_failed"
    assert Path(result["backups"][0]).read_bytes() == path.read_bytes() == original
    assert not path.with_name(path.name + ".jarvis-tmp").exists()


def test_a_redirect_after_write_is_reported_as_hidden(service, monkeypatch):
    path = service.home / ".hermes" / "config.yaml"
    _write(path, b"{}\n")
    checks = iter((False, True))
    monkeypatch.setattr(mcp_connect.msix, "hidden_from_other_apps", lambda *a, **kw: next(checks))
    result = service.apply("hermes")
    assert result["error"] == "msix_new_file_hidden"
    assert result["config_paths"] == [str(path)] and yaml.safe_load(result["manual"])["mcp_servers"]


def test_concurrent_clicks_share_one_backup(service):
    path = service.home / ".hermes" / "config.yaml"
    _write(path, b"mcp_servers: {}\n")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(service.apply, ("hermes", "hermes")))
    assert all(r["ok"] for r in results) and sum(len(r["backups"]) for r in results) == 1
    assert yaml.safe_load(path.read_bytes()) == {"mcp_servers": {SERVER_NAME: service.entry()}}

def test_config_write_uses_its_own_staging_file(tmp_path):
    path = tmp_path / "config.json"
    sibling = tmp_path / "config.json.jarvis-tmp"
    sibling.write_bytes(b"other writer")
    mcp_connect._atomic_write(path, "new")
    assert path.read_text() == "new" and sibling.read_bytes() == b"other writer"


def test_verify_transport_failure_returns_reason_code(monkeypatch):
    async def failed(awaitable, timeout):
        awaitable.close()
        raise OSError("fixture diagnostic text")

    monkeypatch.setattr(mcp_connect.asyncio, "wait_for", failed)
    assert mcp_connect.ConnectService._verify_entry({}, 1) == {
        "ok": False, "error": "mcp_probe_failed", "detail": "OSError: fixture diagnostic text"}
