"""Review counterexamples. All profiles, host events and delegate results are synthetic."""
import json
import os
import runpy
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from alture_jarvis import delegate_hook as hook, delegate_install, hook_settings, mcp_connect, scribe_hooks
from alture_jarvis.guide_skill import GuideSkillService
from test_w3_hook_owners import GROUP, MINE, ORIGINAL, service_at, switches


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return service_at(tmp_path)


@pytest.mark.parametrize("failure", ["delete", "move", "no_python", "exception", "timeout"])
def test_command_fails_open(service, monkeypatch, failure):
    src = service.home / "source"
    src.mkdir()
    script = src / "delegate_hook.py"
    script.write_text("raise SystemExit(2)" if failure == "exception" else
                      "import time\ntime.sleep(16)" if failure == "timeout" else "pass")
    monkeypatch.setattr(hook, "__file__", str(script))
    if failure == "no_python":
        monkeypatch.setattr(delegate_install, "_python", lambda: src / "missing_python.exe")
    assert switches(service)[2](True)["ok"]
    e = json.loads(service.settings_path().read_bytes())["hooks"]["PreToolUse"][0]["hooks"][0]
    if failure == "delete":
        script.unlink()
    if failure == "move":
        src.rename(service.home / "moved")
    done = subprocess.run([e["command"], *e["args"]], input=b"{}", capture_output=True, timeout=9)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")


def test_remove_after_relocation(service, monkeypatch):
    toggle = switches(service)[2]
    assert toggle(True)["ok"]
    monkeypatch.setattr(hook, "__file__", str(service.home / "relocated" / "delegate_hook.py"))
    assert toggle(False)["ok"]
    assert not service.settings_path().exists()


def test_scribe_foreign_server_and_token(service):
    path = service.settings_path()
    path.parent.mkdir()
    old = scribe_hooks.hook_commands(service.config)[0][2]
    foreign = old.replace("127.0.0.1:8091", "external.example:8111").replace(
        (service.config.data_dir / "control.token").as_posix(), "/foreign/control.token")
    raw = json.dumps({"hooks":{"SessionStart":[{"hooks":[{"command":foreign,"type":"command","timeout":15}]}]}}).encode()
    path.write_bytes(raw)
    for enable in (False, True, False):
        assert switches(service)[0](enable)["ok"]
        assert foreign in str(json.loads(path.read_bytes()))
    assert path.read_bytes() == raw


@pytest.mark.parametrize("delete", [False, True])
def test_last_check_race_preserves_both_versions(service, monkeypatch, delete):
    path = service.settings_path()
    original = b'{"user":"original"}'
    if delete:
        assert switches(service)[2](True)["ok"]
        original = path.read_bytes()
    else:
        path.parent.mkdir()
        path.write_bytes(original)
    concurrent = b'{"user":"concurrent save"}'
    read = mcp_connect._read_config_version
    visits = []
    def racing(target):
        result = read(target)
        if target == path:
            visits.append(True)
            if len(visits) == 2:
                target.write_bytes(concurrent)
        return result
    monkeypatch.setattr(hook_settings, "_read_config_version", racing)
    monkeypatch.setattr(mcp_connect, "_read_config_version", racing)
    result = switches(service)[2](not delete)
    assert not result["ok"] and result["error"] == "config_changed"
    assert path.read_bytes() == concurrent
    assert Path(result["backup"]).read_bytes() == original


@pytest.mark.parametrize("kind", ["guide", "delegate"])
def test_remove_block_between_user_lines(service, kind):
    path = service.home / ".codex" / "AGENTS.md"
    path.parent.mkdir()
    guide = GuideSkillService(home=service.home, state_dir=service.config.data_dir)
    if kind == "guide":
        on = lambda: guide.install_note("codex", [])
        off = lambda: guide.remove_note("codex")
    else:
        on = lambda: service.set_delegation_hook("codex", True)
        off = lambda: service.set_delegation_hook("codex", False)
    path.write_bytes(b"\xef\xbb\xbfbefore")
    assert on()["ok"]
    with path.open("ab") as f:
        f.write(b"after\r\nlast\n")
    assert off()["ok"]
    assert path.read_bytes() == b"\xef\xbb\xbfbefore\nafter\r\nlast\n"


