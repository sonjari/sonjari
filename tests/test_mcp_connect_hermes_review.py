"""W1 재현. 모든 설정과 실행 경로는 시험용 홈 안에 둔다."""

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from test_mcp_connect import _config, _service

from alture_jarvis import mcp_connect


@pytest.fixture
def setup(tmp_path, monkeypatch):
    service = _service(tmp_path)
    for key in ("HERMES_HOME", "HERMES_DATA_DIR_SUFFIX"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(mcp_connect.sys, "platform", "win32")
    path = service.localappdata / "hermes" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"theme: light\n")
    return service, path


def _write_entry(path, entry):
    path.write_text(yaml.safe_dump({"mcp_servers": {"sonjari": entry}}), encoding="utf-8")


@pytest.mark.parametrize("edit", ["content", "timestamp", "delete"])
def test_external_save_after_backup_wins(setup, monkeypatch, edit):
    service, path = setup
    original = path.read_bytes()
    before = path.stat()
    backup = mcp_connect._backup

    def save_after_backup(path, clock):
        saved = backup(path, clock)
        if edit == "delete":
            path.unlink()
        elif edit == "timestamp":
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
        else:
            path.write_bytes(b"theme: dark!\n")
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        return saved

    monkeypatch.setattr(mcp_connect, "_backup", save_after_backup)
    result = service.apply("hermes")
    assert not result["ok"] and result["error"] == "config_changed" and result["retry"]
    assert Path(result["backups"][0]).read_bytes() == original
    if edit == "delete":
        assert not path.exists()
    else:
        assert path.read_bytes() == (original if edit == "timestamp" else b"theme: dark!\n")


@pytest.mark.parametrize("when", ["before_replace", "during_retry"])
def test_last_check_also_runs_on_replace_retry(setup, monkeypatch, when):
    from alture_jarvis import hook_settings
    service, path = setup
    _write_entry(path, service.entry())
    original = path.read_bytes()
    external = original + b"# saved in editor\n"
    if when == "before_replace":
        copy = mcp_connect._copy_config_mode

        def edit_after_staging(src, dst):
            copy(src, dst)
            if dst.suffix == ".new":
                path.write_bytes(external)

        monkeypatch.setattr(hook_settings, "_copy_config_mode", edit_after_staging)
    else:
        publish = Path.rename
        attempts = []

        def busy_once(src, dst):
            if src.name == path.name and dst.suffix == ".displaced" and not attempts:
                attempts.append(src)
                raise PermissionError
            return publish(src, dst)

        monkeypatch.setattr(Path, "rename", busy_once)
        monkeypatch.setattr(mcp_connect.time, "sleep", lambda _: path.write_bytes(external))
    result = service.remove("hermes")
    assert result["error"] == "config_changed" and result["retry"]
    assert path.read_bytes() == external and Path(result["backups"][0]).read_bytes() == original
    assert set(path.parent.iterdir()) == {path, Path(result["backups"][0])}


def test_new_file_cannot_replace_an_external_create(setup, monkeypatch):
    service, path = setup
    path.unlink()
    owner, name = (Path, "rename") if os.name == "nt" else (os, "link")
    publish = getattr(owner, name)

    def create_first(src, dst):
        path.write_bytes(b"theme: new\n")
        return publish(src, dst)

    monkeypatch.setattr(owner, name, create_first)
    result = service.apply("hermes")
    assert result["error"] == "config_changed" and result["retry"]
    assert path.read_bytes() == b"theme: new\n" and list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("difference", ["url", "command", "args", "marker", "null"])
def test_foreign_namesake_is_preserved(setup, difference):
    service, path = setup
    foreign = service.entry()
    if difference == "null":
        foreign = None
    else:
        key = "env" if difference == "marker" else difference
        foreign[key] = {"url": "https://example.invalid/mcp", "args": ["other"],
                        "command": "other", "env": {"TEAM_MODE": "local"}}[key]
    _write_entry(path, foreign)
    before = path.read_bytes()
    for action in (service.remove, service.apply):
        result = action("hermes")
        assert not result["ok"] and result["error"] == "server_name_conflict"
        assert path.read_bytes() == before and list(path.parent.iterdir()) == [path]


