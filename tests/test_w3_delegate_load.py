import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from alture_jarvis import delegate_hook as hook, delegate_install
from test_w3_hook_owners import service_at
from test_w3_delegate import call, prompt


@pytest.mark.parametrize("seconds, waits", [(30, False), (1, True)])
def test_injected_launcher_budget_records_only_skips(tmp_path, monkeypatch, seconds, waits):
    service = service_at(tmp_path)
    script = tmp_path / "controlled.py"
    # A blocked child cannot win a scheduling race against the timeout.
    script.write_text("import threading\nthreading.Event().wait()\n" if waits else "print('ready')\n")
    monkeypatch.setattr(hook, "__file__", str(script))
    monkeypatch.setattr(delegate_install, "HOOK_SECONDS", seconds, raising=False)
    entry = delegate_install.groups(service)["PreToolUse"][0]["hooks"][0]
    assert entry["timeout"] == seconds + 5
    result = subprocess.run([entry["command"], *entry["args"]], input=b"{}", capture_output=True,
                            check=True, timeout=seconds+15)
    assert not result.stderr
    logs = list((service.config.data_dir / "delegate-sessions" / "skips").glob("*.json"))
    if waits:
        assert not result.stdout and len(logs) == 1
        record = json.loads(logs[0].read_bytes())
        assert set(record) == {"status", "reason", "elapsed_ms"}
        assert (record["status"], record["reason"]) == ("skipped", "timeout")
        assert record["elapsed_ms"] >= seconds * 1000
    else:
        assert result.stdout.strip() == b"ready" and not logs


def test_skip_measurement_counts_all_timeout_events(tmp_path):
    import runpy
    measure = Path(__file__).resolve().parents[1] / "scripts/measure_delegation_hook.py"
    for index, reason in enumerate(["timeout", "child_exit", "timeout"]):
        record = dict(status="skipped", reason=reason, elapsed_ms=1000)
        (tmp_path / f"{index}.json").write_text(json.dumps(record))
    assert runpy.run_path(str(measure))["count_skips"](tmp_path) == {"timeout": 2, "child_exit": 1}


@pytest.mark.parametrize("lost", ["new-a", "new-b"])
def test_late_hook_start_does_not_carry_a_muted_read_into_new_c(tmp_path, monkeypatch, lost):
    service = service_at(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "profile"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "launcher-session")
    assert service.set_delegation_hook("claude_code", True)["ok"]
    directory = service.config.data_dir
    args = [hook.__file__, "--owner", hook.OWNER, "--data-dir", str(directory),
            "--profile", hook.digest(str(service.settings_path().resolve()))]
    sleeper = tmp_path / "slow_start.py"
    sleeper.write_text("import time\ntime.sleep(8)\n")
    with monkeypatch.context() as patch:
        patch.setattr(hook, "__file__", str(sleeper))
        slow = delegate_install.groups(service)["PreToolUse"][0]["hooks"][0]
    hook.connection(directory, "observed", True)

    def send(event, **fields):
        data = json.dumps(dict(session_id="observed", hook_event_name=event, **fields)).encode()
        if event == "PreToolUse" and fields.get("tool_use_id") == lost:
            result = subprocess.run([slow["command"], *slow["args"]], input=data,
                                    capture_output=True, check=True, timeout=30)
            assert not result.stderr and not result.stdout
            return None
        # Deliver the other events to the real CLI without further startup deadlines.
        output = io.StringIO()
        with monkeypatch.context() as patch:
            patch.setattr(sys, "argv", args)
            patch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
            patch.setattr(sys, "stdout", output)
            hook.main()
        return json.loads(output.getvalue()) if output.getvalue() else None

    prompt(send)
    monkeypatch.setenv("SONJARI_DELEGATE_MUTE", "1")
    assert not call(send, "new-a", "https://example.org/a")
    assert not call(send, "new-b", "https://example.org/b")
    monkeypatch.delenv("SONJARI_DELEGATE_MUTE")
    assert not call(send, "new-c", "https://example.org/c")
    prompt(send)
    assert not call(send, "next-a", "https://example.org/a")
    assert call(send, "next-b", "https://example.org/b")


@pytest.mark.parametrize(("delay", "expected"), [(hook.LEASE - 1, True), (hook.LEASE, False)])
def test_lease_expiry_at_second_read(tmp_path, monkeypatch, delay, expected):
    service = service_at(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "profile"))
    assert service.set_delegation_hook("claude_code", True)["ok"]
    directory = service.config.data_dir
    now = 1000

    def send(event, **fields):
        payload = dict(session_id="observed", hook_event_name=event, **fields)
        return hook.handle(directory, payload, clock=lambda: now)

    hook.connection(directory, "observed", True, clock=lambda: now)
    prompt(send)
    assert not call(send, "a", "https://example.org/a")
    now += delay
    assert bool(call(send, "b", "https://example.org/b")) is expected
