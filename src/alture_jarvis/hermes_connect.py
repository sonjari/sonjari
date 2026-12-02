"""One preview, one profile. Keep ownership and interrupted publications across restarts."""

import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from . import hook_settings, mcp_connect as mc
from .hermes_model import model_choice


class Conflict(ValueError):
    def __init__(self, reason="config_changed", backups=()):
        super().__init__(reason)
        self.backups = list(backups)


def failure(reason, backups=()):
    return {"ok": False, "status": "conflict", "error": reason, "retry": True,
            "paths": [], "backups": list(backups)}


def _identity(directory):
    real = directory.resolve(strict=True)
    st = real.stat()
    if not real.is_dir() or not st.st_ino:
        raise Conflict("profile_changed")
    return [str(real), st.st_dev, st.st_ino]


def binding(service, path):
    for root in (service.localappdata, service.home):
        if path.parent.is_relative_to(root) and path.is_absolute() and ".." not in path.parts:
            base = _identity(root)
            if root.is_relative_to(service.home) and not Path(base[0]).is_relative_to(service.home.resolve(strict=True)):
                raise Conflict("invalid_config_path")
            if not os.path.lexists(path.parent):
                anchor = _identity(path.parent.parent)
                if Path(anchor[0]).is_relative_to(base[0]) and path.parent.parent.name != "profiles":
                    return {"root": base, "allowed_root": str(root), "create_under": anchor, "path": str(path)}
                break
            parent = _identity(path.parent)
            home = path.parent.parent.parent if path.parent.parent.name == "profiles" else path.parent
            profile_root = _identity(home)
            if Path(parent[0]).is_relative_to(profile_root[0]) and Path(profile_root[0]).is_relative_to(base[0]):
                return {"root": base, "allowed_root": str(root), "profile_root": profile_root,
                        "parent": parent, "path": str(path)}
            break
    raise Conflict("invalid_config_path")


@contextmanager
def _pin(directory, identity, expected):
    """Keep an inspected directory stable until its last child operation finishes."""
    with ExitStack() as stack:
        real = Path(identity[0])
        if os.name == "nt":
            from ctypes import wintypes
            from .winapi import kernel32
            # Pin both the chosen links and the resolved directory chain against rename.
            directories = []
            for root, parent in ((Path(expected["root"][0]), real), (Path(expected["allowed_root"]), directory)):
                directories.extend(d for d in (*reversed(parent.parents), parent) if d.is_relative_to(root))
            for d in dict.fromkeys(directories):
                share = 1 if d.lstat().st_file_attributes & 0x400 else 3
                handle = kernel32.CreateFileW(str(d), 0, share, None, 3, 0x02200000, None)
                if handle == wintypes.HANDLE(-1).value:
                    raise Conflict("profile_changed")
                stack.callback(kernel32.CloseHandle, handle)
            anchor = real
        else:
            fd = os.open(real, os.O_RDONLY | os.O_DIRECTORY)
            stack.callback(os.close, fd)
            anchor = Path("/dev/fd") / str(fd)
            st = os.fstat(fd)
            if not anchor.is_dir() or [st.st_dev, st.st_ino] != identity[1:]:
                raise Conflict("profile_changed")
        if _identity(directory) != identity:
            raise Conflict("profile_changed")
        yield anchor


@contextmanager
def _directory(service, plan):
    path, expected = plan.path, plan.binding
    with ExitStack() as stack:
        if binding(service, path) != expected:
            raise Conflict("profile_changed")
        if "create_under" in expected:
            identity = expected["create_under"]
            anchor = stack.enter_context(_pin(path.parent.parent, identity, expected))
            if binding(service, path) != expected:
                raise Conflict("profile_changed")
            try:
                (anchor / path.parent.name).mkdir(mode=0o700)
            except FileExistsError as exc:
                raise Conflict("profile_changed") from exc
            created = binding(service, path)
            if (created.get("root") != expected["root"] or "parent" not in created
                    or Path(created["parent"][0]) != Path(identity[0]) / path.parent.name):
                raise Conflict("profile_changed")
            expected = created
        anchor = stack.enter_context(_pin(path.parent, expected["parent"], expected))
        if binding(service, path) != expected:
            raise Conflict("profile_changed")
        plan.binding = expected
        yield anchor / path.name


def _version(value):
    if value is None:
        return None
    return {**asdict(value), "digest": value.digest.hex()}


def _entry_digest(entry):
    try:
        return hashlib.sha256(json.dumps(entry, sort_keys=True, allow_nan=False).encode()).hexdigest()
    except (ValueError, TypeError, RecursionError) as exc:
        raise Conflict("server_name_conflict") from exc


