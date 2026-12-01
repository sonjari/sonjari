"""서기를 켜면 클로드 코드 설정(`~/.claude/settings.json`)에 훅 셋을 넣고, 끄면 우리 것만 뺀다 (2026-10-22 · 간판 3번).

넣는 훅(`claude_hooks.py`):
    SessionStart · compact   압축 직후 — 주제 색인 · 서기 카드(· 고른 작업방식 파일)를 다시 넣는다
    SessionStart · startup   새 세션 — 바로 앞 대화의 주제 색인을 펼쳐 준다
    PostCompact              압축 요약과 그 순간의 카드를 손자리 데이터 폴더에 남긴다(효과를 셀 재료)

지키는 것:
- **바뀐 게 있을 때만 쓴다**(앱을 켤 때마다 맞춰 보는데, 같으면 손대지 않아 백업이 쌓이지 않는다). 쓸 때는 먼저 백업한다.
- 실제 설치 경로와 전체 인자 형식이 맞는 훅만 뺀다.
- 스토어 판은 업데이트마다 설치 경로가 바뀐다 — 앱을 켤 때 맞춰 두지 않으면 훅이 옛 경로를 가리킨다.
- 스토어 판은 앱 안 파이썬을 밖에서 못 띄운다 → 실행 별칭 `-m alture_jarvis.claude_hooks`(`mcp_connect.server_entry` 와 같은 길).
  개발 판은 이 폴더의 파일을 직접. `pythonw.exe` 는 출력이 없어 훅이 아무것도 못 넣는다 → 옆의 `python.exe`.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import hook_settings, msix
from .mcp_connect import _load_json, msix_alias_path, server_entry

def _python() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        return exe.with_name("python.exe")
    return exe


def _q(path: Any) -> str:
    return '"' + Path(str(path)).as_posix() + '"'


def hook_commands(config: Any) -> list[tuple[str, str | None, str]]:
    """(이벤트, matcher, 명령) 셋. 명령은 클로드 코드가 셸로 돌리는 한 줄."""
    env = server_entry(config)["env"]
    packaged = msix.is_packaged()
    prefix = (f"{_q(msix_alias_path())} -m alture_jarvis.claude_hooks" if packaged
              else f"{_q(_python())} {_q(Path(__file__).with_name('claude_hooks.py'))}")
    common = f"--base-url {env['JARVIS_BASE_URL']} --token-file {_q(env['JARVIS_TOKEN_FILE'])}"
    if packaged:
        common += f" --alias {_q(msix_alias_path())}"
    style = str(getattr(config, "scribe_style_file", "") or "").strip()
    after = f"{prefix} after-compact {common}" + (f" --style-file {_q(style)}" if style else "")
    log_dir = msix.external_path(Path(config.data_dir) / "scribe" / "compact_log")
    save = f"{prefix} save-compact {common} --log-dir {_q(log_dir)}"
    return [("SessionStart", "compact", after), ("SessionStart", "startup", after), ("PostCompact", None, save)]


def _legacy(config, hook):
    if not isinstance(hook, dict) or set(hook) != {"type", "command", "timeout"}:
        return False
    if hook["type"] != "command" or hook["timeout"] != 15 or not isinstance(hook["command"], str):
        return False
    # Pre-receipt commands must match our interpreter, script, host, token, log and style.
    # A previous port on the same configured host is the only variable legacy field.
    for _, _, command in hook_commands(config):
        url = server_entry(config)["env"]["JARVIS_BASE_URL"]
        host, _, port = url.rpartition(":")
        pattern = re.escape(command).replace(re.escape(url) + r"\ ", re.escape(host) + r":[0-9]+\ ", 1)
        if re.fullmatch(pattern, hook["command"]):
            return True
    return False


def _entries(config):
    entries = {}
    for event, matcher, command in hook_commands(config):
        argv = shlex.split(command)
        group = {"hooks": [hook_settings.safe_command(argv[0], argv[1:], 10, shell_form=True)]}
        if matcher:
            group["matcher"] = matcher
        entries.setdefault(event, []).append(group)
    return entries


def desired(data: dict[str, Any], config: Any, enabled: bool) -> dict[str, Any]:
    raw = json.dumps(data)
    return json.loads(hook_settings.hook_text(raw, raw, _entries(config), lambda h: _legacy(config, h), enabled))


def settings_path(home: Path | None = None) -> Path:
    return hook_settings.profile_path(home or Path.home())


def apply(config: Any, enabled: bool, *, home: Path | None = None,
          clock: Callable[[], float] = time.time) -> dict[str, Any]:
    """클로드 코드 설정을 맞춘다. 바뀐 게 없으면 쓰지 않는다. 설정 파일이 JSON 이 아니면 손대지 않는다."""
    path = settings_path(home)
    result = hook_settings.install(path, config.data_dir, _entries(config), lambda h: _legacy(config, h), enabled, clock, owner="scribe")
    if result["changed"]:
        result["installed"] = enabled
    return result


def status(home: Path | None = None, config=None) -> dict[str, Any]:
    data = _load_json(settings_path(home)) or {}
    owned = hook_settings.recorded(settings_path(home), config.data_dir, "scribe") if config else []
    found = sorted({event for event, groups in (data.get("hooks") or {}).items() if isinstance(groups, list)
                    for group in groups if isinstance(group, dict) for hook in (group.get("hooks") or []) if config and (hook in owned or _legacy(config, hook))})
    return {"installed": bool(found), "events": found}


__all__ = ["apply", "desired", "hook_commands", "settings_path", "status"]