def test_selected_profile_and_local_disable(service, monkeypatch):
    work = service.home / "work-profile"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(work))
    for toggle in switches(service):
        assert toggle(True)["ok"]
    assert (work / "settings.json").exists() and not (service.home / ".claude/settings.json").exists()
    project = service.home / "project"
    local = project / ".claude/settings.local.json"
    local.parent.mkdir(parents=True)
    local.write_text('{"disableAllHooks":true}')
    status = delegate_install.claude_status(service, project)
    assert status["installed"] and status["effective"] is False
    local.write_text('{"disableAllHooks":false}')
    status = delegate_install.claude_status(service, project)
    assert status["effective"] is None and status["project_allows_hooks"]
    events(service)("UserPromptSubmit", cwd=str(project), prompt="research")
    assert delegate_install.claude_status(service, project)["effective"] is True
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(service.home / "other"))
    assert not delegate_install.claude_status(service, project)["enabled"]


def test_project_hook_scan_requires_a_local_project(service, monkeypatch):
    for toggle in switches(service):
        assert toggle(True)["ok"]
    from pathlib import Path
    reads = []
    load = delegate_install._load_json

    def read(path):
        if str(path).startswith(("//", "\\\\")):
            reads.append(path)
            return {}
        return load(path)

    monkeypatch.setattr(delegate_install, "_load_json", read)
    result = delegate_install.claude_status(service, Path("//fixture.invalid/project"))
    assert result["reason"] == "project_unknown" and not reads


def events(service, sid="old"):
    def send(event, **fields):
        return hook.handle(service.config.data_dir, dict(session_id=sid, hook_event_name=event, **fields))
    return send


def read_page(send, name, ident, result):
    fields = dict(tool_name=name, tool_input={"url":"https://example.org/"+ident}, tool_use_id=ident)
    assert not send("PreToolUse", **fields)
    return send("PostToolUse", **fields, tool_response=result)


def ready(service):
    assert switches(service)[2](True)["ok"]
    hook.connection(service.config.data_dir, "old", True)
    send = events(service)
    send("UserPromptSubmit", prompt="research")
    return send


@pytest.mark.parametrize("method,result,expected", [
    ("navigate", {"isError":False}, False), ("get_page_text", {"content":[{"type":"text","text":"page"}]}, True),
    ("read_page", {"isError":False}, False), ("get_page_text", {"isError":True,"content":[{"type":"text","text":"error"}]}, False)])
def test_browser_read_evidence(service, method, result, expected):
    send = ready(service)
    assert not read_page(send, "mcp__Claude_Browser__"+method, "a", result)
    assert bool(read_page(send, "mcp__Claude_Browser__"+method, "b", result)) == expected