def test_profile_choices_work_through_scan_apply_verify_and_remove(setup, monkeypatch):
    service, default = setup
    profile = service.home / "work profile" / "config.yaml"
    profile.parent.mkdir(parents=True)
    profile.write_bytes(b"theme: work\n")
    monkeypatch.setenv("TEST_PROFILE_DIR", str(profile.parent))
    monkeypatch.setenv("HERMES_HOME", "  ${TEST_PROFILE_DIR}  ")
    rows = service.scan()["clients"]
    row = next(r for r in rows if r["id"] == "hermes")
    assert row["preview"]["path"] == str(profile)
    assert set(row["preview"]["existing"]) == {str(default), str(profile)}
    for action in (service.apply, service.remove, service.verify):
        assert action("hermes")["error"] == "config_path_required"
    chosen = next(r for r in rows if r["id"] != "hermes" and str(profile) in r["name"])
    assert service.apply(chosen["id"])["ok"]
    assert default.read_bytes() == b"theme: light\n"
    assert service.apply(f"hermes:{service.home / 'unlisted.yaml'}")["error"] == "invalid_config_path"
    monkeypatch.setattr(service, "_verify_entry", lambda entry, timeout: {"ok": True})
    assert service.verify(chosen["id"])["ok"]
    assert service.remove(chosen["id"])["ok"]
    assert yaml.safe_load(profile.read_bytes())["mcp_servers"] == {}
    assert default.read_bytes() == b"theme: light\n"


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_default_suffix(setup, monkeypatch, platform):
    service, original = setup
    monkeypatch.setattr(mcp_connect.sys, "platform", platform)
    monkeypatch.setenv("HERMES_DATA_DIR_SUFFIX", "-dev")
    home = service.localappdata / "hermes-dev" if platform == "win32" else service.home / ".hermes-dev"
    home.mkdir()
    assert service.apply("hermes")["paths"] == [str(home / "config.yaml")]
    assert (home / "config.yaml").is_file() and original.read_bytes() == b"theme: light\n"


def test_replace_copies_file_permissions_before_publish(setup, monkeypatch):
    service, path = setup
    path.chmod(0o600)
    copied = []
    copymode = mcp_connect.shutil.copymode
    replace = Path.replace

    def record(src, dst, **kwargs):
        copymode(src, dst, **kwargs)
        copied.append(Path(dst))

    def publish(src, dst):
        assert src in copied
        if os.name == "posix":
            assert stat.S_IMODE(src.stat().st_mode) == 0o600
        return replace(src, dst)

    monkeypatch.setattr(mcp_connect.shutil, "copymode", record)
    monkeypatch.setattr(Path, "replace", publish)
    assert service.apply("hermes")["ok"] and service.remove("hermes")["ok"]
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.fixture
def windows_acl(tmp_path):
    import ctypes
    from ctypes import wintypes

    if os.name != "nt":
        pytest.skip("Windows DACL")
    flags = wintypes.DWORD()
    assert ctypes.windll.kernel32.GetVolumeInformationW(tmp_path.anchor, None, 0, None, None,
                                                        ctypes.byref(flags), None, 0)
    if not flags.value & 8:  # FILE_PERSISTENT_ACLS
        pytest.skip("시험 볼륨이 파일별 ACL을 지원하지 않음")
    saved = tmp_path / "observed-acl.txt"

    def acl(file):
        subprocess.run(["icacls", str(file), "/save", str(saved)], check=True, capture_output=True)
        sddl = saved.read_text(encoding="utf-16-le").splitlines()[1]
        flags, opening, entries = sddl.partition("(")
        return flags.replace("AI", "").replace("AR", "") + opening + entries

    return acl


@pytest.fixture
def user_sid(windows_acl):
    output = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"])
    return re.search(rb"S-1-[0-9-]+", output).group().decode("ascii")


def test_inherited_windows_acl_on_two_empty_siblings(setup, windows_acl):
    _, path = setup
    src, dst = path.parent / "source", path.parent / "target"
    src.touch()
    dst.touch()
    before = windows_acl(src)
    mcp_connect._copy_config_mode(src, dst)
    assert windows_acl(dst) == before


@pytest.mark.parametrize("profile", [False, True], ids=["default", "hermes-home"])
def test_protected_windows_acl_survives_on_config_and_backup(setup, windows_acl, user_sid, monkeypatch, profile):
    service, path = setup
    if profile:
        profile_dir = path.parent.rename(service.home / "private profile")
        path = profile_dir / path.name
        monkeypatch.setenv("HERMES_HOME", str(profile_dir))
    # The directory permits atomic replacement. Only this user can read the file.
    subprocess.run(["icacls", str(path.parent), "/grant", f"*{user_sid}:(DC)"], check=True, capture_output=True)
    subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"*{user_sid}:(R)"], check=True, capture_output=True)
    before = windows_acl(path)
    assert re.fullmatch(r"D:P\(A;;FR;;;[^)]+\)", before)
    assert before != windows_acl(path.parent)
    for action in (service.apply, service.remove):
        original = path.read_bytes()
        result = action("hermes")
        assert result["ok"], result
        backup = Path(result["backups"][0])
        assert windows_acl(path) == windows_acl(backup) == before
        assert backup.read_bytes() == original


