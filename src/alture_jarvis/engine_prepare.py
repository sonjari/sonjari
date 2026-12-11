"""Prepare one observed tool prefix on a mode selection. No draft or conversation is replayed."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import logging
from pathlib import Path
import threading
import time
import uuid

import httpx

from . import engine_http

from .engine_bridge import MODEL, engine_request, tools_prefix_key

LOG = logging.getLogger(__name__)


def schema_digest(tool):
    # Field order is significant to the model's chat template.
    return hashlib.sha256(json.dumps(tool, ensure_ascii=False).encode()).hexdigest()


def mode_catalog(agent, mode):
    """Rebuild the same menu schemas the agent can emit from its currently enabled packs."""
    from .code_runtime import CodePackMenu, READ_ONLY_PACK_TOOLS

    tools = agent.tools
    current = tools.ollama_tools
    if not agent.packs:
        return current
    packs = agent.packs.enabled()
    if mode == "cowork":
        return current + tools.pack_bridge(packs, None).surface([])
    available = {t["function"]["name"] for t in current}
    menus = []
    for allowed in (available, available & READ_ONLY_PACK_TOOLS):
        menu = CodePackMenu(packs, allowed, "", "")
        menus.extend(tools.pack_bridge(packs, menu, late_tools=True).surface([]))
    return current + menus


class ModePreparation:
    def __init__(self, client):
        self.client = client
        self.path = Path(client.config.data_dir) / "engine_mode_tools.json"
        self.lock = threading.RLock()
        self.sequences = OrderedDict()
        self.observed_jobs = OrderedDict()
        self.catalogs = {}
        self.loaded = False
        self.intent = None
        self.timer = None

    def _load(self):
        if self.loaded:
            return
        try:
            rows = json.loads(self.path.read_text(encoding="utf8"))
            if isinstance(rows, dict):
                self.catalogs = {k: v for k, v in rows.items() if k in ("code", "cowork") and isinstance(v, dict)}
        except (OSError, ValueError):
            pass
        self.loaded = True

    def observe(self, turn, body):
        mode = turn.mode
        if mode not in ("code", "cowork") or body.get("model") != MODEL or not body.get("tools"):
            return
        with self.lock:
            job = (mode, turn.job_id)
            if job in self.observed_jobs:
                self.observed_jobs.move_to_end(job)
                return
            self._load()
            from .cold_cowork import enabled as compact_cowork
            recipe = {"schemas": [schema_digest(t) for t in body["tools"]], "think": body.get("think", True),
                      "compact_cowork": mode == "cowork" and compact_cowork(self.client.config)}
            for name in ("reasoning_effort", "preserve_thinking"):
                if name in body:
                    recipe[name] = body[name]
            self.observed_jobs[job] = None
            if len(self.observed_jobs) > 256:
                self.observed_jobs.popitem(last=False)
            if self.catalogs.get(mode) != recipe:
                self.catalogs[mode] = recipe
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    temp = self.path.with_suffix(".tmp")
                    temp.write_text(json.dumps(self.catalogs), encoding="utf8")
                    temp.replace(self.path)
                except OSError:
                    LOG.debug("Mode prefix observation could not be saved")

    def submit(self, mode, client_id, sequence, generation, is_current, catalog):
        with self.lock:
            current = self.intent
            if sequence <= self.sequences.get(client_id, -1):
                if (current and (client_id, sequence, mode, generation) == current["identity"]
                        and is_current()):
                    if current["state"] == "ready" and not self._resident(current):
                        current["state"] = "evicted"
                    return current["state"]
                return "stale_selection"
            self.sequences[client_id] = sequence
            self.sequences.move_to_end(client_id)
            if len(self.sequences) > 64:
                self.sequences.popitem(last=False)
            if self.timer:
                self.timer.cancel()
            ticket = uuid.uuid4().hex
            if current and current["bridge"] is not generation:
                current["bridge"].set_mode_ticket("")
            generation.set_mode_ticket(ticket)
            intent = {"identity": (client_id, sequence, mode, generation), "bridge": generation,
                      "ticket": ticket, "state": "queued", "prefix": ""}
            self.intent = intent
            self.timer = threading.Timer(0.12, self._run, args=(intent, is_current, catalog))
            self.timer.daemon = True
            self.timer.start()
            return "queued"

    @staticmethod
    def _resident(intent):
        bridge = intent["bridge"]
        with bridge.condition:
            return (bool(intent["prefix"]) and bridge.mode_ticket == intent["ticket"]
                    and time.monotonic() < bridge.mode_deadline and any(
                        s.warm and not s.busy and s.tools_prefix == intent["prefix"] for s in bridge.slots[:-1]))

    def foreground_submitted(self):
        with self.lock:
            intent = self.intent
            if not intent or intent["state"] not in ("queued", "preparing"):
                return False
            bridge = intent["bridge"]
            with bridge.condition:
                if bridge.mode_ticket != intent["ticket"] or self._resident(intent):
                    return False
                intent["state"] = "foreground_submitted"
                bridge.set_mode_ticket("")
                return True

    def _run(self, intent, is_current, catalog):
        mode = intent["identity"][2]
        bridge = intent["bridge"]
        started = time.monotonic()
        state = "stale_selection"
        try:
            with self.lock:
                if intent["state"] == "foreground_submitted":
                    state = "foreground_submitted"
                    return
                if intent is not self.intent or not is_current():
                    return
                self._load()
                recipe = self.catalogs.get(mode)
                intent["state"] = "preparing"
            if not recipe or not recipe.get("schemas"):
                state = "no_observation"
                return
            if self.client.background_held():
                state = "foreground_busy"
                return
            if len(bridge.slots) < 3:
                state = "single_large_slot"
                return
            current = catalog() or []
            allowed = {schema_digest(tool): tool for tool in current}
            from .cold_cowork import enabled as compact_cowork
            from .tool_roster import _compact_tool_descriptions

            if mode == "cowork" and recipe.get("compact_cowork", False) != compact_cowork(self.client.config):
                state = "catalog_changed"
                return
            # One turn may mix compact descriptions and the full help for specifically requested tools.
            compact = _compact_tool_descriptions(current)
            allowed.update((schema_digest(tool), tool) for tool in compact)
            if mode == "code":
                # The code entry point compacts the permitted registry before model submission.
                from .code_runtime import qwen_code_tools

                names = {tool["function"]["name"] for tool in current}
                for records in (current, compact):
                    allowed.update((schema_digest(tool), tool) for tool in qwen_code_tools(records, names))
            if any(k not in allowed for k in recipe["schemas"]):
                state = "catalog_changed"
                return
            body = {k: v for k, v in recipe.items() if k in ("think", "reasoning_effort", "preserve_thinking")}
            body.update(model=MODEL, tools=[allowed[k] for k in recipe["schemas"]],
                        messages=[{"role": "system", "content": ""}, {"role": "user", "content": "."}],
                        options={"num_predict": 1, "num_ctx": bridge.context}, stream=False)
            prefix = tools_prefix_key(engine_request(body))
            intent["prefix"] = prefix
            if not is_current():
                return
            headers = {"X-Sonjari-Prime": "1", "X-Sonjari-Mode-Prepare": intent["ticket"]}
            from .ollama import shared_verify

            with engine_http.client(self.client.config.ollama_base_url, verify=shared_verify(), timeout=httpx.Timeout(300, connect=3)) as http:
                result = http.post(f"{self.client.config.ollama_base_url}/api/chat", headers=headers, json=body)
                result.raise_for_status()
                payload = result.json()
            if is_current() and self._resident(intent):
                state = "ready"
            else:
                state = payload.get("reason") or "evicted"
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, httpx.HTTPError):
            state = "prepare_failed"
        finally:
            if state != "ready":
                bridge.forget_mode_ticket(intent["ticket"])
            with self.lock:
                if intent["state"] == "foreground_submitted":
                    state = "foreground_submitted"
                if intent is self.intent:
                    intent["state"] = state
            self.client._record_front_prime({"reason": "mode_selected", "mode": mode,
                                            "client_id": intent["identity"][0],
                                            "sequence": intent["identity"][1], "state": state, "ok": state == "ready",
                                            "front_key": intent["prefix"], "ticket": intent["ticket"],
                                            "total_ms": round((time.monotonic() - started) * 1000, 1)})