def test_clear_with_live_stdio(service, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from importlib.util import find_spec

    monkeypatch.setattr(delegate_install, "HOOK_SECONDS", 30)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "old")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(service.settings_path().parent))
    assert switches(service)[2](True)["ok"]
    e = delegate_install.groups(service)["PreToolUse"][0]["hooks"][0]
    def invoke(sid, event, **fields):
        payload = json.dumps(dict(session_id=sid, hook_event_name=event, **fields)).encode()
        env = dict(os.environ, CLAUDE_CODE_SESSION_ID=sid)
        done = subprocess.run([e["command"], *e["args"]], input=payload, env=env, capture_output=True, check=True)
        return json.loads(done.stdout) if done.stdout else None

    # Real stdio server and initialize/tools/list. Only its backing HTTP app is a fixture.
    boot = """
import sys, site, asyncio
site.addsitedir(sys.argv[1])
import httpx
from alture_jarvis import mcp_server, mcp_language
mcp_language.pick_language = lambda *args: "ko"
async def http(self):
    if self._client is None:
        def reply(req):
            data = {"build":"fixture","ok":True} if req.url.path == "/health" else []
            return httpx.Response(200, json=data)
        self._client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    return self._client
mcp_server.JarvisMcpBridge._http = http
asyncio.run(mcp_server._run())
"""
    sdk = Path(find_spec("mcp").origin).parents[1]
    env = dict(os.environ, JARVIS_TOKEN_FILE=str(service.config.data_dir / "control.token"),
               JARVIS_MCP_TOOL_WATCH_SEC="0.2", JARVIS_CONTROL_TOKEN="fixture")
    with subprocess.Popen([sys.executable, "-c", boot, str(sdk)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as child, ThreadPoolExecutor(1) as io:
        def rpc(method, params, number=None):
            req = dict(jsonrpc="2.0", method=method, params=params)
            if number:
                req["id"] = number
            child.stdin.write(json.dumps(req).encode() + b"\n")
            child.stdin.flush()
            if number:
                line = io.submit(child.stdout.readline).result(timeout=60)
                assert line, child.stderr.read(1000)
                return json.loads(line)["result"]
        try:
            rpc("initialize", {"protocolVersion":"2025-11-25","capabilities":{},
                "clientInfo":{"name":"claude-code","version":"fixture"}}, 1)
            rpc("notifications/initialized", {})
            listed = rpc("tools/list", {}, 2)
            assert any(t["name"] == "sonjari_task" for t in listed["tools"])
            invoke("old", "SessionEnd", reason="clear")
            def send(event, **fields):
                return invoke("new", event, **fields)
            send("UserPromptSubmit", prompt="research")
            assert not read_page(send, "WebFetch", "a", {"code":200,"result":"page"})
            assert read_page(send, "WebFetch", "b", {"code":200,"result":"page"})
            assert child.poll() is None
        finally:
            child.kill()
    # A separate host receives no lease for this new session.
    other = events(service, "unrelated")
    other("UserPromptSubmit", prompt="research")
    assert not read_page(other, "WebFetch", "c", {"code":200,"result":"page"})
    assert not read_page(other, "WebFetch", "d", {"code":200,"result":"page"})


@pytest.mark.parametrize("locked", ["settings", "session"])
def test_locked_event_breaks_streak(service, locked):
    send = ready(service)
    good = {"code":200,"result":"page"}
    assert not read_page(send, "WebFetch", "a", good)
    directory = service.config.data_dir
    target = directory / "hook-settings.sqlite3" if locked == "settings" else hook.session_path(directory, "old")
    with sqlite3.connect(target) as db:
        db.execute("BEGIN IMMEDIATE")
        send("PreToolUse", tool_name="Read", tool_use_id="local", tool_input={})
    assert not read_page(send, "WebFetch", "b", good)


def test_zero_increment_or_missing_order_fails():
    report = runpy.run_path(str(Path(__file__).resolve().parents[1]/"scripts/measure_delegation_hook.py"))["report"]
    rows = []
    for i, kind in enumerate(["research"]*5 + ["localhost","single"]):
        run = dict(hints=0, completed=int(i<5), completed_after_hint=0, input_tokens=100,
                   cache_creation_input_tokens=0, cache_read_input_tokens=0, success=True, seconds=1)
        rows.append(dict(task=str(i), kind=kind, order=["AB","BA"][i%2], off=run.copy(), muted=run.copy(),
                         on=dict(run, hints=int(i<5), completed_after_hint=int(i<5), input_tokens=80)))
    data = dict(restored=True,pairs=rows)
    assert not report(data)[0]
    for row in rows[:5]:
        row["off"]["completed"] = row["muted"]["completed"] = 0
        row["on"]["completed_after_hint"] = 0
    assert not report(data)[0]
    rows[0]["on"]["completed_after_hint"] = 1
    assert report(data)[0]


def test_private_bounded_backups(service):
    path = service.settings_path()
    path.parent.mkdir()
    path.write_text('{"test-secret":"synthetic"}')
    for i in range(10):
        result = switches(service)[1](i % 2 == 0)
        assert result["ok"]
    backup = Path(result["backup"])
    assert backup.is_relative_to(service.config.data_dir / "hook-backups")
    assert 1 <= len(list(backup.parent.glob("*.bak"))) <= 5
    if os.name == "nt":
        acl = subprocess.check_output(["icacls", str(backup)]).decode(errors="replace")
        assert "(I)" not in acl and acl.count("(F)") == 1
    else:
        assert backup.stat().st_mode & 0o077 == 0



def test_unrecorded_exact_copy_stays_foreign(service):
    toggle = switches(service)[2]
    path = service.settings_path()
    path.parent.mkdir()
    entry = delegate_install.groups(service)["PreToolUse"][0]["hooks"][0]
    original = json.dumps({"hooks":{"PreToolUse":[{"hooks":[entry]}]}}).encode()
    path.write_bytes(original)
    assert toggle(False)["ok"]
    assert toggle(True)["error"] == "unowned_hook_conflict"
    assert path.read_bytes() == original


def test_recorded_mixed_groups_all_orders(service):
    import itertools

    toggles = switches(service)
    path = service.settings_path()
    path.parent.mkdir()
    groups = [scribe_hooks._entries(service.config)["SessionStart"][0],
              {"matcher":"startup|resume", "hooks":[service.hook_entry()]},
              delegate_install.groups(service)["PreToolUse"][0]]
    for steps in itertools.permutations(range(6)):
        if any(steps.index(i) > steps.index(i+3) for i in range(3)):
            continue
        path.write_bytes(ORIGINAL)
        inserted = []
        for step in steps:
            index, enabled = step % 3, step < 3
            assert toggles[index](enabled)["ok"]
            raw = path.read_bytes()
            if enabled:
                # Simulate a user's editor moving a recorded entry into their own group.
                group = groups[index]
                outer = b"," + json.dumps(group, ensure_ascii=False).encode()
                assert outer in raw
                raw = raw.replace(outer, b"", 1)
                event = b'"PreToolUse"' if index == 2 else b'"SessionStart"'
                start = raw.index(MINE.encode(), raw.index(event)) + len(MINE.encode())
                item = b"," + json.dumps(group["hooks"][0], ensure_ascii=False).encode()
                raw = raw[:start] + item + raw[start:]
                path.write_bytes(raw)
                inserted.append(item)
            for item in inserted:
                raw = raw.replace(item,b"")
            assert raw.count(GROUP.encode()) == 2, steps
        assert path.read_bytes() == ORIGINAL, steps


@pytest.mark.parametrize("owner", ["scribe", "takeover"])
def test_other_installers_also_fail_open(service, monkeypatch, owner):
    missing = service.home / "missing"
    if owner == "scribe":
        monkeypatch.setattr(scribe_hooks, "_python", lambda: missing)
        assert switches(service)[0](True)["ok"]
    else:
        service.python = str(missing)
        assert switches(service)[1](True)["ok"]
    entry = json.loads(service.settings_path().read_bytes())["hooks"]["SessionStart"][0]["hooks"][0]
    if "args" in entry:
        argv = [entry["command"], *entry["args"]]
    elif os.name == "nt":
        argv = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", entry["command"]]
    else:
        argv = ["/bin/sh", "-c", entry["command"]]
    result = subprocess.run(argv, input=b"{}", capture_output=True, timeout=15)
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")

def test_failed_launcher_event_discards_streak(service, monkeypatch):
    send = ready(service)
    good = {"code":200,"result":"page"}
    assert not read_page(send, "WebFetch", "a", good)
    monkeypatch.setattr(delegate_install, "_python", lambda: service.home / "missing-python")
    entry = delegate_install.groups(service)["PreToolUse"][0]["hooks"][0]
    payload = dict(hook_event_name="PreToolUse", session_id="old", tool_name="Read",
                   tool_use_id="interruption", tool_input={})
    result = subprocess.run([entry["command"], *entry["args"]], input=json.dumps(payload).encode(),
                            capture_output=True, env=dict(os.environ, CLAUDE_CODE_SESSION_ID="old"))
    assert (result.returncode, result.stdout, result.stderr) == (0,b"",b"")
    assert not read_page(send, "WebFetch", "b", good)