def _record_path(service, path):
    key = hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()
    return Path(service.config.data_dir) / "hermes-receipts" / (key + ".json")


def _read_record(file):
    try:
        record = json.loads(file.read_bytes())
        if not isinstance(record, dict) or record.get("pending") and not (
                {"before", "after", "backups", "binding"} <= record.keys()
                and isinstance(record.get("previous"), dict) and isinstance(record.get("next"), dict)):
            raise ValueError("invalid receipt")
        return record
    except FileNotFoundError:
        return {}
    except (ValueError, UnicodeError) as exc:
        raise Conflict("receipt_conflict") from exc


def _save(file, data):
    fd, name = tempfile.mkstemp(dir=file.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(json.dumps(data, ensure_ascii=False).encode())
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, file)
    finally:
        Path(name).unlink(missing_ok=True)


def _finish_receipt(file, record):
    _save(file, record)


def _legacy_entry(service, entry):
    """Exact emitted shapes, with paths and endpoint derived from this installation."""
    current = mc.server_entry(service.config, python=service._python_override)
    if current["args"] != ["-m", "alture_jarvis.mcp_server"]:
        return False
    if entry == current:
        return True
    # The pre-package emitter wrote the interpreter, source path and direct token-file path.
    native = mc.server_entry(service.config, python=service.python)
    native["env"]["JARVIS_TOKEN_FILE"] = str(Path(service.config.data_dir) / "control.token")
    if entry == native:
        return True
    if os.name == "nt":
        from .brand import LEGACY_MCP_ALIAS
        alias_path = mc.msix_alias_path()
        env = {k: v for k, v in current["env"].items() if k != "PYTHONPATH"}
        for alias in (mc.MCP_ALIAS, LEGACY_MCP_ALIAS, "alture-jarvis-mcp.exe"):
            if entry == {**current, "command": str(alias_path.with_name(alias)), "env": env}:
                return True
    return False


def ownership(service, path, stamp, version, data, *, adapter=None):
    record = _read_record(adapter.record_file if adapter else _record_path(service, path))
    if record and record.get("binding") != stamp:
        if not record.get("removed_id"):
            raise Conflict("profile_changed")
        record = {}
    if record.get("pending"):
        current = _version(version)
        if current == record["after"]:
            record = record["next"]
        elif current == record["before"]:
            record = record["previous"]
        else:
            raise Conflict("receipt_conflict", record["backups"])
    servers = data.get("mcp_servers", {})
    names = (mc.SERVER_NAME,) if adapter else (mc.SERVER_NAME, *mc.LEGACY_SERVER_NAMES)
    keys = [key for key in names if key in servers]
    if keys:
        key = keys[0]
        digest = _entry_digest(servers[key])
        if len(keys) == 1:
            if not record:
                legacy = servers[key] == service.entry() if adapter else _legacy_entry(service, servers[key])
                if legacy:
                    return {"legacy": True, "managed_key": key, "entry_digest": digest}
            if record.get("managed_key", mc.SERVER_NAME) == key and record.get("entry_digest") == digest:
                return record
        raise Conflict("server_name_conflict")
    return record


@dataclass
class Plan:
    id: str
    path: Path
    binding: dict
    version: object
    entry_digest: str
    owner_id: str | None
    model: dict | None
    expires: float


def preview(service, row, original, version):
    result = {**row["preview"], "ok": False, "error": row["reason"], "config_paths": row["config_paths"],
              "paths": [], "backups": [], "can_connect": False}
    if row["reason"]:
        conflicts = {"server_name_conflict", "profile_changed", "receipt_conflict", "config_changed", "invalid_config_path"}
        return {**result, "status": "conflict" if row["reason"] in conflicts else "preview_only",
                "manual": result["yaml"], "backups": row.get("backups", [])}
    path = Path(result["path"])
    overlap, _ = model_choice(original, service.config)
    now = service.clock()
    plan = Plan(uuid.uuid4().hex, path, row["binding"], version, _entry_digest(service.entry()),
                row["receipt_id"], overlap, now + 300)
    service._hermes_plans = {k: v for k, v in service._hermes_plans.items() if v.expires > now}
    service._hermes_plans[plan.id] = plan
    return {**result, "ok": True, "can_connect": True, "plan_id": plan.id, "expires": plan.expires,
            "model_overlap": overlap, "receipt_id": row.get("receipt_id"), "status": "preview"}


