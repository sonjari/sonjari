"""구간 목차로 받은 페이지의 「아직 안 읽은 구간」 (2026-12-08).

`result_budget.page_map` 이 긴 페이지를 「한도만큼의 본문 + 남은 구간 목차」로 넘긴다. 그 걸음 기록(`page_sections`)에 목차를 남기고,
뒤 걸음에서 그 주소를 `local_read_text_file` 로 읽었는지로 「안 읽은 구간」을 가른다(결정론 — 모델에게 묻지 않는다).
PC 판 05cc038e: 남은 3구간을 안 읽고 문서를 썼다. 쓰기 앞에서 한 번 짚고(`agent`), 차례 문은 남은 구간 읽기를 막지 않는다.
"""
from __future__ import annotations

import json
from contextvars import ContextVar
from typing import Any, Callable

#: 이 판의 「구간 고르기」 손(하이브리드 · 12-08). 런타임이 **공개 웹 일이고 스위치가 켜졌을 때만** 판 동안 넣는다(`runtime`).
#: 받는 것: [(번호, 첫 줄, 앞 200자)] → 돌려주는 것: 번호 목록 또는 None. 비어 있으면 이 PC 가 혼자 고른다.
SECTION_PICKER: ContextVar[Callable[[list[tuple[int, str, str]]], list[int] | None] | None] = ContextVar(
    "section_picker", default=None)

def section_picker_for(tool_name: str, url: str):
    """이 걸음 결과에 「구간 고르기」 손을 쓸지 — 페이지 읽기 도구이고 **공개로 보이는 주소일 때만** (12-10 아스트라 검토).

    고르기는 무료 클라우드에 구간 첫 줄 · 앞 200자를 보낸다. 예전엔 공개 검사 없이 모든 페이지 읽기에 걸려, 스위치를 켜면
    로그인 화면 글이 나갈 수 있었다. 주소로 모르면(사내 · 로그인 · 마이페이지 꼴 · 주소 없음) 보내지 않는다(`public_page` 보수 쪽).
    """
    from .external_search import public_page
    from .result_budget import PAGE_TEXT_TOOLS

    picker = SECTION_PICKER.get()
    if picker is None or tool_name not in PAGE_TEXT_TOOLS or not public_page(url):
        return None
    return picker


#: 안내에 늘어놓는 구간 수(페이지마다). 넘으면 「외 N구간」.
_NOTE_SECTIONS = 6
_READ_TOOL = "local_read_text_file"


def sections_from_content(content: str) -> list[dict[str, Any]]:
    """모델에 넘긴 글에서 목차를 꺼낸다(구간 목차가 아니면 빈 목록)."""
    if not content.startswith("{") or '"sections"' not in content:
        return []
    try:
        result = json.loads(content).get("result") or {}
    except (ValueError, AttributeError):
        return []
    sections = result.get("sections") if isinstance(result, dict) else None
    if not isinstance(sections, list):
        return []
    return [{"n": item.get("n"), "first": str(item.get("first") or "")[:60], "read": str(item.get("read") or ""),
             "max_chars": item.get("max_chars")}
            for item in sections if isinstance(item, dict) and str(item.get("read") or "").startswith("result://")]


def _paths(arguments: Any) -> list[str]:
    if not isinstance(arguments, dict):
        return []
    out = [str(arguments.get("path") or "")]
    paths = arguments.get("paths")
    if isinstance(paths, list):
        out += [str(item.get("path") if isinstance(item, dict) else item) for item in paths]
    return [item for item in out if item.startswith("result://")]


def _read_refs(steps: list[dict[str, Any]]) -> set[str]:
    return {path for step in steps if step.get("tool") == _READ_TOOL and step.get("ok")
            for path in _paths(step.get("arguments"))}


def unread_page_sections(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """목차로 받은 페이지마다 아직 안 읽은 구간. [{"url", "title", "sections": [...]}]"""
    read = _read_refs(steps)
    out: list[dict[str, Any]] = []
    for step in steps:
        sections = step.get("page_sections")
        if not isinstance(sections, list) or not sections:
            continue
        left = [item for item in sections if item.get("read") not in read]
        if left:
            evidence = step.get("evidence") if isinstance(step.get("evidence"), dict) else {}
            out.append({"url": str(evidence.get("url") or ""), "title": str(evidence.get("title") or "")[:60],
                        "sections": left})
    return out


def reads_page_section(name: str, arguments: Any, steps: list[dict[str, Any]]) -> bool:
    """목차에 있는 구간 주소를 읽는 걸음인가 — 찾아 놓고 못 읽은 것을 마저 읽는 일이다."""
    if name != _READ_TOOL:
        return False
    wanted = set(_paths(arguments))
    if not wanted:
        return False
    listed = {item.get("read") for step in steps for item in (step.get("page_sections") or [])
              if isinstance(item, dict)}
    return bool(wanted) and wanted <= listed


def page_sections_note(unread: list[dict[str, Any]]) -> str:
    lines = ["[도구가 보낸 안내] 권한이나 정책 거절이 아니다 — 쓰기 전에 한 번만 짚는다. 긴 페이지를 구간 목차로 받았는데 "
             "아래 구간은 아직 안 읽었다. 이 일에 필요한 구간이 있으면 local_read_text_file(path=read, max_chars=max_chars) 로 "
             "읽고 나서 써라. 필요 없다고 보면 같은 쓰기를 그대로 다시 불러라 — 다시는 막지 않는다."]
    for page in unread:
        sections = page["sections"]
        head = page["title"] or page["url"] or "페이지"
        lines.append(f"- {head}: " + " · ".join(
            f"{item.get('n')}번 「{item.get('first')}」 read={item.get('read')} max_chars={item.get('max_chars')}"
            for item in sections[:_NOTE_SECTIONS]) + (f" 외 {len(sections) - _NOTE_SECTIONS}구간" if len(sections) > _NOTE_SECTIONS else ""))
    return "\n".join(lines)
