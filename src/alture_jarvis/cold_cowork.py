"""Shorter first prompts on the local engine. Dispatch permissions stay with the agent."""

from __future__ import annotations

from pathlib import Path

from .config import setting
from .engine_bridge import private_engine
from .tool_roster import _compact_tool_descriptions


def enabled(config) -> bool:
    if not private_engine(config):
        return False
    override = setting("JARVIS_ENGINE_COMPACT_COWORK", "").strip()
    if override:
        return override == "1"
    data = getattr(config, "data_dir", None)
    return bool(data) and (Path(data) / "engine_compact_cowork.enabled").is_file()


def cowork_surface(config, tools, *, role, planned, requested, route_denied, steps):
    """Keep the same prompt surface across successful steps and recover full help after an error."""
    if role != "chat" or not tools or not enabled(config) or any(s.get("ok") is False for s in steps):
        return tools
    allowed = [t for t in tools if t["function"]["name"] not in route_denied] if route_denied else tools
    if not allowed:
        return tools
    full_help = set(planned) | set(requested)
    return [original if original["function"]["name"] in full_help else shorter
            for original, shorter in zip(allowed, _compact_tool_descriptions(allowed))]
