"""Hook settings and notes. Each target has at most five user-only backups under
data_dir/hook-backups/<SHA-256 of target path>/. The active baseline counts toward
the five. Backups contain original settings, potentially including host credentials.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import uuid
import shlex
import subprocess
from functools import lru_cache
import re
import sqlite3
import time
from contextlib import closing, ExitStack
from pathlib import Path

from .mcp_connect import _copy_config_mode, _read_config_version


def safe_command(executable, args, seconds, *, shell_form=False, gap_dir=None):
    """An OS shell owns the exit status even if the interpreter itself disappears."""
    if os.name == "nt":
        def literal(value):
            if any(ch in str(value) for ch in "\u2018\u2019\u201a\u201b\r\n"):
                data = base64.b64encode(str(value).encode("utf-8")).decode("ascii")
                return f"[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{data}'))"
            return "'" + str(value).replace("'", "''") + "'"
        arguments = subprocess.list2cmdline(list(map(str, args)))
        lost = ""
        timer = ""
        wait = str(seconds * 1000)
        kill = "$p.Kill()"
        failure = ""
        before_output = ""
        drain = "500"
        if gap_dir is not None:
            timer = "$watch=[Diagnostics.Stopwatch]::StartNew();$reason='launch_error';"
            wait = f"[int][Math]::Max(0L,{seconds * 1000}L-$watch.ElapsedMilliseconds)"
            drain = f"[int][Math]::Min(500L,({wait}))"
            kill = "$reason='timeout';$p.Kill()"
            before_output = f"elseif($watch.ElapsedMilliseconds -gt {seconds * 1000}){{$reason='timeout'}}"
            failure = "elseif($p.ExitCode -ne 0){$reason='child_exit'}else{$reason='output_timeout'}"
            lost = (
                "if(!$ok){try{$sid=$env:CLAUDE_CODE_SESSION_ID;$key='all';if($sid){"
                "$sha=[Security.Cryptography.SHA256]::Create();"
                "$key=[BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($sid))).Replace('-','').ToLowerInvariant()};"
                f"$dir={literal(gap_dir)};[void][IO.Directory]::CreateDirectory($dir);"
                "$file=[IO.Path]::Combine($dir,$key+'.gap');"
                "[IO.File]::WriteAllText($file,(''+[char]34+[guid]::NewGuid().ToString()+[char]34))}catch{};"
                "try{$logs=[IO.Path]::Combine($dir,'skips');[void][IO.Directory]::CreateDirectory($logs);"
                "$name=[IO.Path]::Combine($logs,[guid]::NewGuid().ToString('N'));"
                "$record=@{status='skipped';reason=$reason;elapsed_ms=$elapsed}|ConvertTo-Json -Compress;"
                "[IO.File]::WriteAllText($name+'.tmp',$record);[IO.File]::Move($name+'.tmp',$name+'.json')}catch{}}"
            )
        code = (
            "$ErrorActionPreference='Stop';$ok=$false;" + timer + "try {"
            "$p=New-Object Diagnostics.Process;$i=$p.StartInfo;"
            f"$i.FileName={literal(executable)};$i.Arguments={literal(arguments)};"
            "$i.UseShellExecute=$false;$i.CreateNoWindow=$true;"
            "$i.RedirectStandardOutput=$true;$i.RedirectStandardError=$true;"
            "[void]$p.Start();$m=New-Object IO.MemoryStream;"
            "$out=$p.StandardOutput.BaseStream.CopyToAsync($m);$err=$p.StandardError.BaseStream.CopyToAsync([IO.Stream]::Null);"
            f"if(!$p.WaitForExit({wait})){{{kill}}}"
            f"{before_output}elseif($p.ExitCode -eq 0 -and $out.Wait({drain}))"
            "{$m.Position=0;$m.CopyTo([Console]::OpenStandardOutput());$ok=$true}"
            + failure + "} catch {} ;" + ("$elapsed=$watch.ElapsedMilliseconds;" if gap_dir is not None else "") + lost + ";exit 0"
        )
        shell = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        entry = {"shell": "powershell", "command": code} if shell_form else {
            "command": str(shell), "args": ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", code]}
    else:
        supervisor = ("import subprocess,sys\ntry:\n"
                      f" r=subprocess.run(sys.argv[1:],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout={seconds})\n"
                      " if r.returncode: raise RuntimeError()\n sys.stdout.buffer.write(r.stdout)\nexcept BaseException: sys.exit(1)")
        # The supervisor's failure (including a missing interpreter) is consumed by sh.
        lost = ":"
        supervisor_args = [str(executable), "-c", supervisor]
        if gap_dir is not None:
            # The outer shell still marks a gap if Python itself is unavailable.
            supervisor = (
                "import os,subprocess,sys,time\nstart=time.monotonic()\ntry:\n"
                f" r=subprocess.run(sys.argv[2:],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout={seconds})\n"
                f" if time.monotonic()-start>{seconds}: raise subprocess.TimeoutExpired(sys.argv[2:],{seconds})\n"
                " r.check_returncode()\n sys.stdout.buffer.write(r.stdout)\n"
                "except (OSError,subprocess.SubprocessError) as exc:\n"
                " elapsed=round((time.monotonic()-start)*1000)\n"
                " reason=('timeout' if isinstance(exc,subprocess.TimeoutExpired) else "
                "'child_exit' if isinstance(exc,subprocess.CalledProcessError) else 'launch_error')\n"
                " import json\n"
                " logs=os.path.join(sys.argv[1],'skips')\n os.makedirs(logs,exist_ok=True)\n"
                " name=os.path.join(logs,os.urandom(16).hex())\n"
                " with open(name+'.tmp','x') as f: json.dump(dict(status='skipped',reason=reason,elapsed_ms=elapsed),f)\n"
                " os.replace(name+'.tmp',name+'.json')\n sys.exit(1)"
            )
            supervisor_args = [str(executable), "-S", "-c", supervisor, str(gap_dir)]
            lost = (f"d={shlex.quote(str(gap_dir))}; mkdir -p \"$d\" && "
                    "if command -v sha256sum >/dev/null; then h=sha256sum; else h='shasum -a 256'; fi; "
                    "k=$(printf %s \"$CLAUDE_CODE_SESSION_ID\" | $h); k=${k%% *}; "
                    "case \"$k\" in ''|*[!0-9a-f]*) k=all;; esac; "
                    "[ -n \"$CLAUDE_CODE_SESSION_ID\" ] || k=all; "
                    "t=$(mktemp \"$d/.gap.XXXXXXXX\") && printf '\"%s\"' \"${t##*/}\" > \"$t\" && mv -f \"$t\" \"$d/$k.gap\"")
        code = "export SONJARI_HOOK_HOST_PID=$PPID; " + shlex.join(
            [*supervisor_args, str(executable), *map(str, args)]) + (
                " 2>/dev/null || { " + lost + "; } 2>/dev/null; exit 0")
        entry = {"command": code} if shell_form else {"command": "/bin/sh", "args": ["-c", code]}
    return {"type": "command", **entry, "timeout": seconds + 5, "onFailure": "continue"}


def profile_path(home):
    directory = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(directory).expanduser() if directory else Path(home) / ".claude") / "settings.json"


@lru_cache(maxsize=1)
def _user_dacl():
    """Protected DACL containing exactly the current process token's user SID."""
    import ctypes as c
    from ctypes import wintypes as w
    from .winapi import advapi32, kernel32
    token = w.HANDLE()
    if not advapi32.OpenProcessToken(w.HANDLE(-1), 8, c.byref(token)):
        raise c.WinError(c.get_last_error())
    try:
        size = w.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, c.byref(size))
        info = c.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, info, size, c.byref(size)):
            raise c.WinError(c.get_last_error())
        sid = c.cast(info, c.POINTER(c.c_void_p))[0]
        value = w.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(c.c_void_p(sid), c.byref(value)):
            raise c.WinError(c.get_last_error())
        try:
            return "D:P(A;OICI;FA;;;" + value.value + ")"
        finally:
            kernel32.LocalFree(c.cast(value, c.c_void_p))
    finally:
        kernel32.CloseHandle(token)


