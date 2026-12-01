"""Local Sonjari stdio connections. HTTP accepts only enumerated profiles, plans and receipts."""

import hashlib
import json
import os
import sqlite3
import sys
import uuid
from contextlib import closing
from pathlib import Path
from threading import RLock
from types import SimpleNamespace

from . import hermes_connect as hc, mcp_connect as mc
from .connect_formats import AntigravityConfig, GeminiConfig, JsonConfig, TomlConfig, edit


def _id(value):
    return hashlib.sha256(os.fsencode(value)).hexdigest()


def _blocked(reason, diff=""):
    return {**hc.failure(reason), "can_connect": False, "redacted_diff": diff,
            "status": "conflict" if reason in {"server_name_conflict", "receipt_conflict"} else "preview_only"}


class Profile:
    def __init__(self, service, client, name, path):
        self.service, self.client, self.name, self.path = service, client, name, path
        self.id = _id(f"{client}/{path}")

    def target(self, detected):
        return {"client": self.client, "name": self.name, "profile_id": self.id,
                "path": str(self.path or ""), "scope": "user" if self.path else "unconfirmed",
                "installed_version": None, "detected": detected}


class Hermes(Profile):
    def detect(self):
        row, _, _, _ = self.service._hermes_plan(self.service.entry(), add=True, selected=str(self.path))
        return {**self.target(row["installed"]), "registered": row["registered"], "reason": row["reason"],
                "receipt_id": row["receipt_id"]}

    def preview(self):
        result = self.service.preview_hermes(str(self.path))
        if result.get("can_connect"):
            plan = self.service._hermes_plans[result["plan_id"]]
            if plan.version and not plan.version.mode & 0o222:
                return _blocked("config_readonly")
            result.update(before_digest=plan.version.digest.hex() if plan.version else None,
                          entry_digest=plan.entry_digest)
        return {**result, "redacted_diff": result["yaml"] if result.get("changed", True) else ""}

    def connect(self, plan_id, match_model=False):
        return self.service.connect_hermes(plan_id, match_model=match_model)

    def verify(self, rid):
        return {"server_lists_tools": None, **self.service.verify("hermes:" + str(self.path), receipt_id=rid)}

    def disconnect(self, rid):
        return self.service.disconnect_hermes(str(self.path), rid)