def _complete_guides(service, client, path, file, record, add, backups):
    """Called with the profile writer lock held, including on a repeated plan."""
    rid = record.get("id") if add else record.get("removed_id")
    result = {"ok": True, "receipt_id": record.get("id"), "paths": [str(path)], "backups": list(backups)}
    if client not in {"codex", "hermes", "gemini", "antigravity"} or not rid:
        return result
    if not add and not record.get("guide_cleanup"):
        return result
    note = service.sync_connection_guides(client, path, add=add)
    extra = note.get("backups", []) + ([note["backup"]] if note.get("backup") else [])
    result["backups"] = list(dict.fromkeys([*backups, *extra]))
    updated = dict(record)
    if extra:
        updated["backups"] = list(dict.fromkeys(record.get("backups", []) + extra))
    if add:
        updated["guides"] = True
    if note.get("ok"):
        updated.pop("guide_cleanup", None)
        result["note_path"] = note.get("path")
    else:
        result.update(ok=False, error=note.get("error", "guide_write_failed"), receipt_id=rid)
    if updated != record:
        _save(file, updated)
    return result


def change(service, plan, *, add, match_model=False, adapter=None, receipt_only=False):
    backups = []
    path = plan.path
    client = adapter.client if adapter else "hermes"
    if receipt_only:
        client = None
    try:
        valid_target = adapter.allowed(add) if adapter else path in service._hermes_candidates()
        if (plan.expires <= service.clock() or not valid_target
                or plan.entry_digest != _entry_digest(service.entry())):
            raise Conflict("plan_changed")
        if match_model and plan.model is None:
            raise Conflict("model_choice_changed")
        if not add and "create_under" in plan.binding:
            if binding(service, path) != plan.binding:
                raise Conflict("profile_changed")
            return {"ok": True, "paths": [], "backups": []}
        with _directory(service, plan) as target:
            file = adapter.record_file if adapter else _record_path(service, path)
            file.parent.mkdir(parents=True, exist_ok=True)
            # Serialize cooperating processes while the independent intent file is durable.
            with closing(sqlite3.connect(file.parent / "writer.sqlite3")) as lock:
                lock.execute("BEGIN IMMEDIATE")
                raw, version = mc._read_config_version(target)
                original = raw.decode()
                data = adapter.mapping(original) if adapter else mc._hermes_mapping(original)
                record = ownership(service, path, plan.binding, version, data, adapter=adapter)
                entry = service.entry()
                key = record.get("managed_key", mc.SERVER_NAME)
                registered = key in data.get("mcp_servers", {})
                if add and registered and record.get("plan_id") == plan.id and record["match_model"] == match_model:
                    return _complete_guides(service, client, path, file, record, add, backups)
                if version != plan.version:
                    raise Conflict()
                if record.get("id") != plan.owner_id:
                    raise Conflict("receipt_conflict")
                adopting = record.get("legacy", False)
                if adopting:
                    record = {"id": uuid.uuid4().hex, "binding": plan.binding, "managed_key": key,
                              "entry_digest": record["entry_digest"]}
                if adapter:
                    changed = adapter.edit(original, entry, add, key, record)
                else:
                    changed, _ = mc._hermes_edit(original, entry, add=add, name=key)
                if not add and not registered and record.get("id"):
                    record = {"removed_id": record["id"], "binding": plan.binding, "guide_cleanup": record.get("guides", client == "codex")}
                if match_model:
                    overlap, changed = model_choice(changed, service.config, apply=True)
                    if not plan.model or not overlap or overlap["sonjari"] != plan.model["sonjari"]:
                        raise Conflict("model_choice_changed")
                if changed == original:
                    if adopting:
                        record.update(plan_id=plan.id, match_model=match_model)
                    if _read_record(file) != record:
                        if mc._read_config_version(target)[1] != version:
                            raise Conflict("receipt_conflict")
                        try:
                            _finish_receipt(file, record)
                        except OSError as exc:
                            raise Conflict("receipt_conflict", record.get("backups", [])) from exc
                    return _complete_guides(service, client, path, file, record, add, backups)
                if binding(service, path) != plan.binding:
                    raise Conflict("profile_changed")
                if version is not None:
                    if not version.mode & 0o222:
                        raise Conflict("config_readonly")
                    backup = mc._backup(target, service.clock)
                    backups.append(str(Path(plan.binding["parent"][0]) / backup.name))
                    if backup.read_bytes() != raw or backup.stat().st_mtime_ns != version.mtime_ns:
                        raise Conflict()
                if add:
                    installed = (adapter.mapping(changed) if adapter else mc._hermes_mapping(changed))["mcp_servers"][key]
                    new = {"id": record.get("id") or uuid.uuid4().hex, "binding": plan.binding,
                           "managed_key": key,
                           "plan_id": plan.id, "match_model": match_model, "entry_digest": _entry_digest(installed),
                           "backups": backups, "guides": client in {"codex", "hermes", "gemini", "antigravity"}}
                    if adapter:
                        new.update(adapter.receipt_fields(original, version))
                else:
                    new = {"removed_id": record["id"], "binding": plan.binding, "guide_cleanup": record.get("guides", client == "codex")}

                def prepare(staged):
                    if binding(service, path) != plan.binding:
                        raise Conflict("profile_changed")
                    pending = {"pending": True, "binding": plan.binding, "before": _version(version),
                               "after": _version(mc._read_config_version(staged)[1]) if changed is not None else None,
                               "previous": record, "next": new, "backups": backups}
                    try:
                        _save(file, pending)
                    except OSError as exc:
                        raise Conflict("receipt_conflict") from exc

                # The hook publisher retains a displaced POSIX inode for open editors.
                archive = file.parent / "displaced"
                archive.mkdir(exist_ok=True)
                try:
                    for delay in (*mc._REPLACE_RETRY_SEC, None):
                        if binding(service, path) != plan.binding or mc._read_config_version(target)[1] != version:
                            raise hook_settings._Conflict
                        try:
                            hook_settings._publish(target, changed, version, archive, before_publish=prepare)
                            break
                        except mc._ConfigAclError:
                            raise
                        except PermissionError:
                            # Cleanup may fail after publication. Keep the intent for recovery.
                            if mc._read_config_version(target)[1] != version:
                                raise Conflict("receipt_conflict")
                            if delay is None:
                                raise
                            mc.time.sleep(delay)
                except hook_settings._Conflict:
                    # Publication lost the exclusive destination. The external save owns it.
                    if _read_record(file).get("pending"):
                        _save(file, record)
                    raise
                pending = _read_record(file)
                if _version(mc._read_config_version(target)[1]) != pending["after"]:
                    raise Conflict("receipt_conflict")
                try:
                    _finish_receipt(file, new)
                except OSError as exc:
                    raise Conflict("receipt_conflict") from exc
                if mc.msix.hidden_from_other_apps(path, localappdata=service.localappdata, appdata=service.appdata):
                    return {**failure("msix_new_file_hidden", backups), "manual": "" if adapter else service.manual("hermes"),
                            "config_paths": [str(path)]}
                return _complete_guides(service, client, path, file, new, add, backups)
    except Conflict as exc:
        return failure(str(exc), backups or exc.backups)
    except (hook_settings._Conflict, mc._ConfigChanged, FileNotFoundError):
        return failure("config_changed", backups)
    except (ValueError, yaml.YAMLError, RecursionError):
        return failure("edit_unsupported" if adapter else "yaml_edit_unsupported", backups)
    except mc._ConfigAclError:
        return {**failure("config_write_failed", backups), "status": "error", "detail": "원본 파일의 접근 권한을 보존할 수 없습니다."}
    except (OSError, sqlite3.Error):
        return {**failure("config_write_failed", backups), "status": "error"}


