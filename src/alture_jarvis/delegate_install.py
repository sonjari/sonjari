"""Opt-in connection settings. The hook itself has no dependency on the application."""

import json
import re
import time
import sqlite3
from pathlib import Path

from . import delegate_hook, hook_settings, msix
from .mcp_connect import _load_json, msix_alias_path
from .scribe_hooks import _python

NOTE = ("<!-- sonjari-delegate:start -->\n"
        "여러 외부 페이지를 읽어 비교·정리하는 과제에서는 연결된 sonjari_task에 조사 범위와 원하는 결과 형식을 "
        "한 번에 넘길 수 있다. localhost 확인과 문서 한 장 확인은 현재 도구로 진행한다.\n"
        "<!-- sonjari-delegate:end -->")
READ_MATCHER = "WebFetch|mcp__(Claude_Browser|claude-in-chrome)__(navigate|read_page|get_page_text)"
HOOK_SECONDS = 2
NOTE_PATTERN = re.compile(r"(?m)(?:^|(?<=\A\ufeff))" + r"\r?\n".join(
    re.escape(line) for line in NOTE.splitlines()) + r"(?=\r?$)")


def _legacy_entry(service):
    exe = str(_python())
    args = [str(Path(delegate_hook.__file__).resolve())]
    if msix.is_packaged():
        exe = str(msix_alias_path())
        args = ["-m", "alture_jarvis.delegate_hook"]
    args += ["--owner", delegate_hook.OWNER, "--data-dir", str(msix.external_path(Path(service.config.data_dir)))]
    return {"type": "command", "command": exe, "args": args, "timeout": 3}


def groups(service):
    old = _legacy_entry(service)
    args = old["args"] + ["--profile", delegate_hook.digest(str(service.settings_path().resolve()))]
    # The standalone script uses only the stdlib. The package alias needs site.
    if args[0] != "-m":
        args.insert(0, "-S")
    hook = hook_settings.safe_command(old["command"], args, HOOK_SECONDS,
                                      gap_dir=msix.external_path(Path(service.config.data_dir)) / "delegate-sessions")
    return {event: [{**({"matcher": matcher} if matcher else {}), "hooks": [hook]}]
            for event, matcher in [("UserPromptSubmit", ""), ("PreToolUse", ""), ("PostToolUse", READ_MATCHER),
                                   ("PostToolUseFailure", READ_MATCHER), ("SessionEnd", "")]}


def claude_status(service, project_dir=None):
    path = service.settings_path()
    answer = dict(enabled=False, installed=False, effective=None, project_allows_hooks=None, last_observed_at=None, reason="", profile=str(path.parent))
    try:
        data = _load_json(path)
        hooks = data.get("hooks", {}) if data is not None else None
        if not isinstance(hooks, dict):
            return {**answer, "reason": "config_not_json"}
        own = hook_settings.recorded(path, service.config.data_dir, "delegate")
        expected = groups(service)
        present = [any(isinstance(g, dict) and g.get("matcher") == wanted[0].get("matcher")
                       and any(h in own for h in g.get("hooks", [])) for g in hooks.get(event, []))
                   for event, wanted in expected.items()]
        answer.update(enabled=bool(own), installed=all(present))
        if not answer["enabled"] or not answer["installed"]:
            return {**answer, "effective": False, "reason": "partial_install" if own or any(present) else ""}
        if not project_dir:
            return {**answer, "reason": "project_unknown"}
        root = Path(project_dir)
        if not root.is_absolute() or root.anchor.startswith(("//", "\\\\")) or ".." in root.parts:
            return {**answer, "reason": "project_unknown"}
        disabled = data.get("disableAllHooks", False)
        from .human_turn_files import pinned

        try:
            with pinned(root / ".claude") as folder:
                for filename in ("settings.json", "settings.local.json"):
                    try:
                        with folder.reader(filename) as stream:
                            override = json.loads(stream.read().decode("utf-8-sig") or "{}")
                    except FileNotFoundError:
                        continue
                    except (UnicodeError, ValueError):
                        return {**answer, "reason": "project_config_not_json"}
                    if not isinstance(override, dict):
                        return {**answer, "reason": "project_config_not_json"}
                    disabled = override.get("disableAllHooks", disabled)
        except FileNotFoundError:
            pass  # A project can inherit the profile without any local settings.
        if not disabled:
            directory = service.config.data_dir
            generation = delegate_hook._generation(directory, delegate_hook.digest(str(path.resolve())))
            if generation:
                observed = delegate_hook._read(delegate_hook.observed_path(directory, generation, str(root)))
                if isinstance(observed, (float, int)) and 0 <= time.time() - observed < delegate_hook.LEASE:
                    answer["last_observed_at"] = observed
        confirmed = answer["last_observed_at"] is not None
        return {**answer, "effective": False if disabled else True if confirmed else None,
                "project_allows_hooks": not disabled,
                "reason": "disableAllHooks" if disabled else "" if confirmed else "awaiting_project_hook"}
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return {**answer, "reason": "config_unreadable"}


def codex_status(service):
    path = service.home / ".codex" / "AGENTS.md"
    try:
        present = NOTE_PATTERN.search(path.read_bytes().decode("utf-8-sig")) is not None
    except FileNotFoundError:
        present = False
    except (UnicodeError, OSError):
        return {"enabled": False, "installed": False, "reason": "note_unreadable"}
    return {"enabled": present, "installed": present, "reason": ""}


def set_enabled(service, client, enabled):
    if type(enabled) is not bool or client not in ("claude_code", "codex"):
        return {"ok": False, "error": "invalid_delegation_target"}
    if client == "codex":
        path = service.home / ".codex" / "AGENTS.md"
        def locate(raw):
            match = NOTE_PATTERN.search(raw)
            return match.span() if match else None
        result = hook_settings.edit_block(path, service.config.data_dir, "delegate", locate,
                                          NOTE if enabled else None, service.clock)
        return {**result, "delegation_hook": codex_status(service)}

    entries = groups(service)
    profile = str(service.settings_path().resolve())
    def configure(db):
        delegate_hook.configure(db, enabled, profile)
    result = hook_settings.install(service.settings_path(), service.config.data_dir, entries,
                                   lambda h: h == _legacy_entry(service), enabled, service.clock, configure,
                                   owner="delegate")
    return {**result, "delegation_hook": claude_status(service)}