class ConfigProfile(Profile):
    def legacy_change(self, add):
        try:
            plan, _, _ = self.plan(add)
            return hc.change(self.service, plan, add=add, adapter=self)
        except hc.Conflict as exc:
            return hc.failure(str(exc))
        except (ValueError, OSError, RecursionError):
            return hc.failure("config_unreadable")

    @property
    def record_file(self):
        return Path(self.service.config.data_dir) / "connect2-receipts" / (self.id + ".json")

    def installed(self):
        command = {"antigravity": "agy", "vscode": "code"}.get(self.client, self.client)
        if self.service.which(command):
            return True
        if self.client in {"cursor", "codex"}:
            return self.path.parent.is_dir()
        return bool(self.path and self.path.is_file())

    def reason(self, add):
        if self.client == "vscode":
            return "harness_unconfirmed"
        if sys.platform not in {"win32", "darwin"}:
            return "platform_unconfirmed"
        if self.client == "codex" and os.environ.get("CODEX_HOME"):
            if Path(os.environ["CODEX_HOME"]) != self.path.parent:
                return "profile_unconfirmed"
        if ((self.client == "gemini" and os.environ.get("GEMINI_CLI_HOME"))
                or (self.client == "antigravity" and os.environ.get("GEMINI_HOME"))):
            return "profile_unconfirmed"
        if mc.msix.hidden_from_other_apps(self.path, localappdata=self.service.localappdata,
                                          appdata=self.service.appdata):
            return "msix_new_file_hidden"
        if add and not self.installed():
            return "not_installed"
        return ""

    def allowed(self, add):
        return not self.reason(add)

    def parse(self, source):
        formats = {"codex": TomlConfig, "gemini": GeminiConfig, "antigravity": AntigravityConfig, "cursor": JsonConfig}
        return formats[self.client](source)

    def mapping(self, source):
        return {"mcp_servers": self.parse(source).servers}

    def receipt_fields(self, source, version):
        config = self.parse(source)
        return {"created_map": config.key not in config.data,
                "added_newline": bool(source and not source.endswith("\n")),
                "created_file": version is None,
                "empty_prefix": source if not source.removeprefix("\ufeff").strip() else None}

    def edit(self, source, entry, add, key, record):
        config = self.parse(source)
        if add:
            for legacy in mc.LEGACY_SERVER_NAMES:
                if legacy in config.servers:
                    source = edit(config, entry, add=False, key=legacy, record={})
                    config = self.parse(source)
        if not add and key in config.servers and record.get("empty_prefix") is not None:
            prefix = record["empty_prefix"]
            generated = edit(self.parse(prefix), config.servers[key], add=True, key=key, record={})
            if source == generated:
                return None if record.get("created_file") else prefix
        return edit(config, entry, add=add, key=key, record=record)

    def inspect(self):
        stamp = hc.binding(self.service, self.path)
        raw, version = mc._read_config_version(self.path)
        source = raw.decode()
        data = self.mapping(source)
        owner = hc.ownership(self.service, self.path, stamp, version, data, adapter=self)
        if stamp != hc.binding(self.service, self.path):
            raise hc.Conflict("profile_changed")
        return stamp, version, source, owner, mc.SERVER_NAME in data["mcp_servers"]

    def detect(self):
        row = self.target(self.installed())
        reason = self.reason(True)
        registered, receipt = False, None
        if not reason:
            try:
                _, version, _, owner, registered = self.inspect()
                receipt = owner.get("id")
                if version and not version.mode & 0o222:
                    reason = "config_readonly"
            except hc.Conflict as exc:
                reason = str(exc)
            except (OSError, ValueError, RecursionError):
                reason = "config_unreadable"
        return {**row, "registered": registered, "receipt_id": receipt, "reason": reason}

    def snippet(self):
        entry = self.service.entry()
        if self.client == "codex":
            return mc.codex_block(entry)
        if self.client == "vscode":
            sample = {"servers": {mc.SERVER_NAME: {"type": "stdio", **entry}}}
            return "Local · .vscode/mcp.json\n" + json.dumps(sample, indent=2, ensure_ascii=False)
        return json.dumps({"mcpServers": {mc.SERVER_NAME: entry}}, indent=2, ensure_ascii=False)

    def _connect_diff(self, source, changed):
        config = self.parse(source)
        removed = ["- " + name for name in mc.LEGACY_SERVER_NAMES if name in config.servers]
        if removed:
            # A removed line can contain a neighbor's credentials. Show only the known names and generated entry.
            if mc.SERVER_NAME not in config.servers:
                removed.extend("+ " + line for line in self.snippet().splitlines())
            return "\n".join(removed)
        start = config.insertion_offset()
        length = len(changed) - len(source)
        if length <= 0 or source[start:] != changed[start + length:]:
            raise hc.Conflict("edit_unsupported")
        return "\n".join("+ " + line for line in changed[start:start + length].splitlines())

    def plan(self, add, rid=None):
        reason = self.reason(add)
        if reason:
            raise hc.Conflict(reason)
        stamp, version, source, owner, registered = self.inspect()
        if rid is not None and rid not in (owner.get("id"), owner.get("removed_id")):
            raise hc.Conflict("receipt_conflict")
        changed = self.edit(source, self.service.entry(), add, mc.SERVER_NAME, owner)
        if changed != source and version and not version.mode & 0o222:
            raise hc.Conflict("config_readonly")
        plan = hc.Plan(uuid.uuid4().hex, self.path, stamp, version, hc._entry_digest(self.service.entry()),
                       owner.get("id"), None, self.service.clock() + 300)
        diff = self._connect_diff(source, changed) if add and changed != source else ""
        return plan, diff, registered

    def preview(self):
        diff = self.snippet()
        try:
            plan, changes, _ = self.plan(True)
        except hc.Conflict as exc:
            return _blocked(str(exc), diff)
        except (ValueError, OSError, RecursionError):
            return _blocked("config_unreadable", diff)
        self.current_plan = plan
        return {"ok": True, "can_connect": True, "plan_id": plan.id, "expires": plan.expires,
                "receipt_id": plan.owner_id, "redacted_diff": changes, "status": "preview",
                "before_digest": plan.version.digest.hex() if plan.version else None, "entry_digest": plan.entry_digest}

    def connect(self, plan_id, match_model=False):
        if match_model or self.current_plan.id != plan_id:
            return hc.failure("invalid_plan_choice")
        return hc.change(self.service, self.current_plan, add=True, adapter=self)

    def verify(self, rid):
        try:
            _, _, _, owner, present = self.inspect()
            if owner.get("id") != rid:
                raise hc.Conflict("receipt_conflict")
            return {"ok": present, "receipt_id": rid, "config_present": present, "server_lists_tools": None,
                    "host_task_passed": None, "status": "pending_human_verify" if present else "not_registered"}
        except hc.Conflict as exc:
            return hc.failure(str(exc))
        except (ValueError, OSError, RecursionError):
            return hc.failure("config_unreadable")

    def disconnect(self, rid):
        try:
            plan, _, _ = self.plan(False, rid)
            return hc.change(self.service, plan, add=False, adapter=self)
        except hc.Conflict as exc:
            return hc.failure(str(exc))
        except (ValueError, OSError, RecursionError):
            return hc.failure("config_unreadable")