@pytest.mark.parametrize("discard_acl_write", [False, True], ids=["copied", "mismatch"])
def test_explicit_ace_with_inheritance(setup, windows_acl, user_sid, monkeypatch, discard_acl_write):
    import ctypes

    service, path = setup
    subprocess.run(["icacls", str(path), "/grant", f"*{user_sid}:(R)"], check=True, capture_output=True)
    expected = windows_acl(path)
    original = path.read_bytes()
    if discard_acl_write:
        security = ctypes.WinDLL("advapi32", use_last_error=True)
        monkeypatch.setattr(security, "SetNamedSecurityInfoW", lambda *args: 0)
        load_dll = ctypes.WinDLL
        monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kw: security if name == "advapi32" else load_dll(name, **kw))
        monkeypatch.setattr(mcp_connect.shutil, "copyfileobj", lambda *args: pytest.fail("ACL mismatch before copy"))
    result = service.apply("hermes")
    if discard_acl_write:
        assert not result["ok"] and result["error"] == "config_write_failed" and "권한" in result["detail"]
        assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]
    else:
        assert result["ok"], result
        assert windows_acl(path) == windows_acl(result["backups"][0]) == expected


def test_user_env_is_kept_on_noop_and_managed_env_refresh(setup, monkeypatch):
    service, path = setup
    entry = service.entry()
    entry["env"]["TEAM_MODE"] = "local"
    _write_entry(path, entry)
    unowned = path.read_bytes()
    assert service.apply("hermes")["error"] == "server_name_conflict" and path.read_bytes() == unowned
    path.write_bytes(b"mcp_servers: {}\n")
    with monkeypatch.context() as patch:
        patch.setattr(service, "entry", lambda: entry)
        assert service.apply("hermes")["ok"]
    original = path.read_bytes()
    assert service.apply("hermes")["backups"] == [] and original == path.read_bytes()
    service.config.port += 1
    assert service.apply("hermes")["ok"]
    env = yaml.safe_load(path.read_bytes())["mcp_servers"]["sonjari"]["env"]
    assert env == {**service.entry()["env"], "TEAM_MODE": "local"}


def test_constructor_exception_only_affects_hermes(setup):
    service, path = setup
    original = b'count: !!int ""\n'
    path.write_bytes(original)
    rows = {r["id"]: r for r in service.scan()["clients"]}
    assert rows["hermes"]["reason"] == "config_not_yaml"
    assert {"cursor", "codex", "claude_desktop", "claude_code"} <= rows.keys()
    for action in (service.apply, service.remove):
        assert action("hermes")["error"] == "config_not_yaml"
    assert path.read_bytes() == original


def test_http_verify_checks_requested_registration(setup, monkeypatch, tmp_path):
    from alture_jarvis.api import create_app

    service, path = setup
    monkeypatch.setattr(mcp_connect, "ConnectService", lambda *args, **kwargs: service)
    monkeypatch.setattr(service, "_verify_entry", lambda *args: {"ok": True, "tool_count": 1})
    config = _config(tmp_path)
    app = create_app(config, start_services=False)
    with TestClient(app, headers={"X-JARVIS-TOKEN": config.control_token}) as http:
        verify = "/v1/setup/connect/verify"
        assert http.post(verify, json={"client": "hermes"}).json()["error"] == "not_registered"
        assert http.post(verify).json()["ok"] and http.post(verify, json={}).json()["ok"]
        other = service.home / ".hermes" / "config.yaml"
        other.parent.mkdir()
        other.write_bytes(b"# leave alone\n")
        target = {"client": "hermes", "config_path": str(path)}
        assert http.post(verify, json={"client": "hermes"}).json()["error"] == "config_path_required"
        assert http.post("/v1/setup/connect/apply", json=target).json()["ok"]
        assert http.post(verify, json=target).json()["ok"]
        assert http.post("/v1/setup/connect/remove", json=target).json()["ok"]
        assert other.read_bytes() == b"# leave alone\n"


@pytest.mark.parametrize("header", ["|-", ">2-"])
def test_refresh_preserves_block_scalar_header_in_place(setup, header, monkeypatch):
    service, path = setup
    entry = service.entry()
    field = f"    notes: {header} # keep my header\n      # literal body\n".encode()
    note = yaml.safe_load(field)["notes"]
    _write_entry(path, entry)
    unowned = path.read_bytes() + field
    path.write_bytes(unowned)
    assert service.remove("hermes")["error"] == "server_name_conflict" and path.read_bytes() == unowned
    path.write_bytes(b"mcp_servers: {}\n")
    with monkeypatch.context() as patch:
        patch.setattr(service, "entry", lambda: {**entry, "notes": note})
        assert service.apply("hermes")["ok"]
    _write_entry(path, entry)
    path.write_bytes(path.read_bytes() + field)
    service.config.port += 1
    assert service.apply("hermes")["ok"]
    assert field in path.read_bytes()
    assert service.remove("hermes")["ok"] and b"# keep my header" in path.read_bytes()