def _private(path):
    if os.name != "nt":
        path.chmod(0o700 if path.is_dir() else 0o600)
        return
    import ctypes as c
    from .winapi import advapi32, kernel32
    sd = c.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(_user_dacl(), 1, c.byref(sd), None):
        raise c.WinError(c.get_last_error())
    try:
        if not advapi32.SetFileSecurityW(str(path), 0x80000004, sd):
            raise c.WinError(c.get_last_error())
    finally:
        kernel32.LocalFree(sd)


def _snapshot(folder, raw):
    folder.mkdir(parents=True, exist_ok=True)
    _private(folder)
    fd, name = tempfile.mkstemp(suffix=".bak", dir=folder)
    path = Path(name)
    with os.fdopen(fd, "wb") as out:
        _private(path)
        out.write(raw)
    return path


def _prune(folder, pinned):
    files = sorted(folder.glob("*.bak"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    keep = {Path(p) for p in pinned if p}
    for path in files:
        if len(keep) < 5:
            keep.add(path)
        elif path not in keep:
            path.unlink(missing_ok=True)


def _put_absent(source, dest):
    if os.name == "nt":
        source.rename(dest)  # fails if an external editor has already saved
    else:
        os.link(source, dest)
        source.unlink()


class _Unowned(Exception):
    pass


class _Conflict(OSError):
    pass


def _guard_displaced(path, stack):
    if os.name != "nt":
        return
    # A writer with an open handle must finish first. Rename-by-save is still
    # allowed and will be caught by the identity check or no-replace publish.
    from ctypes import wintypes as w
    from .winapi import kernel32
    handle = kernel32.CreateFileW(str(path), 0x80000000, 5, None, 3, 0, None)
    if handle == w.HANDLE(-1).value:
        raise _Conflict
    stack.callback(kernel32.CloseHandle, handle)


def _publish(path, target, version, folder, *, before_publish=None):
    """Claim the inspected inode before publishing. Never replace a newly saved path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    held = path.with_name("." + uuid.uuid4().hex + ".displaced")
    tmp = path.with_name("." + uuid.uuid4().hex + ".new")
    guards = ExitStack()
    if version and os.name != "nt" and path.parent.stat().st_dev != folder.stat().st_dev:
        # POSIX advisory locks do not restrain other editors. We must retain
        # the displaced inode for an editor that already holds it open.
        raise OSError("snapshot directory and target must share a filesystem")
    try:
        if target is not None:
            with tmp.open("xb") as out:
                if version:
                    _copy_config_mode(path, tmp)
                out.write(target.encode())
        if _read_config_version(path)[1] != version:
            raise _Conflict
        if before_publish is not None:
            before_publish(tmp)
        if version:
            try:
                path.rename(held)
            except FileNotFoundError as exc:
                raise _Conflict from exc
            _guard_displaced(held, guards)
            if _read_config_version(held)[1] != version:
                raise _Conflict
        if target is not None:
            try:
                _put_absent(tmp, path)
            except FileExistsError as exc:
                raise _Conflict from exc
        elif path.exists():
            raise _Conflict
    except BaseException:
        if held.exists():
            try:
                _put_absent(held, path)
            except FileExistsError:
                _snapshot(folder, held.read_bytes())
                held.unlink()
        raise
    else:
        if os.name != "nt" and held.exists():
            archived = folder / (uuid.uuid4().hex + ".bak")
            held.rename(archived)
            _private(archived)
        else:
            held.unlink(missing_ok=True)
    finally:
        guards.close()
        tmp.unlink(missing_ok=True)


def edit(path, state_dir, transform, clock=time.time, configure=None, prepare=None):
    """Share one baseline across installers. Only a matching fingerprint can restore it."""
    result = {"ok": True, "changed": False, "path": str(path)}
    try:
        state_dir = Path(state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(state_dir / "hook-settings.sqlite3")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS edits(path TEXT PRIMARY KEY, backup TEXT, original BLOB, digest BLOB)")
            key = str(path.resolve())
            if prepare:
                transform = prepare(db, key)
            folder = state_dir / "hook-backups" / hashlib.sha256(key.encode()).hexdigest()
            record = db.execute("SELECT backup, original, digest FROM edits WHERE path=?", (key,)).fetchone()
            raw, version = _read_config_version(path)
            current = raw.decode("utf-8") if version else None
            baseline = current
            original = hashlib.sha256(raw).digest()
            tracked = record and original == record[2]
            if tracked:
                try:
                    saved = Path(record[0]).read_bytes() if record[0] else b""
                except FileNotFoundError:
                    tracked = False
                else:
                    tracked = hashlib.sha256(saved).digest() == record[1]
                    if tracked:
                        baseline = saved.decode("utf-8") if record[0] else None
            target = transform(current, baseline)
            if configure is not None:
                configure(db)
            if target == current:
                return result
            backup = str(_snapshot(folder, raw)) if version else ""
            try:
                _publish(path, target, version, folder)
            except _Conflict:
                conflict, conflict_version = _read_config_version(path)
                copy = str(_snapshot(folder, conflict)) if conflict_version else ""
                _prune(folder, (backup, copy, record[0] if record else ""))
                # Roll back prospective ownership and option changes.
                db.rollback()
                return {**result, "ok": False, "error": "config_changed", "backup": backup, "conflict": copy}
            except OSError:
                _prune(folder, (backup, record[0] if record else ""))
                raise
            if target == baseline or target is None:
                db.execute("DELETE FROM edits WHERE path=?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO edits VALUES (?,?,?,?)",
                           (key, record[0] if tracked else backup, record[1] if tracked else original,
                            hashlib.sha256(target.encode()).digest()))
            _prune(folder, (backup, record[0] if tracked and target != baseline else ""))
            return {**result, "changed": True, "backup": backup}
    except _Unowned:
        return {**result, "ok": False, "error": "unowned_hook_conflict"}
    except (ValueError, TypeError, RecursionError):
        return {**result, "ok": False, "error": "config_not_json"}
    except (OSError, sqlite3.Error):
        return {**result, "ok": False, "error": "config_write_failed"}


_decoder = json.JSONDecoder()
_space = re.compile(r"\s*")


def _members(raw):
    """Yield (key/index, start of member, start of value, end of value) in valid JSON."""
    pos = _space.match(raw, 1).end()
    index = 0
    while raw[pos] not in "]}":
        start = pos
        if raw[0] == "{":
            key, end = _decoder.raw_decode(raw, pos)
            colon = _space.match(raw, end).end()
            pos = _space.match(raw, colon + 1).end()
        else:
            key = index
        _, end = _decoder.raw_decode(raw, pos)
        yield key, start, pos, end
        pos = _space.match(raw, end).end()
        if raw[pos] == ",":
            pos = _space.match(raw, pos + 1).end()
        index += 1


def _rewrite(raw, changes, additions=()):
    """Splice only modified members. Keep original key spelling, values and whitespace."""
    chunks = []
    previous = 1
    for key, start, pos, end in _members(raw):
        replacement = changes.get(key, raw[pos:end])
        if replacement is not None:
            separator = raw[previous:start]
            # When removing a leading member its text must not become part of the prefix.
            if not chunks:
                separator = raw[1:_space.match(raw, 1).end()]
            chunks.append(separator + raw[start:pos] + replacement)
        previous = end
    for item in additions:
        chunks.append(("," if chunks else "") + item)
    return raw[0] + "".join(chunks) + raw[previous:]


def _object(raw, changes):
    keys = {k for k, *_ in _members(raw)}
    return _rewrite(raw, changes, [json.dumps(k) + ":" + v for k, v in changes.items()
                                   if k not in keys and v is not None])


def _json(raw):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("duplicate settings key")
        return data
    return json.loads(raw.lstrip("\ufeff"), object_pairs_hook=unique) if raw is not None else {}


def hook_text(current, baseline, entries, owns, enabled):
    data, original = _json(current), _json(baseline)
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise ValueError("invalid hook settings")
    text = current if current is not None else "{}"
    start = len(text) - len(text.lstrip("\ufeff \r\n\t"))
    end = _decoder.raw_decode(text, start)[1]
    root = text[start:end]
    def field(raw, name, fallback):
        return next((raw[p:e] for k, _, p, e in _members(raw) if k == name), fallback)

    hooks = field(root, "hooks", "{}")
    old_hooks = original.get("hooks", {})
    edits = {}
    for event, wanted in entries.items():
        groups = field(hooks, event, "[]")
        if not groups.startswith("["):
            raise ValueError("invalid hook groups")
        found = []
        changed = {}
        for i, _, pos, stop in _members(groups):
            group = groups[pos:stop]
            if not group.startswith("{"):
                continue
            items = field(group, "hooks", "[]")
            if not items.startswith("["):
                continue
            removed = {j: None for j, _, p, e in _members(items) if owns(json.loads(items[p:e]))}
            if removed:
                found.append(json.loads(group))
                kept = _rewrite(items, removed)
                changed[i] = _object(group, {"hooks": kept}) if json.loads(kept) else None
        if enabled and found == wanted:
            continue
        if not found and not enabled:
            continue
        new = _rewrite(groups, changed, [json.dumps(g, ensure_ascii=False) for g in wanted] if enabled else [])
        edits[event] = new if json.loads(new) or old_hooks.get(event) == [] else None
    if not edits:
        return current
    new_hooks = _object(hooks, edits)
    root = _object(root, {"hooks": new_hooks if json.loads(new_hooks) or old_hooks == {} and "hooks" in original else None})
    target = text[:start] + root + text[end:]
    return baseline if _json(target) == original else target


def install(path, state_dir, entries, legacy, enabled, clock=time.time, configure=None, *, owner):
    def prepare(db, key):
        db.execute("CREATE TABLE IF NOT EXISTS hook_owners(path TEXT, owner TEXT, entries TEXT, PRIMARY KEY(path,owner))")
        row = db.execute("SELECT entries FROM hook_owners WHERE path=? AND owner=?", (key, owner)).fetchone()
        recorded = json.loads(row[0]) if row else []
        current = [h for groups in entries.values() for group in groups for h in group["hooks"]]
        # Only pre-receipt installations use the bounded legacy matcher.
        owns = (lambda h: h in recorded) if row else legacy
        if enabled:
            db.execute("INSERT OR REPLACE INTO hook_owners VALUES (?,?,?)", (key, owner, json.dumps(current)))
        else:
            db.execute("INSERT OR REPLACE INTO hook_owners VALUES (?,?,?)", (key, owner, "[]"))
        def transform(raw, base):
            # A matching new-format command without a receipt is not ours. Do
            # not acquire it by appending an indistinguishable duplicate.
            if enabled:
                data = _json(raw)
                if not isinstance(data, dict):
                    raise ValueError("invalid settings object")
                hooks = data.get("hooks", {})
                if isinstance(hooks, dict):
                    for event in entries:
                        groups = hooks.get(event, [])
                        if not isinstance(groups, list):
                            continue
                        for group in groups:
                            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                                if any(h in current and not owns(h) for h in group["hooks"]):
                                    raise _Unowned
            return hook_text(raw, base, entries, owns, enabled)
        return transform
    return edit(path, state_dir, None, clock, configure, prepare)

def recorded(path, state_dir, owner):
    uri = (Path(state_dir) / "hook-settings.sqlite3").resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute("SELECT entries FROM hook_owners WHERE path=? AND owner=?",
                             (str(path.resolve()), owner)).fetchone()
            return json.loads(row[0]) if row else []
    except (sqlite3.Error, ValueError):
        return []

def edit_block(path, state_dir, owner, locate, block, clock, *, bom=False):
    """Record the separator we inserted. Preserve a line boundary between surviving paragraphs."""
    def prepare(db, key):
        db.execute("CREATE TABLE IF NOT EXISTS note_edges(path TEXT, owner TEXT, prefix TEXT, sep TEXT,"
                   "PRIMARY KEY(path,owner))")
        row = db.execute("SELECT prefix,sep FROM note_edges WHERE path=? AND owner=?", (key,owner)).fetchone()
        def change(current, baseline):
            raw = current or ""
            span = locate(raw)
            if span is None:
                if block is None:
                    return current
                head = "\ufeff" if current is None and bom else raw
                sep = "\n" if head.strip("\ufeff") and not head.endswith("\n") else ""
                prefix = head + sep
                db.execute("INSERT OR REPLACE INTO note_edges VALUES (?,?,?,?)",
                           (key, owner, hashlib.sha256(prefix.encode()).hexdigest(), sep))
                return prefix + block + "\n"
            start, end = span
            if block is not None:
                nl = "\r\n" if "\r\n" in raw[start:end] else "\n"
                return raw[:start] + block.replace("\n", nl) + raw[end:]
            prefix, tail = raw[:start], raw[end:]
            if tail.startswith("\r\n"):
                tail = tail[2:]
            elif tail.startswith("\n"):
                tail = tail[1:]
            if row and row[0] == hashlib.sha256(prefix.encode()).hexdigest() and row[1]:
                without = prefix.removesuffix(row[1])
                if not tail or tail.startswith(("\n", "\r\n")) or without.endswith("\n"):
                    prefix = without
            db.execute("DELETE FROM note_edges WHERE path=? AND owner=?", (key,owner))
            result = prefix + tail
            if result == (baseline or "") or baseline is None and result == "\ufeff":
                return baseline
            return result
        return change
    return edit(path, state_dir, None, clock, prepare=prepare)