class Connections:
    def __init__(self, service):
        self.service = service
        self._plans = {}
        self._lock = RLock()

    def profiles(self):
        svc = self.service
        for path in svc._hermes_candidates():
            yield Hermes(svc, "hermes", "Hermes", path)
        for client, name, path in (
            ("gemini", "Gemini CLI", svc.home / ".gemini/settings.json"),
            ("antigravity", "Antigravity", svc.home / ".gemini/config/mcp_config.json"),
            ("vscode", "VS Code", None),
            ("cursor", "Cursor", svc.cursor_path()),
            ("codex", "Codex", svc.codex_path()),
        ):
            yield ConfigProfile(svc, client, name, path)

    def targets(self):
        rows = []
        for profile in self.profiles():
            row = profile.detect()
            row["capabilities"] = ["preview"] if row["reason"] else ["preview", "connect"]
            if row["receipt_id"]:
                row["capabilities"].extend(["verify", "disconnect"])
            rows.append(row)
        return rows

    def preview(self, profile_id):
        with self._lock:
            for profile in self.profiles():
                if profile.id == profile_id:
                    result = profile.preview()
                    if result.get("can_connect"):
                        now = self.service.clock()
                        self._plans = {k: v for k, v in self._plans.items() if v[1] > now}
                        self._plans[result["plan_id"]] = (profile, result["expires"])
                    return {**result, "profile_id": profile.id, "target_label": profile.name,
                            "path": str(profile.path or "")}
        return _blocked("unknown_profile")

    def connect(self, plan_id, match_model=False):
        with self._lock:
            plan = self._plans.get(plan_id)
            if plan is None or plan[1] <= self.service.clock():
                return hc.failure("unknown_plan")
            return plan[0].connect(plan_id, match_model)

    def _records(self):
        # A receipt outlives app detection and named profiles. Resolve its path only
        # against today's server-side registry before allowing any filesystem operation.
        active = {str(p.path): p for p in self.profiles() if p.path}
        root = Path(self.service.config.data_dir)
        for folder in ("hermes-receipts", "connect2-receipts"):
            for file in sorted((root / folder).glob("*.json")):
                try:
                    record = hc._read_record(file)
                    path = record.get("binding", {}).get("path")
                    if not isinstance(path, str):
                        continue
                    profile = active.get(path)
                    if profile:
                        expected = (hc._record_path(self.service, profile.path) if isinstance(profile, Hermes)
                                    else profile.record_file)
                        if expected != file:
                            continue
                    if record.get("pending"):
                        version = None
                        inspected = profile and hc.binding(self.service, profile.path) == record["binding"]
                        if inspected:
                            version = hc._version(mc._read_config_version(profile.path)[1])
                        if inspected and version == record["before"]:
                            record = record["previous"]
                        else:
                            # Ambiguous intents remain discoverable, but ownership() refuses to edit.
                            record = record["next"] if record["next"].get("id") or (
                                inspected and version == record["after"]) else record["previous"]
                    if record:
                        yield profile, path, record, folder
                except (ValueError, OSError, TypeError, AttributeError, KeyError):
                    # Damage isolated to one receipt must not prevent undo of another.
                    continue

    def receipts(self):
        result = []
        for profile, path, record, folder in self._records():
            rid = record.get("id") or (record.get("removed_id") if record.get("guide_cleanup") else None)
            if not rid:
                continue
            client = profile.client if profile else ("hermes" if folder == "hermes-receipts" else "unknown")
            result.append({"client": client, "name": profile.name if profile else client,
                           "profile_id": profile.id if profile else _id(f"{client}/{path}"), "path": path,
                           "receipt_id": rid, "managed_key": record.get("managed_key"),
                           "entry_digest": record.get("entry_digest"), "backup_refs": record.get("backups", []),
                           "selected": False})
        return result

    def _receipt_action(self, rid, remove):
        for profile, _, record, _ in self._records():
            if record.get("id") == rid or (remove and record.get("removed_id") == rid):
                if profile is None:
                    return hc.failure("profile_changed")
                return profile.disconnect(rid) if remove else profile.verify(rid)
        return hc.failure("unknown_receipt")

    def verify(self, rid):
        return {"config_present": None, "server_lists_tools": None, "host_task_passed": None,
                **self._receipt_action(rid, False)}

    def disconnect(self, rid):
        return self._receipt_action(rid, True)


