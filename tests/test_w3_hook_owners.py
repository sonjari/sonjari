import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from alture_jarvis import scribe_hooks
from alture_jarvis.mcp_connect import ConnectService


def service_at(root):
    config = SimpleNamespace(data_dir=root / "data", runtime_root=root, port=8091)
    return ConnectService(config, home=root, which=lambda _: None, processes=lambda: [])


def switches(service):
    return [
        lambda on: scribe_hooks.apply(service.config, on, home=service.home),
        service.set_hook,
        lambda on: service.set_delegation_hook("claude_code", on),
    ]


# Keep the unusual spacing and Unicode escape visible through *every* write.
MINE = r'{"type":"command",  "command":"echo claude_hooks.py", "args":["takeover_hook.py","delegate_hook.py","\u0061"]}'
GROUP = '{"matcher":"mine", "hooks":[' + MINE + ']}'
ORIGINAL = ('{\r\n "hooks" : {"SessionStart" : [' + GROUP + '], "PreToolUse":[' + GROUP +
            '], "Stop":[]},\r\n "x":1\r\n}').encode()


@pytest.mark.parametrize("index", range(3))
def test_foreign_hook_bytes_survive_even_while_enabled(tmp_path, index):
    service = service_at(tmp_path)
    path = service.settings_path()
    path.parent.mkdir()
    path.write_bytes(ORIGINAL)
    toggle = switches(service)[index]
    assert toggle(True)["ok"]
    assert path.read_bytes().count(GROUP.encode()) == 2
    assert toggle(False)["ok"]
    assert path.read_bytes() == ORIGINAL


def test_three_hook_owners_round_trip(tmp_path, monkeypatch):
    service = service_at(tmp_path)
    toggles = switches(service)
    owned = tmp_path / "installed" / "settings.json"
    copied = tmp_path / "copied" / "settings.json"
    original = b"\xef\xbb\xbf" + ORIGINAL
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(owned.parent))
    owned.parent.mkdir()
    owned.write_bytes(original)
    for toggle in toggles:
        assert toggle(True)["ok"]
    installed = owned.read_bytes()
    assert installed != original

    # Same commands and same receipt DB, but nobody installed them in the second profile.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(copied.parent))
    copied.parent.mkdir()
    copied.write_bytes(installed)
    for toggle in toggles:
        assert toggle(False)["ok"]
        assert copied.read_bytes() == installed

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(owned.parent))
    for toggle in reversed(toggles):
        assert toggle(False)["ok"]
    assert owned.read_bytes() == original
    assert copied.read_bytes() == installed

    # The user can copy those exact commands back after their receipts were cleared.
    owned.write_bytes(installed)
    for toggle in toggles:
        assert toggle(False)["ok"]
        assert owned.read_bytes() == installed


def test_mixed_legacy_groups_remove_only_exact_owned_entries(tmp_path):
    service = service_at(tmp_path)
    path = service.settings_path()
    path.parent.mkdir()
    # Frozen pre-W3 output, including a port that has since changed.
    script = Path(scribe_hooks.__file__).with_name("claude_hooks.py")
    token = service.config.data_dir / "control.token"
    after = (f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}" after-compact '
             f'--base-url http://127.0.0.1:8111 --token-file "{token.as_posix()}"')
    scribe = {"type": "command", "command": after, "timeout": 15}
    takeover = {"type": "command", "command": service.python, "timeout": 10,
                "args": [str(tmp_path / "scripts" / "takeover_hook.py"), "session-start", "--base-url",
                         "http://127.0.0.1:8111", "--token-file", str(token)]}
    assert switches(service)[2](True)["ok"]
    data = json.loads(path.read_bytes())
    delegate = data["hooks"]["PreToolUse"][0]["hooks"][0]
    for event, hook in [("SessionStart", scribe), ("SessionStart", takeover), ("PreToolUse", delegate)]:
        extra = dict(hook, args=[*hook.get("args", []), "my-option"])
        group = {"matcher": "user", "hooks": [extra, hook, json.loads(MINE)]}
        data["hooks"].setdefault(event, []).append(group)
    path.write_text(json.dumps(data), encoding="utf-8")
    for toggle in switches(service):
        assert toggle(False)["ok"]
    remaining = json.loads(path.read_bytes())["hooks"]
    assert [len(g["hooks"]) for g in remaining["SessionStart"]] == [2, 2]
    assert len(remaining["PreToolUse"][0]["hooks"]) == 2
    assert all(g["hooks"][-1] == json.loads(MINE) for groups in remaining.values() for g in groups)


def test_simultaneous_install_then_off_restores_missing_file(tmp_path):
    service = service_at(tmp_path)
    toggles = switches(service)
    with ThreadPoolExecutor(3) as workers:
        assert all(r["ok"] for r in workers.map(lambda toggle: toggle(True), toggles))
    data = json.loads(service.settings_path().read_bytes())
    assert len(data["hooks"]["SessionStart"]) == 3 and "PreToolUse" in data["hooks"]
    for toggle in toggles:
        assert toggle(False)["ok"]
    assert not service.settings_path().exists()


def test_foreign_save_and_repeated_off(tmp_path):
    service = service_at(tmp_path)
    path = service.settings_path()
    path.parent.mkdir()
    path.write_bytes(ORIGINAL)
    toggle = switches(service)[2]
    assert toggle(True)["ok"]
    path.write_bytes(path.read_bytes().replace(b'"x":1', b'"x":  42'))
    assert toggle(False)["ok"]
    assert path.read_bytes() == ORIGINAL.replace(b'"x":1', b'"x":  42')
    assert not toggle(False)["changed"]