def host_task(row, original):
    profile = str(Path(row["preview"]["path"]).parent)
    model = mc._hermes_mapping(original).get("model")
    argv = [row["cli"] or "hermes", "chat", "-Q"]
    if isinstance(model, dict):
        for key, flag in (("default", "-m"), ("provider", "--provider")):
            if isinstance(model.get(key), str) and model[key]:
                argv.extend((flag, model[key]))
    query = ("sonjari_task로 https://example.com 의 h1을 읽게 하고 sonjari_task_status로 완료를 확인하세요. "
             "제목 한 줄과 실제 job_id를 답하세요.")
    return {"ok": True, "status": "pending_human_verify", "label": "연결 확인", "config_present": True,
            "host_task_passed": None, "receipt_id": row["receipt_id"], "query": query,
            "command": {"env": {"HERMES_HOME": profile},
                        "argv": [*argv, "--max-turns", "12", "--run-budget", "900", "--query-file", "task.txt"],
                        "query_file": "task.txt"},
            "rule": {"profile": profile, "server_key": row["managed_key"], "expected_h1": "Example Domain",
                     "match": ["profile", "server_key", "job_id"], "job": {"origin": "mcp", "status": "completed"},
                     "receipt_id": row["receipt_id"], "job_created_during": "host_run",
                     "task_url": "https://example.com", "required_calls": ["sonjari_task", "sonjari_task_status"],
                     "missing_evidence": "pending_human_verify", "mismatch": "failed",
                     "evidence": "이번 명령의 프로필과 서버 호출 기록을 영수증과 대조하고, 응답의 job_id로 손자리 "
                                 "작업을 찾아 이번 과제와 h1 정답을 모두 확인합니다. 기록이 없으면 대기합니다."}}