def refresh_receipt_guides(guide, tools):
    """Refresh only opted-in profiles that still own their MCP entry."""
    result = {}
    if not any((guide.state_dir / folder).is_dir() for folder in ("hermes-receipts", "connect2-receipts")):
        return result
    local = None if guide.home == Path.home() else guide.home / "AppData" / "Local"
    service = mc.ConnectService(SimpleNamespace(data_dir=guide.state_dir), home=guide.home, localappdata=local)
    connections = Connections(service)
    for profile, _, record, folder in connections._records():
        if not profile or not record.get("guides") or profile.client not in {"hermes", "antigravity", "gemini"}:
            continue
        path = profile.path
        try:
            with closing(sqlite3.connect(guide.state_dir / folder / "writer.sqlite3")) as lock:
                lock.execute("BEGIN IMMEDIATE")
                adapter = profile if isinstance(profile, ConfigProfile) else None
                if adapter and adapter.reason(False):
                    continue
                file = adapter.record_file if adapter else hc._record_path(service, path)
                if hc._read_record(file) != record:
                    continue
                stamp = hc.binding(service, path)
                if stamp != record["binding"]:
                    continue
                raw, version = mc._read_config_version(path)
                data = adapter.mapping(raw.decode()) if adapter else mc._hermes_mapping(raw.decode())
                owner = hc.ownership(service, path, stamp, version, data, adapter=adapter)
                if owner.get("id") != record["id"] or owner["managed_key"] not in data.get("mcp_servers", {}):
                    continue
                result[profile.id] = guide.profile_guides(profile.client, path, tools, add=True)
        except (ValueError, OSError, sqlite3.Error):
            result[profile.id] = {"ok": False, "error": "profile_changed"}
    return result
