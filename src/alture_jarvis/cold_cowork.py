"""Shorter first prompts on the local engine. Dispatch permissions stay with the agent."""

from __future__ import annotations

from collections import OrderedDict
import json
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


#: 12-10: 판마다 첫 걸음에 만든 도구 목록 글을 판 끝까지 그대로 쓴다. Qwen 틀은 도구 목록을 지시문 앞에 그려서, 판 도중
#:   목록 글이 한 글자라도 바뀌면 대화 전체를 처음부터 다시 읽는다. 예전엔 한 걸음이라도 실패하면 모든 도구를 긴 설명으로
#:   바꾸고, 걸음마다 막힌 도구를 빼서 목록이 바뀌었다 — 12-09 운영 판에서 도구 수는 같은데 설명만 바뀐 걸음이
#:   49,183토큰 20초 · 39,360토큰 15초 · 26,848토큰 14초를 처음부터 다시 읽었다. 긴 설명은 실패한 도구 결과 끝에 한 번 붙인다
#:   (`failure_help` · 뒤에 이어 붙이기라 앞부분은 그대로). 막힌 도구는 목록에 남아도 실행 단계가 거절한다.
_JOBS: "OrderedDict[str, dict]" = OrderedDict()
_KEEP_JOBS = 8


def cowork_surface(config, tools, *, role, planned, requested, route_denied, steps, job_id=None):
    """Keep the same prompt surface for the whole job; full help for a failed tool goes after its result."""
    if role != "chat" or not tools or not enabled(config):
        return tools
    names = tuple(t["function"]["name"] for t in tools)
    fixed = _JOBS.get(job_id) if job_id else None
    if fixed is not None and fixed["names"] == names:
        return fixed["surface"]
    if job_id is None and any(s.get("ok") is False for s in steps):
        return tools
    allowed = [t for t in tools if t["function"]["name"] not in route_denied] if route_denied else tools
    if not allowed:
        return tools
    full_help = set(planned) | set(requested)
    surface = [original if original["function"]["name"] in full_help else shorter
               for original, shorter in zip(allowed, _compact_tool_descriptions(allowed))]
    if job_id:
        _JOBS[job_id] = {"names": names, "surface": surface, "helped": set(),
                         "full": {t["function"]["name"]: t for t in tools},
                         "short": {t["function"]["name"]: t for t in surface}}
        _JOBS.move_to_end(job_id)
        while len(_JOBS) > _KEEP_JOBS:
            _JOBS.popitem(last=False)
    return surface


def failure_help(job_id, name) -> str:
    """실패한 도구 결과 끝에 붙일 그 도구의 긴 설명 — 짧게 보낸 도구만 · 판마다 한 번. 없으면 빈 글."""
    fixed = _JOBS.get(job_id) if job_id else None
    if fixed is None or name in fixed["helped"]:
        return ""
    full, short = fixed["full"].get(name), fixed["short"].get(name)
    if full is None or short is None or full == short:
        return ""
    fixed["helped"].add(name)
    return "\n\n[이 도구의 전체 설명]\n" + json.dumps(full.get("function") or full, ensure_ascii=False)
