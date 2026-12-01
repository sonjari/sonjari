import json
import subprocess
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_w3_hook_owners import service_at


@pytest.fixture
def host(tmp_path):
    from alture_jarvis import delegate_hook as hook

    service = service_at(tmp_path)
    assert service.set_delegation_hook("claude_code", True)["ok"]
    directory = service.config.data_dir
    hook.connection(directory, "session", True)
    def send(event, **fields):
        return hook.handle(directory, dict(session_id="session", hook_event_name=event, **fields))
    return send, directory


def prompt(send, words="자료를 조사하고 비교해 줘"):
    return send("UserPromptSubmit", prompt=words)


def call(send, ident, url, *, tool="WebFetch", result=None, pre=True):
    fields = dict(tool_name=tool, tool_input={"url": url}, tool_use_id=ident)
    if pre:
        assert not send("PreToolUse", **fields)
    return send("PostToolUse", **fields, tool_response={"code": 200, "result": "ok"} if result is None else result)


def test_success_only_context_and_no_sensitive_state(host):
    send, directory = host
    prompt(send)
    assert not call(send, "a", "https://alice:pw@example.org/private/one?secret=1")
    assert not call(send, "b", "https://example.org/two", result={"code": 403})
    assert not call(send, "c", "https://example.org/private/one#other")
    msg = call(send, "d", "https://example.org/two")
    assert set(msg) == {"hookSpecificOutput"}
    out = msg["hookSpecificOutput"]
    assert set(out) == {"hookEventName", "additionalContext"} and out["hookEventName"] == "PostToolUse"
    assert "sonjari_task" in out["additionalContext"] and len(out["additionalContext"].splitlines()) == 1
    for path in directory.glob("*.sqlite3*"):
        raw = path.read_bytes()
        assert not any(secret in raw for secret in (b"example.org", b"secret=1", b"/private/one", b"alice:pw"))


@pytest.mark.parametrize("tool,url", [("Read", ""), ("WebFetch", "http://LOCALHOST.:8"),
    ("WebFetch", "http://192.168.1.20/x"), ("WebFetch", "http://[::1]/"),
    ("WebFetch", "http://2130706433/x"), ("WebFetch", "http://dev.local/"), ("WebFetch", "file:///tmp/a")])
def test_non_external_resets_pending_and_successes(host, tool, url):
    send, _ = host
    prompt(send)
    assert not call(send, "a", "https://example.org/a")
    send("PreToolUse", tool_name="WebFetch", tool_input={"url": "https://example.org/b"}, tool_use_id="late")
    send("PreToolUse", tool_name=tool, tool_input={"url": url}, tool_use_id="reset")
    assert not call(send, "late", "https://example.org/b", pre=False)
    assert not call(send, "c", "https://example.org/c")


def test_one_per_turn_two_per_session_end_and_expiry(host):
    from alture_jarvis import delegate_hook as hook
    send, directory = host
    for expected in [True, True, False]:
        prompt(send)
        assert not call(send, "a", "https://example.org/a")
        assert bool(call(send, "b", "https://example.org/b")) == expected
        assert not call(send, "c", "https://example.org/c")
    send("SessionEnd")
    prompt(send)
    assert not call(send, "a", "https://example.org/a")
    assert not call(send, "b", "https://example.org/b")
    hook.connection(directory, "session", True)
    prompt(send)
    assert not call(send, "a", "https://example.org/a")
    assert call(send, "b", "https://example.org/b")


@pytest.mark.parametrize("words", ["문서 열어 줘", "직접 조사해 줘", "compare these yourself", "위임하지 말고 비교"])
def test_silent_prompt(host, words):
    send, _ = host
    prompt(send, words)
    assert not call(send, "a", "https://example.org/a")
    assert not call(send, "b", "https://example.org/b")


def test_duplicate_parallel_calls_search_and_handoff(host):
    send, _ = host
    prompt(send)
    assert not call(send, "one", "https://example.org/a?q=1")
    assert not call(send, "one", "https://example.org/b")
    assert not call(send, "two", "https://example.org/a?q=2")
    for i in range(3):
        assert not call(send, str(i), "", tool="WebSearch")
    with ThreadPoolExecutor(3) as workers:
        outs = list(workers.map(lambda i: call(send, "new"+i, "https://example.org/b"), "345"))
    assert sum(map(bool, outs)) == 1
    prompt(send)
    send("PreToolUse", tool_name="mcp__sonjari__sonjari_task", tool_input={}, tool_use_id="task")
    assert not call(send, "a", "https://example.org/a")
    assert not call(send, "b", "https://example.org/b")


