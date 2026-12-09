"""출력 한도에 걸려 **인자가 잘린 도구 호출**을 알아보고, 실행 대신 돌려줄 정확한 까닭을 만든다 (2026-11-09 · 하네스 후보 20).

맥 손자리(Strata 다리)에게 「유튜브 자막 전체(약 2.2만 자)를 md 로 저장」을 두 번 맡겼고 두 번 다 파일이 안 생겼다(job 9391c6fc ·
1f75fb4a). 모델이 긴 본문을 `local_write_document` 인자에 담다 한 번 쓰기 한도(`ollama_max_predict` 8,192토큰)에서 끊겼다 —
판 기록의 content_cuts 에 `length_limit · had_tool_call · tokens 8192` 가 판마다 2~3번. 다리(`scripts/strata_bridge.py` `_arguments`)는
반쪽 JSON 을 `{}` 로 바꾸고, 하네스는 그 `{}` 를 그대로 실행해 `path_required — 어디에 쓸지(path)가 없다` 를 돌려줬다.
**틀린 까닭**이다: 모델은 path 를 줬고, 길어서 잘렸다. 모델은 같은 긴 호출을 되풀이하다 partial 로 끝났다.

판정은 좁게 한다(헛걸림이 path_required 보다 나쁘면 안 된다):
  - 그 응답이 출력 한도에서 끊겼다(`done_reason == "length"` — Ollama 도 다리도 이 값을 준다).
  - 그 호출이 응답의 **마지막** 호출이다 — 끊긴 것은 마지막에 쓰던 것뿐이다.
  - 그 도구에 필수 인자가 있는데 빠졌거나, 인자 글이 JSON 으로 안 읽힌다. 필수 인자가 없는 도구(`browser_snapshot`)는 `{}` 가 정상이다.
"""
from __future__ import annotations

import json
import re
from typing import Any

#: 판 기록 · 되풀이 판정이 가르는 낱말.
TRUNCATED_ERROR = "tool_arguments_truncated"

#: 나눠 쓸 수 있는 도구와 그 본문 칸 — 여기 있는 도구는 `append: true` 로 이어 쓴다.
_APPENDABLE = {"local_write_file": "content", "local_write_document": "text"}


def _required(name: str, tool_defs: list[dict[str, Any]] | None) -> list[str]:
    for tool in tool_defs or []:
        function = tool.get("function") or {}
        if str(function.get("name") or "") == name:
            return [str(item) for item in (function.get("parameters") or {}).get("required") or []]
    return []


def truncated_tool_call(
    message: dict[str, Any], call: dict[str, Any], calls: list[dict[str, Any]], tool_defs: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """이 호출의 인자가 출력 한도에 잘렸으면 그 사실(도구 · 빠진 칸 · 한도), 아니면 None."""
    metrics = message.get("_metrics") or {}
    if str(metrics.get("done_reason") or "") != "length" or not calls or call is not calls[-1]:
        return None
    function = call.get("function") or {}
    name = str(function.get("name") or "")
    required = _required(name, tool_defs)
    if not required:
        return None
    raw = function.get("arguments")
    # 다리(`scripts/strata_bridge.py`)는 못 읽은 반쪽 JSON 을 `{}` 로 바꾸고 원문을 `arguments_raw` 에 따로 싣는다(12-08).
    raw_text = function.get("arguments_raw") if isinstance(function.get("arguments_raw"), str) else (
        raw if isinstance(raw, str) else "")
    unreadable = False
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except ValueError:
            unreadable, raw = True, {}
    arguments = raw if isinstance(raw, dict) else {}
    missing = [key for key in required if arguments.get(key) in (None, "")]
    if not missing and not unreadable:
        return None
    return {
        "tool": name,
        "missing": missing,
        "unreadable_json": unreadable,
        "limit_tokens": int(metrics.get("eval_count") or 0),
        "raw": raw_text,
    }


#: 건진 본문이 이보다 짧으면 살리지 않는다 — 몇 줄짜리를 써 두면 「이어 쓰기」가 오히려 헷갈린다.
SALVAGE_MIN_CHARS = 400
_TEXT_SUFFIXES = frozenset({"md", "markdown", "txt", "csv", "tsv", "html", "htm", "json", "log", "py", "js", "ts", "css"})
_JSON_STRING = r'"((?:[^"\\]|\\.)*)'


def _json_text(raw: str, key: str, *, closed: bool) -> str | None:
    """반쪽 JSON 글에서 `"key": "…"` 의 값을 꺼낸다. closed=False 면 끝따옴표 없이 잘린 값도 받는다."""
    match = re.search(rf'"{key}"\s*:\s*' + _JSON_STRING + ('"' if closed else ""), raw)
    if not match:
        return None
    body = match.group(1)
    # 잘린 자리에 걸친 탈출 글자(외톨이 \ · 덜 끝난 \uXXXX)는 버린다.
    body = re.sub(r"\\u[0-9a-fA-F]{0,3}$", "", body)
    if (len(body) - len(body.rstrip("\\"))) % 2:
        body = body[:-1]
    try:
        return json.loads('"' + body + '"')
    except ValueError:
        return None


def salvage_arguments(name: str, raw: Any) -> dict[str, Any] | None:
    """출력 한도에 잘린 쓰기 호출의 원문에서 **어디에(path) · 무엇을(본문 앞부분)** 건진다 (2026-12-08).

    끔 판 4181a403: 문서 전체를 호출 하나에 쓰다 8,192토큰(147초)에서 잘렸고, 다리가 반쪽 JSON 을 `{}` 로 바꿔 그 글을 통째로 버렸다.
    건지면 그 앞부분을 실제로 쓰고 「여기서부터 이어 써라」를 돌려준다. 마지막 줄은 반쯤 잘렸을 수 있어 마지막 줄바꿈까지만 쓴다.
    """
    return _salvage(name, raw)[0]


def salvage_decline_reason(name: str, raw: Any) -> str:
    """건지기를 거절한 까닭 한 낱말(건졌으면 ""). 운영 판에서만 안 건져진 일(12-08 a820601e 12걸음)을 다음엔 기록으로 가른다."""
    return _salvage(name, raw)[1]


def _salvage(name: str, raw: Any) -> tuple[dict[str, Any] | None, str]:
    field = _APPENDABLE.get(name)
    if not field:
        return None, "tool_not_appendable"
    if not isinstance(raw, str) or not raw.strip():
        return None, "no_raw"
    path = _json_text(raw, "path", closed=True)
    if not path:
        return None, "no_path"
    text = _json_text(raw, field, closed=False)
    if not text:
        return None, f"no_{field}"
    # 이어 붙이기는 글자 파일만 된다(워드 · 한글 등은 `append_text_only` 로 막힌다) — 건져 놓고 이어 쓰기가 막히면 더 헷갈린다.
    fmt = (_json_text(raw, "format", closed=True) or "").lower().lstrip(".")
    suffix = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] else ""
    if (fmt or suffix) not in _TEXT_SUFFIXES:
        return None, f"not_text_format:{fmt or suffix or '-'}"
    cut = text.rfind("\n")
    if cut >= len(text) // 2:
        text = text[: cut + 1]
    if len(text) < SALVAGE_MIN_CHARS:
        return None, "too_short"
    out: dict[str, Any] = {"path": path, field: text}
    if re.search(r'"append"\s*:\s*true', raw):
        out["append"] = True
    return out, ""


