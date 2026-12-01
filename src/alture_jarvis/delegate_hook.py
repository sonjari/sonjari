"""Claude Code command hook. No network, transcript reads, model calls or third-party imports."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import closing, suppress
from pathlib import Path
from urllib.parse import urlsplit

OWNER = "sonjari-delegate-v1"
BROWSER = re.compile(r"mcp__(?:Claude_Browser|claude-in-chrome)__(?:navigate|read_page|get_page_text)\Z")
RESEARCH = re.compile(r"조사|비교|정리|리서치|찾아|검색|요약|\b(research|compare|summari[sz]e|investigate|look up)\b", re.I)
DIRECT = re.compile(r"직접|위임\s*(?:하지\s*마|하지\s*말|없이|금지)|맡기지|넘기지|손자리\s*없이|yourself|"
                    r"without (?:delegat\w*|sonjari)|(?:don.t|do not|never) (?:delegate|use sonjari)", re.I)
TTL = 24 * 3600
LEASE = 120
HINT = "남은 조사 범위와 원하는 결과 형식을 sonjari_task에 한 번에 넘길 수 있습니다."


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def page_hash(url):
    """Canonical public HTTP(S) origin + path. Never resolve a name or retain the URL."""
    try:
        if not isinstance(url, str) or "\\" in url or re.search(r"[\x00-\x20\x7f]", url):
            return None
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").encode("idna").decode().lower()
        if parts.scheme not in ("http", "https"):
            return None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            labels = host.split(".")
            if (len(labels) < 2 or not re.fullmatch(r"[a-z][a-z0-9-]*", labels[-1])
                    or host.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".home.arpa",
                                      ".localdomain", ".test", ".invalid"))
                    or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in labels)):
                return None
        else:
            if not address.is_global or address.is_multicast or "%" in host:
                return None
            host = address.compressed
        port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
        return digest(json.dumps([parts.scheme, host, port, parts.path or "/"]))
    except (UnicodeError, ValueError):
        return None


def configure(db, enabled, profile):
    db.execute("CREATE TABLE IF NOT EXISTS delegate_profiles(profile TEXT PRIMARY KEY, generation TEXT)")
    if enabled:
        db.execute("INSERT OR IGNORE INTO delegate_profiles VALUES (?,?)", (digest(profile), os.urandom(16).hex()))
    else:
        db.execute("DELETE FROM delegate_profiles WHERE profile=?", (digest(profile),))


def _generation(directory, profile=None):
    uri = (Path(directory) / "hook-settings.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.03)) as db:
        if profile:
            row = db.execute("SELECT generation FROM delegate_profiles WHERE profile=?", (profile,)).fetchone()
            return row[0] if row else None
        rows = db.execute("SELECT generation FROM delegate_profiles LIMIT 2").fetchall()
        return rows[0][0] if len(rows) == 1 else None


def session_path(directory, sid):
    return Path(directory) / "delegate-sessions" / (digest(sid) + ".sqlite3")


def _write(path, value):
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _read(path, default=None):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def _gap(directory, sid):
    if isinstance(sid, str) and sid:
        with suppress(OSError):
            _write(session_path(directory, sid).with_suffix(".gap"), os.urandom(16).hex())


def _event_gaps(path, sid):
    gaps = [_read(path.with_suffix(".gap")), _read(path.parent / "all.gap")]
    # If the interpreter never starts, the installed launcher can mark only
    # its inherited session ID. After /clear the event may carry a newer ID.
    launcher_sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if launcher_sid and launcher_sid != sid:
        marker = _read(path.with_name(digest(launcher_sid) + ".gap"))
        if marker is not None:
            gaps.append(marker)
    return gaps


def connection(directory, session_id, available, model="", profile=None, *, clock=time.time):
    """Only the bridge refreshes its original session lease, even following /clear."""
    if not session_id:
        return
    try:
        generation = _generation(directory, profile)
        if not generation:
            return
        path = session_path(directory, session_id).with_suffix(".lease")
        if available:
            name = model if isinstance(model, str) and re.fullmatch(r"[\w./:-]{1,128}", model) else ""
            _write(path, dict(expires=clock()+LEASE, model=name, generation=generation))
        else:
            path.unlink(missing_ok=True)
    except (ValueError, OSError, sqlite3.Error):
        pass


def _success(tool, result):
    if not isinstance(result, dict) or any(result.get(k) for k in ("error", "isError", "is_error")):
        return False
    if tool == "WebFetch":
        status = result.get("code", result.get("status"))
        return (type(status) is int and 200 <= status < 300
                and isinstance(result.get("result"), str) and bool(result["result"].strip()))
    if not BROWSER.fullmatch(tool) or tool.endswith("__navigate"):
        return False
    content = result.get("content")
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
        and b["text"].strip() for b in content)


def on_prompt(words, turn_key, previous, ready):
    intent = isinstance(words, str) and ready and RESEARCH.search(words) and not DIRECT.search(words)
    return dict(turn_key=turn_key, intent=bool(intent), count=previous.get("count", 0),
                shown=False, seen=[], pending={}, pages=[])


def on_tool(event, payload, state):
    name, ident = payload.get("tool_name"), payload.get("tool_use_id")
    if not isinstance(name, str):
        state["intent"] = False
        return False
    args = payload.get("tool_input")
    if event == "PreToolUse" and (name == "sonjari_task" or
            re.fullmatch(r"mcp__.+__sonjari_task", name)):
        state["intent"] = False
    if not state["intent"] or state["shown"] or state["count"] >= 2:
        return False
    if not isinstance(ident, str) or not ident or not isinstance(args, dict):
        state["pending"].clear()
        state["pages"].clear()
        return False
    ident = digest(ident)
    if event == "PreToolUse":
        if ident in state["seen"]:
            return False
        if len(state["seen"]) >= 1024:
            state["intent"] = False
            return False
        state["seen"].append(ident)
        if name.endswith("__navigate") and BROWSER.fullmatch(name):
            if not page_hash(args.get("url")):
                state["pending"].clear()
                state["pages"].clear()
            return False
        if name == "WebSearch" or (BROWSER.fullmatch(name) and not args.get("url") and not name.endswith("__navigate")):
            return False
        page = page_hash(args.get("url")) if name == "WebFetch" or BROWSER.fullmatch(name) else None
        if page:
            state["pending"][ident] = [name, page]
        else:
            state["pending"].clear()
            state["pages"].clear()
        return False
    attempt = state["pending"].pop(ident, None)
    page = page_hash(args.get("url"))
    if not page or event != "PostToolUse" or attempt != [name, page]:
        return False
    result = payload.get("tool_response")
    if not _success(name, result):
        return False
    if result.get("url"):
        page = page_hash(result["url"])
        if not page:
            state["pending"].clear()
            state["pages"].clear()
            return False
    if page not in state["pages"]:
        state["pages"].append(page)
    return len(state["pages"]) >= 2


def _host_instance():
    """Identity of the process that launched the fixed OS hook wrapper."""
    if os.name != "nt":
        pid = os.environ.get("SONJARI_HOOK_HOST_PID", "")
        if not pid.isdecimal():
            return ""
        # Bind a clear hand-off to a process lifetime, including on macOS.
        import subprocess
        try:
            stamp = subprocess.check_output(["/bin/ps", "-p", pid, "-o", "lstart="],
                                            stderr=subprocess.DEVNULL, timeout=0.3,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).decode().strip()
        except (OSError, UnicodeError, subprocess.SubprocessError):
            return ""
        return pid + "-" + stamp if stamp else ""
    import ctypes as c
    from ctypes import wintypes as w
    if __package__:
        from . import winapi
    else:
        # The installed hook also runs by filename, outside the application package.
        from importlib.util import module_from_spec, spec_from_file_location
        spec = spec_from_file_location("winapi", Path(__file__).with_name("winapi.py"))
        winapi = module_from_spec(spec)
        spec.loader.exec_module(winapi)
    # The installed PowerShell wrapper starts either Python directly or a venv
    # redirector that launches the base interpreter. Only the wrapper's parent
    # lives across both the SessionEnd and UserPromptSubmit invocations.
    pid = os.getppid()
    for _ in range(2):
        parent = winapi.kernel32.OpenProcess(0x0400, False, pid)
        if not parent:
            return ""
        try:
            image = c.create_unicode_buffer(32768)
            size = w.DWORD(len(image))
            info = (c.c_void_p * 6)()
            if not winapi.kernel32.QueryFullProcessImageNameW(parent, 0, image, c.byref(size)):
                return ""
            if winapi.ntdll.NtQueryInformationProcess(parent, 0, info, c.sizeof(info), None):
                return ""
            pid = info[5]
        finally:
            winapi.kernel32.CloseHandle(parent)
        if Path(image.value).name.lower() == "powershell.exe":
            break
        if os.path.normcase(image.value) != os.path.normcase(sys.executable):
            return ""
    else:
        return ""
    host = winapi.kernel32.OpenProcess(0x1000, False, pid)
    if not host:
        return ""
    try:
        times = [w.FILETIME() for _ in range(4)]
        if winapi.kernel32.GetProcessTimes(host, *[c.byref(t) for t in times]):
            return f"{pid}-{times[0].dwHighDateTime}-{times[0].dwLowDateTime}"
    finally:
        winapi.kernel32.CloseHandle(host)
    return ""


def _clear_ticket(path, host, generation, now, previous=None):
    if not host:
        return None
    ticket = path.parent / (digest(host + generation) + ".clear")
    if previous:
        _write(ticket, {"origin":previous, "until":now+TTL})
        return None
    claimed = ticket.with_name(os.urandom(16).hex() + ".claim")
    try:
        ticket.rename(claimed)
    except FileNotFoundError:
        return None
    try:
        data = _read(claimed)
        return data["origin"] if data["until"] >= now else None
    finally:
        claimed.unlink(missing_ok=True)


def observed_path(directory, generation, cwd):
    root = os.path.normcase(os.path.abspath(cwd))
    return Path(directory) / "delegate-sessions" / (digest(generation + root) + ".observed")


def handle(directory, payload, *, profile=None, host=None, clock=time.time):
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return None
    event, sid = payload.get("hook_event_name"), payload.get("session_id")
    if not isinstance(sid, str) or not sid or event not in (
            "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "SessionEnd"):
        return None
    path = session_path(directory, sid)
    try:
        generation = _generation(directory, profile)
        if not generation:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.04)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS session(id INTEGER PRIMARY KEY, expires REAL, state TEXT)")
            now = clock()
            row = db.execute("SELECT state FROM session WHERE id=1 AND expires>?", (now,)).fetchone()
            state = json.loads(row[0]) if row else {}
            if state.get("generation") != generation:
                state = {}
            origin = state.get("origin", path.stem)
            if event == "SessionEnd":
                if payload.get("reason") == "clear":
                    _clear_ticket(path, host, generation, now, origin)
                else:
                    path.with_name(origin + ".lease").unlink(missing_ok=True)
                db.execute("DELETE FROM session")
                path.with_suffix(".gap").unlink(missing_ok=True)
                return None
            gap = _event_gaps(path, sid)
            if gap != state.get("gap", [None, None]):
                state = {"count":state.get("count", 0), "intent":False}
            turn = payload.get("prompt_id")
            turn_key = digest(turn) if isinstance(turn, str) and turn else None
            if event == "UserPromptSubmit":
                if turn_key and turn_key == state.get("turn_key"):
                    return None
                origin = _clear_ticket(path, host, generation, now) or origin
            elif not state or state.get("turn_key") != turn_key:
                return None
            candidate = event != "UserPromptSubmit" and on_tool(event, payload, state)
            if event == "UserPromptSubmit" or candidate:
                lease = _read(path.with_name(origin + ".lease"), {})
                ready = lease.get("generation") == generation and lease.get("expires", 0) > now
            output = None
            if event == "UserPromptSubmit":
                state = on_prompt(payload.get("prompt"), turn_key, state, ready)
                cwd = payload.get("cwd")
                if isinstance(cwd, str) and os.path.isabs(cwd):
                    _write(observed_path(directory, generation, cwd), now)
            elif candidate and ready:
                state["shown"] = True
                state["count"] += 1
                name = lease.get("model")
                hint = HINT + (" 이 PC 모델: " + name if name else "")
                output = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": hint}}
            state.update(origin=origin, generation=generation, gap=gap)
            db.execute("INSERT OR REPLACE INTO session VALUES (1,?,?)", (now+TTL, json.dumps(state)))
            return output
    except (ValueError, TypeError, KeyError, AttributeError, OSError, sqlite3.Error):
        _gap(directory, sid)
        return None


def main():
    if len(sys.argv) not in (5, 7) or sys.argv[1:4] != ["--owner", OWNER, "--data-dir"]:
        return
    directory = sys.argv[4]
    try:
        data = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError("oversize event")
        event = json.loads(data)
        lifecycle = isinstance(event, dict) and event.get("hook_event_name") in ("UserPromptSubmit", "SessionEnd")
        output = handle(directory, event, profile=sys.argv[6] if len(sys.argv) == 7 else None,
                        host=_host_instance() if lifecycle else None)
        if output and os.environ.get("SONJARI_DELEGATE_MUTE") != "1":
            print(json.dumps(output))
    except (ValueError, TypeError, AttributeError, KeyError, OSError, RecursionError, sqlite3.Error):
        _gap(directory, os.environ.get("CLAUDE_CODE_SESSION_ID"))


if __name__ == "__main__":
    main()