def test_cli_malformed_and_broken_state_return_zero(tmp_path):
    from alture_jarvis import delegate_hook as hook
    for payload in [b"{", b"[]", b"{}", json.dumps(dict(session_id="s", hook_event_name="UserPromptSubmit", prompt="research")).encode()]:
        done = subprocess.run([sys.executable, hook.__file__, "--owner", "sonjari-delegate-v1",
                               "--data-dir", str(tmp_path)], input=payload, capture_output=True)
        assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")


def test_real_installed_command_observes_session_lease_model_and_failure(tmp_path, monkeypatch):
    import asyncio
    import httpx
    from alture_jarvis.mcp_server import JarvisMcpBridge

    service = service_at(tmp_path)
    directory = service.config.data_dir
    directory.mkdir()
    # This exercises the successful installed command, including on a busy test host.
    monkeypatch.setattr("alture_jarvis.delegate_install.HOOK_SECONDS", 60)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "profile"))
    assert service.set_delegation_hook("claude_code", True)["ok"]
    settings = json.loads(service.settings_path().read_bytes())
    entry = settings["hooks"]["PostToolUse"][0]["hooks"][0]
    health = {"ok": True, "build": "local", "ollama": {"ok": True, "place": "this_pc",
              "model_available": True, "model": "local-model:8b"}}
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=health)))
    bridge = JarvisMcpBridge(client=client)
    build = asyncio.run(bridge.current_build())
    bridge._listed_task = True
    bridge._allowed = set()
    bridge._delegation_session = "observed"
    monkeypatch.setenv("JARVIS_TOKEN_FILE", str(directory / "control.token"))
    bridge.refresh_delegation_connection(bool(build))
    watch_connected = bool(build)

    def send(event, **fields):
        # The live stdio bridge refreshes a healthy lease while tools are running.
        if watch_connected:
            bridge.refresh_delegation_connection(True)
        payload = dict(session_id="observed", hook_event_name=event, **fields)
        done = subprocess.run([entry["command"], *entry["args"]], input=json.dumps(payload).encode(), capture_output=True)
        assert done.returncode == 0 and not done.stderr
        return json.loads(done.stdout) if done.stdout else None
    prompt(send)
    navigate = "mcp__Claude_Browser__navigate"
    assert not call(send, "nav-a", "https://example.org/a", tool=navigate, result={"isError": False})
    assert not call(send, "nav-b", "https://example.org/b", tool=navigate, result={"isError": False})
    tool = "mcp__Claude_Browser__get_page_text"
    page = {"content": [{"type": "text", "text": "page body"}]}
    assert not call(send, "a", "https://example.org/a", tool=tool, result=page)
    assert not call(send, "fail", "https://example.org/b", tool=tool, result={"isError": True})
    failed = dict(tool_name=tool, tool_input={"url": "https://example.org/b"}, tool_use_id="failed")
    send("PreToolUse", **failed)
    send("PostToolUseFailure", **failed, error="cancelled")
    assert not send("PostToolUse", **failed, tool_response=page)
    msg = call(send, "b", "https://example.org/b", tool=tool, result=page)
    assert "local-model:8b" in msg["hookSpecificOutput"]["additionalContext"]
    watch_connected = False
    bridge.refresh_delegation_connection(False)
    prompt(send)
    assert not call(send, "a", "https://example.org/a")
    assert not call(send, "b", "https://example.org/b")
    with sqlite3.connect(directory / "hook-settings.sqlite3") as db:
        db.execute("BEGIN IMMEDIATE")
        assert not send("UserPromptSubmit", prompt="research")

    watch_connected = True
    bridge.refresh_delegation_connection(True)
    prompt(send)
    monkeypatch.setenv("SONJARI_DELEGATE_MUTE", "1")
    assert not call(send, "new-a", "https://example.org/a")
    assert not call(send, "new-b", "https://example.org/b")
    monkeypatch.delenv("SONJARI_DELEGATE_MUTE")
    assert not call(send, "new-c", "https://example.org/c")
    asyncio.run(client.aclose())


def test_prompt_ids_ignore_replayed_submit_and_late_tools(host):
    send, _ = host
    old = lambda event, **kw: send(event, prompt_id="first", **kw)
    new = lambda event, **kw: send(event, prompt_id="second", **kw)
    prompt(old)
    prompt(new)
    assert not call(old, "stale", "https://example.org/old")
    assert not call(new, "a", "https://example.org/a")
    assert call(new, "b", "https://example.org/b")
    prompt(new)
    assert not call(new, "c", "https://example.org/c")
    assert not call(new, "d", "https://example.org/d")