def salvage_note(salvaged: dict[str, Any], name: str) -> str:
    field = _APPENDABLE.get(name, "text")
    tail = str(salvaged.get(field) or "").rstrip()[-160:]
    return (
        f"[도구가 보낸 안내] 네 응답이 출력 한도에 닿아 `{name}` 의 인자가 잘렸다. 잘린 앞부분({len(str(salvaged.get(field) or '')):,}자)은 "
        f"`{salvaged['path']}` 에 써 두었다(버리지 않았다). 이미 쓴 끝부분: «{tail}». 그 다음부터 같은 path 에 `append: true` 로 "
        "이어 붙여라 — 이미 쓴 부분을 다시 넣지 마라. 한 번에 약 3,000자 이하로 나눠 붙여라."
    )


def truncated_observation(found: dict[str, Any]) -> dict[str, Any]:
    """실행하지 않고 모델에게 돌려줄 결과 — 무엇이 왜 안 됐고 어떻게 하면 되는지."""
    name = found["tool"]
    limit = int(found.get("limit_tokens") or 0)
    # 한국어는 대체로 한 글자가 한 토큰 안팎이다. 생각 · 인자 뼈대 몫을 빼고 한도의 3/8 을 한 번 분량으로 권한다.
    chunk = max(1000, limit * 3 // 8) if limit else 3000
    limit_text = f"{limit}토큰" if limit else "한 번에 쓸 수 있는 길이"
    head = (
        f"[도구가 보낸 안내] 실행하지 않았다. 네 응답이 출력 한도({limit_text})에 닿아 `{name}` 의 인자가 중간에 잘렸다"
        + (f" — 도착한 인자에 {', '.join(found['missing'])} 가 없는 것은 빠뜨려서가 아니라 잘려서다." if found.get("missing") else ".")
        + " 같은 긴 내용을 한 번에 다시 보내면 또 잘린다. "
    )
    field = _APPENDABLE.get(name)
    if field:
        how = (
            f"나눠 써라: ① `{name}` 에 path 와 {field} 의 앞부분(한 번에 약 {chunk:,}자 이하)만 넣어 먼저 쓴다 "
            f"② 나머지는 **같은 path** 에 `append: true` 를 붙여 같은 크기로 여러 번 이어 붙인다. "
            "이어 붙인 결과에 이미 쓴 부분을 다시 넣지 마라."
        )
    else:
        how = f"인자를 짧게 줄이거나, 일을 여러 번의 호출로 나눠라(한 번에 약 {chunk:,}자 이하)."
    return {
        "ok": False,
        "tool": name,
        "error": TRUNCATED_ERROR,
        "output_limit_tokens": limit,
        "missing_arguments": list(found.get("missing") or []),
        "instruction": head + how,
    }
