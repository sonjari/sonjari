"""Ollama 흉내 다리 — 손자리가 Strata 를 부르게 한다 (2026-11-07). 12-09 부터 패키지 안에 둔다: 제품 엔진(`engine_bridge.codec`)이 이 변환 코드를 쓴다. 개발 PC 의 Strata 는 `scripts/strata_bridge.py` 껍데기로 띄운다.

## 왜 다리인가

손자리의 모델 부르기(`ollama.py`, 2,474줄)는 Ollama 전용이고 손님 판도 같은 코드를 쓴다. Strata 는 OpenAI ·
Anthropic 방식만 받는다(`/api/chat` 없음, Strata serve/server.py 확인). 본체를 고치면 손님 판이 흔들리니,
Ollama 주소처럼 답하는 작은 다리를 따로 두고 `JARVIS_OLLAMA_BASE_URL` 만 여기로 돌린다.

    손자리 ──/api/chat (Ollama 말)──▶ 다리 :11436 ──/v1/chat/completions (OpenAI 말)──▶ Strata :8097

## 흉내 내는 것 · 안 하는 것

- 한다: `/api/chat`(흘려 받기 포함 · 도구 · 그림 · 생각 켜고 끄기) · `/api/generate`(데우기) · `/api/tags` ·
  `/api/ps` · `/api/show` · `/api/version` · `GET/HEAD /`.
- 안 한다: `/api/pull` · `/api/delete` · `/api/create` — 400 으로 분명히 거절한다(조용히 성공한 척 안 함).
- `/api/ps` 의 size_vram = size 는 **흉내**다. Strata 는 experts 를 RAM 에 두지만, 손자리의 「CPU 로 넘쳤다」
  경고는 Ollama 러너를 보고 만든 것이라 여기 대면 헛경고가 난다. 실제 자리는 Strata 엔진 기록이 말한다.

실행: `python strata_bridge.py [--port 11436] [--upstream http://127.0.0.1:8097]` (표준 라이브러리만 씀).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterable, Iterator

#: 손자리 쪽에 보이는 이름. `qwen3.8` 을 넣어 두면 손자리의 Qwen3.8 계열 판단(생각 다루기)이 그대로 걸린다.
MODEL_NAME = "strata/qwen3.8-flash-next-swift"
#: Strata 가 스스로 부르는 이름(`/v1/models`).
UPSTREAM_MODEL = "swift-1.5-iq3_xxs"
#: 지금 Strata 가 올려 둔 모델 이름 — 다리가 /v1/models 에서 읽어 바꾼다(11-08: 2비트판으로 바꿔도 다리를 안 고치게).
CURRENT_UPSTREAM = [UPSTREAM_MODEL]
#: 위 모델이 그림을 읽는가 — /v1/models 의 `architecture.input_modalities` 로 읽는다. 모르면 None(예전처럼 「읽는다」로 알림).
#: ★11-10: 노트북 글자 전용 4B(그림 부속 없음)에도 「vision」을 알려, 손자리가 페이지 그림을 보내고 조각마다
#:   `image input is not supported`(500)를 받았다 — 견주기 두 모델 모두 1,473번. 손자리 ollama.py reads_pictures 가 경고한 그대로.
UPSTREAM_SEES: list[bool | None] = [None]
#: 판마다 모델 파일 크기(디스크에서 센 두 조각 합). 손자리는 이 값을 비율 계산에 쓴다.
#: ★11-08 바로잡음: 전에는 39.8GB 하나로 박혀 있었다 — 3비트판 첫 조각 크기였고 실제 합은 76.0GB.
#:   판 이름도 「IQ3_XXS」로 박혀 있어 2비트로 바꾼 뒤에도 손자리에 3비트로 보였다. 이제 떠 있는 모델 이름에서 읽는다.
MODEL_SIZES = {"iq3_xxs": 75_966_073_120, "iq2_xs": 68_152_167_168}
MODEL_SIZE = MODEL_SIZES["iq3_xxs"]


def current_quant() -> str:
    """떠 있는 Strata 모델 이름(`swift-1.5-iq2_xs`)의 끝 판 이름. 모르면 빈 글자."""
    name = str(CURRENT_UPSTREAM[0]).lower()
    return next((q for q in MODEL_SIZES if name.endswith(q)), "")


def current_size() -> int:
    return MODEL_SIZES.get(current_quant(), MODEL_SIZE)
DEFAULT_CONTEXT = 65536
#: 손자리에 알리는 창 크기의 상한(0 이면 그대로). ★11-10: 노트북 4B(32K)가 실제로 받는 맥락 — 작은 창이면 손자리가 도구를
#:   「찾아서 읽고 파일로」 묶음으로 줄이고 지침도 줄인다(`config.tool_surface_compact_max_ctx` 4만) — 으로 Strata 재료를 모으려고.
#:   손자리는 창을 /api/ps 의 context_length 에서 읽는다(`ollama._resident_context`).
REPORT_CTX = [0]
#: 학습 재료 기록 폴더(`--log-dir`). 비어 있으면 아무것도 남기지 않는다.
LOG_DIR = [""]
_LOG_LOCK = threading.Lock()
OLLAMA_VERSION = "0.40.10"

_IMAGE_KINDS = (("iVBOR", "image/png"), ("/9j/", "image/jpeg"), ("R0lG", "image/gif"), ("UklG", "image/webp"))


def image_url(b64: str) -> str:
    """Ollama 의 맨 base64 그림을 OpenAI 의 data: 주소로. 종류는 앞 글자로 가른다(모르면 png)."""
    if b64.startswith("data:"):
        return b64
    kind = next((mime for head, mime in _IMAGE_KINDS if b64.startswith(head)), "image/png")
    return f"data:{kind};base64,{b64}"


def to_openai_messages(messages: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ollama 대화 → OpenAI 대화.

    OpenAI 는 도구 결과마다 `tool_call_id` 가 있어야 하는데 Ollama 에는 없다. 도우미가 부른 순서대로 번호를 주고,
    뒤따르는 도구 결과에 그 번호를 차례로 붙인다. 짝이 없는 도구 결과(번호가 바닥난 것)는 사람 말로 바꿔 넣는다 —
    짝 없는 tool 메시지는 엔진이 거절한다.
    """
    out: list[dict[str, Any]] = []
    pending: list[str] = []
    turn = 0
    # 12-10: OpenAI 말에서 그림은 사용자 말에만 실린다. 도구 결과 · 도우미 · 시스템 말에 붙은 그림은 예전엔 말없이 떨어졌다
    #   (Ollama 는 받는다) — 모아 뒀다가 도구 결과 묶음이 끝난 뒤 사용자 말 하나로 싣는다(묶음 중간에 끼우면 짝이 깨진다).
    carried: list[str] = []

    def flush_carried() -> None:
        if carried:
            out.append({"role": "user", "content": [{"type": "text", "text": "[앞 결과의 그림]"}]
                        + [{"type": "image_url", "image_url": {"url": image_url(b)}} for b in carried]})
            carried.clear()

    for message in messages:
        role = str(message.get("role") or "user")
        content = message.get("content")
        text = content if isinstance(content, str) else ("" if content is None else json.dumps(content, ensure_ascii=False))
        if role != "user":
            extra = [str(b) for b in message.get("images") or [] if b]
        else:
            extra = []
        if role != "tool":
            flush_carried()
        carried.extend(extra)
        if role == "assistant":
            turn += 1
            item: dict[str, Any] = {"role": "assistant", "content": text}
            calls = []
            for index, call in enumerate(message.get("tool_calls") or []):
                fn = (call or {}).get("function") or {}
                args = fn.get("arguments")
                call_id = str((call or {}).get("id") or f"call_{turn}_{index}")
                calls.append({"id": call_id, "type": "function", "function": {
                    "name": str(fn.get("name") or ""),
                    "arguments": args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)}})
            if calls:
                item["tool_calls"] = calls
                pending = [c["id"] for c in calls]
            out.append(item)
            continue
        if role == "tool":
            if pending:
                out.append({"role": "tool", "tool_call_id": pending.pop(0), "content": text})
            else:
                name = message.get("tool_name") or message.get("name") or "tool"
                out.append({"role": "user", "content": f"[{name} 결과]\n{text}"})
            continue
        pending = []
        images = [str(b) for b in message.get("images") or [] if b]
        if images and role == "user":
            parts: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
            parts += [{"type": "image_url", "image_url": {"url": image_url(b)}} for b in images]
            out.append({"role": role, "content": parts})
        else:
            out.append({"role": role if role in ("system", "user") else "user", "content": text})
    flush_carried()
    return out


def to_openai_request(body: dict[str, Any], *, stream: bool) -> dict[str, Any]:
    """Ollama `/api/chat` 몸 → Strata `/v1/chat/completions` 몸."""
    request: dict[str, Any] = {"model": CURRENT_UPSTREAM[0], "messages": to_openai_messages(body.get("messages") or []),
                               "stream": stream}
    if stream:
        request["stream_options"] = {"include_usage": True}
    if body.get("tools"):
        request["tools"] = body["tools"]
    options = body.get("options") or {}
    if int(options.get("num_predict") or 0) > 0:
        request["max_tokens"] = int(options["num_predict"])
    for key in ("temperature", "top_p", "top_k", "seed", "repeat_penalty", "min_p", "presence_penalty", "frequency_penalty"):
        if options.get(key) is not None:
            request[key] = options[key]
    if options.get("stop"):
        request["stop"] = options["stop"]
    think = body.get("think")
    if think is False:
        request["chat_template_kwargs"] = {"enable_thinking": False}
    elif isinstance(think, str) and think.lower() in ("low", "medium", "high"):
        request["reasoning_effort"] = think.lower()
    fmt = body.get("format")
    if fmt == "json":
        request["response_format"] = {"type": "json_object"}
    elif isinstance(fmt, dict):
        request["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": fmt}}
    return request


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _function(name: str, raw: Any) -> dict[str, Any]:
    """도구 호출 한 덩어리. 인자 글을 JSON 으로 못 읽으면 `{}` 와 함께 **원문을 `arguments_raw` 에** 싣는다(12-08).

    출력 한도에 잘린 문서 쓰기가 반쪽 JSON 으로 오면, 예전엔 원문을 버려 그 글(8,192토큰 · 147초어치)이 사라졌다.
    하네스(`truncated_call.salvage_arguments`)가 원문에서 path 와 본문 앞부분을 건져 실제로 쓴다.
    """
    function: dict[str, Any] = {"name": name, "arguments": _arguments(raw)}
    if isinstance(raw, str) and raw.strip() and not function["arguments"]:
        try:
            json.loads(raw)
        except ValueError:
            function["arguments_raw"] = raw
    return function


def _stats(usage: dict[str, Any] | None, timings: dict[str, Any] | None, started: float) -> dict[str, Any]:
    usage, timings = usage or {}, timings or {}
    return {
        "total_duration": int((time.time() - started) * 1e9),
        "load_duration": 0,
        "prompt_eval_count": int(usage.get("prompt_tokens") or timings.get("prompt_n") or 0),
        "prompt_eval_duration": int(float(timings.get("prompt_ms") or 0) * 1e6),
        "eval_count": int(usage.get("completion_tokens") or timings.get("predicted_n") or 0),
        "eval_duration": int(float(timings.get("predicted_ms") or 0) * 1e6),
    }


def _done_reason(finish: Any) -> str:
    return "length" if finish == "length" else "stop"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def from_openai_response(data: dict[str, Any], *, model: str, started: float) -> dict[str, Any]:
    """흘려 받지 않은 OpenAI 답 → Ollama 답 한 덩어리."""
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    out_message: dict[str, Any] = {"role": "assistant", "content": message.get("content") or ""}
    if message.get("reasoning_content"):
        out_message["thinking"] = message["reasoning_content"]
    calls = [{"function": _function((c.get("function") or {}).get("name") or "",
                                    (c.get("function") or {}).get("arguments"))}
             for c in message.get("tool_calls") or []]
    if calls:
        out_message["tool_calls"] = calls
    return {"model": model, "created_at": _now(), "message": out_message, "done": True,
            "done_reason": _done_reason(choice.get("finish_reason")),
            **_stats(data.get("usage"), data.get("timings"), started)}


def from_openai_stream(lines: Iterable[str], *, model: str, started: float) -> Iterator[dict[str, Any]]:
    """OpenAI 흘려 받기(SSE 줄들) → Ollama 흘려 받기 덩어리들.

    도구 부르기는 조각(인자 글이 여러 번에 나뉘어 옴)으로 오므로 모았다가, 끝 덩어리 바로 앞에 한 번에 낸다 —
    Ollama 도 도구 부르기를 완성된 덩어리로 준다.
    """
    calls: dict[int, dict[str, str]] = {}
    finish: Any = None
    usage: dict[str, Any] | None = None
    timings: dict[str, Any] | None = None
    progress_at = 0.0
    for raw in lines:
        line = raw.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        try:
            data = json.loads(payload)
        except ValueError:
            continue
        usage = data.get("usage") or usage
        timings = data.get("timings") or timings
        for choice in data.get("choices") or []:
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            for part in delta.get("tool_calls") or []:
                slot = calls.setdefault(int(part.get("index") or 0), {"name": "", "arguments": ""})
                fn = part.get("function") or {}
                slot["name"] += fn.get("name") or ""
                slot["arguments"] += fn.get("arguments") or ""
            text, thinking = delta.get("content") or "", delta.get("reasoning_content") or ""
            if text or thinking:
                message: dict[str, Any] = {"role": "assistant", "content": text}
                if thinking:
                    message["thinking"] = thinking
                yield {"model": model, "created_at": _now(), "message": message, "done": False}
        # ★ 11-08: 도구 호출 글(파일 본문 등)을 모으는 동안 화면이 가만했다 — 표 파일 3,440토큰을 쓰는 70초를 대표가 「멈췄다」고 봤다.
        #   1초마다 「무슨 도구 · 몇 자째」를 빈 덩어리에 덧붙여 흘린다. Ollama 규격 밖 칸이라 다른 프로그램은 무시한다.
        if calls and time.monotonic() - progress_at >= TOOL_PROGRESS_EVERY_SEC:
            progress_at = time.monotonic()
            last = calls[max(calls)]
            yield {"model": model, "created_at": _now(), "message": {"role": "assistant", "content": ""}, "done": False,
                   "sonjari_tool_progress": {"name": last["name"], "chars": sum(len(c["arguments"]) for c in calls.values())}}
    if calls:
        yield {"model": model, "created_at": _now(), "done": False, "message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"function": _function(c["name"], c["arguments"])}
                           for _, c in sorted(calls.items())]}}
    yield {"model": model, "created_at": _now(), "message": {"role": "assistant", "content": ""}, "done": True,
           "done_reason": _done_reason(finish), **_stats(usage, timings, started)}


def model_row(context: int) -> dict[str, Any]:
    details = {"format": "gguf", "family": "qwen3", "families": ["qwen3"], "parameter_size": "125B",
               "quantization_level": (current_quant() or "unknown").upper()}
    return {"name": MODEL_NAME, "model": MODEL_NAME, "size": current_size(), "digest": "strata", "details": details,
            "context_length": context}


#: 이만큼 긴 앞부분(지침 + 도구 목록)만 기억한다 — Strata 가 1.2만 토큰 넘는 대화만 저장하게 한 것과 맞춘다(11-08).
FRONT_MIN_CHARS = 30_000
#: Strata 가 다시 떴는지 보는 간격(초).
WATCH_EVERY_SEC = 10.0
#: 도구 호출 글을 모으는 동안 진행을 흘리는 간격(초).
TOOL_PROGRESS_EVERY_SEC = 1.0
#: 기억해 둘 앞부분 수 — 최근 쓴 것부터.
#: ★11-08 15:2x: 맥 창 대화(도구 42개)와 클로드가 MCP 로 맡긴 일(도구 111개)은 앞부분이 다르다. 하나만 기억하면
#:   번갈아 덮어써서, 데워 둔 쪽이 아닌 첫 호출이 처음부터 읽었다(13.9초). Strata 대화 기억 칸(6)보다 작게 둔다.
FRONT_KEEP = 3


#: 손자리가 일을 시작할 때 과제 메시지 맨 앞에 붙이는 머리말(`transcript.JOB_CONTEXT_OPEN` — 시험이 둘이 같은지 본다).
JOB_CONTEXT_OPEN = "<이번-판-맥락>"
#: 끄는 스위치 — `STRATA_BRIDGE_PIN=0` 이면 핀을 붙이지 않는다(예전 그대로).
PIN_ENV = "STRATA_BRIDGE_PIN"
#: 장부에 두는 앞부분 종류 상한(핀 하나 ≈ 2.7만 토큰 저장점 · Strata 기록상 약 0.8~0.9GB).
#: ★ 11-16: 넘쳐도 **지금 일의 핀은 늘 붙인다** — 가장 오래 안 쓴 칸을 장부에서 빼고(엔진 안 핀은 남음) 정리를 청한다.
#:   예전(11-13~15)엔 넘치면 핀을 안 붙이고 2시간 묵은 핀을 기다렸다 → 업데이트로 앞부분이 자주 바뀌는 날엔 몇 시간씩
#:   새 일마다 2.87만 토큰을 처음부터 읽었다(12초 · 새 다리로는 0.55~0.82초 · 같은 요청 실측).
MAX_PINNED_FRONTS = 4
#: 정리 조건 — 정리를 청한 뒤 Strata 가 이만큼 요청 0개로 놀 때(누가 어디서 부르든).
PIN_QUIET_SEC = 600.0
#: ★ 11-16 일 뒤 핀 다시 박기 — 마지막 대화가 끝나고 Strata 가 이만큼 놀면 가장 최근 앞부분에 핀을 다시 박는다.
#:   엔진은 핀 자리에서 시작한 일이 길어져 보관될 때 핀 사본을 「같은 대화의 낡은 사본」으로 지운다(엔진 기록
#:   `dropped 1 superseded copy` · 맥 11-16 두 번째 일 첫 걸음 14.5초 · 긴 일 뒤 새 일 9.9초). 핀이 살아 있으면 1초 안,
#:   지워졌으면 노는 시간에 12초쯤 써서 다시 박는다 → 다음 새 일은 핀에서 시작한다.
REWARM_IDLE_SEC = 20.0


def front_key(body: dict[str, Any]) -> str:
    """앞부분(첫 시스템 메시지 + 도구 목록)의 열쇠 — 글자 하나만 달라도 다른 핀이다."""
    messages = body.get("messages") or []
    first = messages[0] if messages and isinstance(messages[0], dict) else {}
    text = str(first.get("content") or "") + json.dumps(body.get("tools") or [], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def pin_of(body: dict[str, Any]) -> dict[str, Any] | None:
    """새 일의 공통 앞부분(지침 + 도구 + 과제 머리말)에 Strata 핀을 박을 자리 (2026-11-13 대표 「사이에 일이 끼어든다」).

    ★ 실측(같은 날 PC Strata · 지침 1.8만 자 · 도구 114개 · 약 2.7만 토큰): Strata 는 새 일마다 앞 일에서 16,384 토큰만
      빌려 와 나머지 1.06만 토큰을 다시 읽었다(5.0~6.0초 · 3판). 기록 전체로는 큰 부르기 6,268번 중 407번이 이 꼴.
      핀(`strata_prefix`)이 박힌 뒤에는 같은 앞부분의 새 일이 27,009 토큰을 0.1~0.2초에 되살렸다(3판).
    ★ `{"messages": 1}`(지침만)은 이 모델의 대화 틀이 「사용자 말이 없다」며 400 으로 거절한다 — 그래서 두 번째 메시지의
      머리말까지(`{"message": 1, "chars": N}`). 머리말이 없으면(지난 대화가 앞에 있는 판) 붙이지 않는다.
    ★ 핀은 지워지지 않고 앞부분 종류마다 하나씩 남는다(실측: 옛 지침 · 새 지침 핀이 같이 살았다). 같은 앞부분 바로 옆 자리에
      또 박으려 하면 받아들이지 않는다(먼저 박힌 것이 남음). 엔진을 다시 띄우면 비워진다 — 쌓이는 것은 `Bridge.pin_for` 가 센다.
    """
    if os.environ.get(PIN_ENV, "1") == "0" or front_of(body) is None:
        return None
    messages = body.get("messages") or []
    second = messages[1] if len(messages) > 1 and isinstance(messages[1], dict) else None
    if second is None or second.get("images"):
        return None
    content = second.get("content")
    if isinstance(content, str) and content.startswith(JOB_CONTEXT_OPEN) :
        return {"message": 1, "chars": len(JOB_CONTEXT_OPEN)}
    return None


def front_of(body: dict[str, Any]) -> dict[str, Any] | None:
    """긴 일의 앞부분(첫 시스템 메시지 + 도구 목록)을 떼어 낸다. 짧으면 None — 짧은 대화 길은 기억하지 않는다."""
    messages = body.get("messages") or []
    first = messages[0] if messages and isinstance(messages[0], dict) else {}
    if first.get("role") != "system":
        return None
    tools = body.get("tools") or []
    size = len(str(first.get("content") or "")) + len(json.dumps(tools, ensure_ascii=False))
    if size < FRONT_MIN_CHARS:
        return None
    return {"system": first.get("content") or "", "tools": tools, "think": body.get("think")}


def prime_request(front: dict[str, Any], *, pin: bool = False) -> dict[str, Any]:
    """기억한 앞부분만 든 짧은 요청 — 한 글자만 쓰게 한다(읽어 두는 것이 목적).
    `pin` 이면 과제 머리말까지 넣어 핀을 박는다 — Strata 가 다시 뜬 뒤 **가장 먼저** 박히는 핀이 남으므로 가장 최근 앞부분에(11-13)."""
    user = JOB_CONTEXT_OPEN + " ." if pin else "."
    body = {"messages": [{"role": "system", "content": front["system"]}, {"role": "user", "content": user}],
            "tools": front.get("tools") or [], "think": front.get("think"), "options": {"num_predict": 1}}
    request = to_openai_request(body, stream=False)
    spec = pin_of(body) if pin else None
    if spec:
        request["strata_prefix"] = spec
    return request


def _default_context() -> int:
    return min(DEFAULT_CONTEXT, REPORT_CTX[0]) if REPORT_CTX[0] else DEFAULT_CONTEXT


class Bridge:
    def __init__(self, upstream: str, front_file: Path | None = None) -> None:
        self.upstream = upstream.rstrip("/")
        self.front_file = front_file
        #: 최근 쓴 앞부분부터. 옛 파일(앞부분 하나 · dict)도 읽는다.
        self.fronts: list[dict[str, Any]] = []
        self._front_lock = threading.Lock()
        #: 핀 장부 — 앞부분 열쇠 → 마지막으로 쓴 때. 엔진이 다시 뜨면 비운다.
        self.pinned: dict[str, float] = {}
        self.pin_reset_wanted = False
        #: 장부에서 뺐지만 엔진 안에 남아 있을 핀 수(정리하면 0) — `/bridge/pins` 로 본다.
        self.orphan_pins = 0
        #: 마지막 대화가 끝난 때 · 그 뒤 핀을 다시 박았는가(일 뒤 다시 박기 · `REWARM_IDLE_SEC`).
        self.last_chat_at: float | None = None
        self.rewarmed = True
        self.rewarms = 0
        #: (그때 Strata 요청 수, 그 수가 처음 보인 때) — 조용함을 센다.
        self._quiet: tuple[int, float] | None = None
        if front_file and front_file.exists():
            try:
                saved = json.loads(front_file.read_text(encoding="utf-8"))
                rows = saved if isinstance(saved, list) else [saved]
                self.fronts = [row for row in rows if isinstance(row, dict) and "system" in row][:FRONT_KEEP]
            except (OSError, ValueError):
                self.fronts = []

    @property
    def front(self) -> dict[str, Any] | None:
        """가장 최근 앞부분(옛 이름 그대로 — 시험 · 기록이 쓴다)."""
        return self.fronts[0] if self.fronts else None

    def remember_front(self, body: dict[str, Any]) -> None:
        """지나가는 긴 일의 앞부분을 기억한다(디스크에도 — 다리를 다시 띄워도 남게). 같은 것이면 맨 앞으로만 옮긴다."""
        front = front_of(body)
        if front is None or front == self.front:
            return
        with self._front_lock:
            self.fronts = [front, *[row for row in self.fronts if row != front]][:FRONT_KEEP]
            if self.front_file:
                try:
                    self.front_file.write_text(json.dumps(self.fronts, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass

    # ── 핀 장부 (2026-11-13 대표 「자동으로 감지해서 워밍업하는 장치」) ─────────────────────────────────────────
    #   핀은 지워지지 않고 앞부분 종류(지침 판 × 도구 목록)마다 하나씩 쌓인다(실측: 옛 지침 · 새 지침 핀이 같이 살아 있었다).
    #   업데이트로 지침이 바뀌면 새 지침은 첫 일에서 제 핀을 따로 갖는다 — 다시 박으려고 엔진을 켤 일은 없다.
    #   남는 걱정은 안 쓰는 옛 핀이 쌓이는 것. 그래서 `MAX_PINNED_FRONTS` 종류까지만 박고, 넘치면 「정리 필요」로 두었다가
    #   Strata 가 오래 놀 때(누가 어디서 부르든 Strata 의 요청 수로 센다) 엔진만 다시 켜 비우고 가장 최근 앞부분을 다시 데운다.

    def pin_for(self, body: dict[str, Any], *, now: float | None = None) -> dict[str, Any] | None:
        """이 요청에 붙일 핀 — 새 일이면 **늘** 붙인다. 장부가 차면 가장 오래 안 쓴 칸을 빼고 정리를 청한다(11-16)."""
        spec = pin_of(body)
        if not spec:
            return None
        key = front_key(body)
        now = time.time() if now is None else now
        with self._front_lock:
            if key in self.pinned:
                self.pinned[key] = now
                return spec
            if len(self.pinned) >= MAX_PINNED_FRONTS:
                oldest = min(self.pinned, key=self.pinned.get)
                del self.pinned[oldest]
                self.orphan_pins += 1
                self.pin_reset_wanted = True
                sys.stderr.write(f"{datetime.now().strftime('%H:%M:%S')} 핀 장부 꽉 참 → 가장 오래 안 쓴 것 빼고 새 앞부분에 핀 "
                                 f"(엔진에 남은 옛 핀 {self.orphan_pins} · Strata 가 {int(PIN_QUIET_SEC // 60)}분 쉬면 정리)\n")
            else:
                sys.stderr.write(f"{datetime.now().strftime('%H:%M:%S')} 새 앞부분에 핀({len(self.pinned) + 1}종류)\n")
            self.pinned[key] = now
            return spec

    def pin_state(self, now: float | None = None) -> dict[str, Any]:
        """`GET /bridge/pins` — 장부를 밖에서 본다(11-16: 장부가 조용히 어긋나 몇 시간 핀 없이 돌았는데 흔적이 없었다)."""
        now = time.time() if now is None else now
        with self._front_lock:
            return {"pinned": len(self.pinned), "cap": MAX_PINNED_FRONTS, "orphans": self.orphan_pins,
                    "reset_wanted": self.pin_reset_wanted,
                    "idle_sec": sorted(int(now - t) for t in self.pinned.values()),
                    "pin_env": os.environ.get(PIN_ENV, "1")}

    def forget_pins(self) -> None:
        """엔진이 다시 떴다 — 그 안의 핀도 다 비워졌다."""
        with self._front_lock:
            self.pinned.clear()
            self.pin_reset_wanted = False
            self.orphan_pins = 0

    def metrics(self) -> dict[str, Any] | None:
        try:
            with self._open("/metrics", timeout=5.0) as response:
                data = json.loads(response.read().decode("utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def should_reset_pins(self, metrics: dict[str, Any] | None, now: float) -> bool:
        """정리할 때인가 — 정리 필요(장부에서 뺀 옛 핀이 엔진에 남음) · Strata 가 `PIN_QUIET_SEC` 동안 요청 0개 · 지금 놂.
        (11-16: 「가장 오래 안 쓴 핀이 2시간」 조건을 뺐다 — 이제 넘쳐도 핀은 붙이므로 정리는 메모리만 되찾는 일이다.)"""
        if not self.pin_reset_wanted or not self.pinned or not metrics:
            self._quiet = None
            return False
        live = metrics.get("live") or {}
        total = int(((metrics.get("totals") or {}).get("requests")) or 0)
        if live.get("state") != "idle" or int(live.get("queued") or 0) > 0:
            self._quiet = None
            return False
        if self._quiet is None or self._quiet[0] != total:
            self._quiet = (total, now)          # 요청이 늘었으면 조용함을 지금부터 다시 센다
            return False
        return now - self._quiet[1] >= PIN_QUIET_SEC

    def reset_pins(self) -> bool:
        """엔진만 내려 핀을 비우고, 바로 데워(다음 요청 때까지 기다리지 않게) 가장 최근 앞부분에 다시 박는다."""
        sys.stderr.write(f"{datetime.now().strftime('%H:%M:%S')} 안 쓰는 핀 정리 — Strata 엔진을 다시 켭니다\n")
        if not self._restart_engine():
            return False
        self.forget_pins()
        self._quiet = None
        ok = self.prime()
        sys.stderr.write(f"{datetime.now().strftime('%H:%M:%S')} 핀 정리 끝 · 데우기 {'함' if ok else '못 함'}\n")
        return ok

    def _restart_engine(self) -> bool:
        """윈도우: 엔진(strata.exe)만 끈다 — Strata 창구는 남아 다음 요청(바로 아래 데우기)에 엔진을 다시 올린다(실측 58초)."""
        if os.name != "nt":
            return False
        import subprocess

        done = subprocess.run(["taskkill", "/IM", "strata.exe", "/F"], capture_output=True, text=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.returncode == 0

    def prime(self) -> bool:
        """기억한 앞부분들을 Strata 에 한 번씩 읽혀 둔다(오래된 것부터 — 가장 최근 것이 대화 기억에서 가장 늦게 밀려나게).
        하나라도 읽혔으면 True. 기억이 없거나 다 실패하면 False."""
        done = 0
        fronts = list(self.fronts)
        for front in reversed(fronts):
            try:
                request = prime_request(front, pin=front is fronts[0])
                if "strata_prefix" in request:
                    with self._front_lock:
                        self.pinned[front_key({"messages": [{"role": "system", "content": front["system"]}],
                                               "tools": front.get("tools") or []})] = time.time()
                with self._open("/v1/chat/completions", request, timeout=300.0) as response:
                    response.read()
                done += 1
            except OSError:
                continue
        return done > 0

    def note_chat_done(self, now: float | None = None) -> None:
        """대화 하나가 끝났다 — 조용해지면 핀을 다시 박을 차례로 둔다."""
        self.last_chat_at = time.time() if now is None else now
        self.rewarmed = False

    def should_rewarm(self, metrics: dict[str, Any] | None, now: float) -> bool:
        """일 뒤 핀 다시 박기를 할 때인가 — 마지막 대화 뒤 `REWARM_IDLE_SEC` 지남 · 아직 안 함 · Strata 놂 · 기억한 앞부분 있음."""
        if self.rewarmed or self.last_chat_at is None or not self.fronts or not metrics:
            return False
        if os.environ.get(PIN_ENV, "1") == "0":
            return False
        live = metrics.get("live") or {}
        if live.get("state") != "idle" or int(live.get("queued") or 0) > 0:
            return False
        return now - self.last_chat_at >= REWARM_IDLE_SEC

    def rewarm(self) -> bool:
        """가장 최근 앞부분 하나에만 핀을 다시 박는다(한 글자만 씀). 장부에도 적는다."""
        self.rewarmed = True
        front = self.fronts[0] if self.fronts else None
        if not front:
            return False
        request = prime_request(front, pin=True)
        if "strata_prefix" not in request:
            return False
        started = time.time()
        try:
            with self._open("/v1/chat/completions", request, timeout=300.0) as response:
                data = json.loads(response.read().decode("utf-8") or "{}")
        except (OSError, ValueError):
            return False
        with self._front_lock:
            self.pinned[front_key({"messages": [{"role": "system", "content": front["system"]}],
                                   "tools": front.get("tools") or []})] = time.time()
        self.rewarms += 1
        cached = ((data.get("usage") or {}).get("prompt_tokens_details") or {}).get("cached_tokens")
        sys.stderr.write(f"{datetime.now().strftime('%H:%M:%S')} 일 뒤 핀 다시 박기 {round(time.time() - started, 1)}초 "
                         f"(되살린 토큰 {cached})\n")
        return True

    def watch(self, every: float = WATCH_EVERY_SEC) -> None:
        """★ 11-08 대표: 「다시 띄우는 게 많을 건데」 — Strata 를 다시 띄우면 저장해 둔 대화 기억이 다 비워져 새 질문이
        도구 목록 · 지침 2.4만 토큰을 처음부터 읽었다(14~25초). Strata 가 (다시) 올라온 것을 보면 마지막 긴 앞부분을 바로 읽혀 둔다.
        맥이든 PC 든, 누가 쓰던 앞부분이든 — 다리를 지나간 것을 기억한다."""
        was_up = False
        while True:
            up = self.loaded_context() is not None
            if up and not was_up:
                self.forget_pins()          # 엔진이 (다시) 떴다 — 핀도 비었다
                ok = self.prime()
                sys.stderr.write(f"{datetime.now().strftime('%H:%M:%S')} Strata 올라옴({CURRENT_UPSTREAM[0]}) → 앞부분 데우기 "
                                 f"{'함' if ok else '못 함(기억 없음)'}\n")
            was_up = up
            metrics = self.metrics() if up else None
            if up and self.should_reset_pins(metrics, time.time()):
                self.reset_pins()
                was_up = self.loaded_context() is not None
            elif up and self.should_rewarm(metrics, time.time()):
                self.rewarm()
            time.sleep(every)

    def _open(self, path: str, body: dict[str, Any] | None = None, timeout: float = 900.0):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.upstream + path, data=data, method="GET" if body is None else "POST",
                                         headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(request, timeout=timeout)

    def _props_vision(self) -> bool | None:
        """llama-server 한 모델 판은 /v1/models 에 그림 칸이 없고 /props 의 modalities.vision 으로만 알린다(11-10 노트북:
        이 칸을 안 봐서 그림을 넘겨 한 판에 500 이 309번). 못 읽으면 None(예전처럼 「읽는다」로 알림)."""
        try:
            with self._open("/props", timeout=3.0) as response:
                vision = (json.loads(response.read().decode("utf-8")).get("modalities") or {}).get("vision")
        except (OSError, ValueError, AttributeError):
            return None
        return vision if isinstance(vision, bool) else None

    def loaded_context(self) -> int | None:
        """Strata 가 모델을 올려 두었으면 그 창 크기, 아니면 None(꺼졌거나 안 올라감)."""
        try:
            with self._open("/v1/models", timeout=3.0) as response:
                rows = json.loads(response.read().decode("utf-8")).get("data") or []
        except (OSError, ValueError):
            return None
        for row in rows:
            status = ((row.get("status") or {}).get("value") or "loaded")
            if status == "loaded":
                if row.get("id"):
                    CURRENT_UPSTREAM[0] = str(row["id"])
                kinds = (row.get("architecture") or {}).get("input_modalities")
                UPSTREAM_SEES[0] = ("image" in kinds) if isinstance(kinds, list) else self._props_vision()
                n_ctx = int((row.get("meta") or {}).get("n_ctx") or DEFAULT_CONTEXT)
                return min(n_ctx, REPORT_CTX[0]) if REPORT_CTX[0] else n_ctx
        return None


class Handler(BaseHTTPRequestHandler):
    bridge: Bridge
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401 — 한 줄씩만 남긴다
        sys.stderr.write("%s %s\n" % (datetime.now().strftime("%H:%M:%S"), fmt % args))

    def _json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length else {}
        except ValueError:
            return {}

    def do_HEAD(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/", ""):
            data = b"Ollama is running"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path == "/api/version":
            self._json(200, {"version": OLLAMA_VERSION})
        elif path == "/bridge/pins":
            self._json(200, self.bridge.pin_state())
        elif path == "/api/tags":
            self._json(200, {"models": [model_row(self.bridge.loaded_context() or _default_context())]})
        elif path == "/api/ps":
            context = self.bridge.loaded_context()
            rows = []
            if context:
                row = model_row(context)
                row["size_vram"] = current_size()  # 흉내 — 맨 위 설명 참고
                row["expires_at"] = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
                rows.append(row)
            self._json(200, {"models": rows})
        else:
            self._json(404, {"error": f"strata bridge: {path} 없음"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        body = self._body()
        if path == "/api/show":
            context = self.bridge.loaded_context() or _default_context()
            capabilities = ["completion", "tools", "thinking"] + ([] if UPSTREAM_SEES[0] is False else ["vision"])
            self._json(200, {"capabilities": capabilities, "template": "",
                             "parameters": "", "details": model_row(context)["details"],
                             "model_info": {"general.architecture": "qwen3", "qwen3.context_length": context}})
        elif path == "/api/chat":
            self._chat(body)
        elif path == "/api/generate":
            prompt = str(body.get("prompt") or "")
            if not prompt:  # 데우기 — 모델이 올라가 있는지만 본다
                ok = self.bridge.loaded_context() is not None
                self._json(200 if ok else 503, {"model": MODEL_NAME, "response": "", "done": True}
                           if ok else {"error": "strata 가 응답하지 않음"})
                return
            chat = {**body, "messages": [{"role": "user", "content": prompt, "images": body.get("images") or []}],
                    "stream": False}
            started = time.time()
            try:
                with self.bridge._open("/v1/chat/completions", to_openai_request(chat, stream=False)) as response:
                    answer = from_openai_response(json.loads(response.read().decode("utf-8")), model=MODEL_NAME,
                                                  started=started)
            except urllib.error.HTTPError as error:
                self._json(error.code, {"error": error.read().decode("utf-8", "replace")})
                return
            except OSError as error:
                self._json(502, {"error": f"strata 연결 실패: {error}"})
                return
            self._json(200, {"model": MODEL_NAME, "created_at": answer["created_at"],
                             "response": answer["message"].get("content") or "", "done": True,
                             **{k: v for k, v in answer.items() if k.endswith("duration") or k.endswith("count")}})
        elif path in ("/api/pull", "/api/delete", "/api/create", "/api/copy", "/api/push"):
            self._json(400, {"error": "strata bridge: 모델 받기·지우기는 Strata 에서 합니다"})
        else:
            self._json(404, {"error": f"strata bridge: {path} 없음"})

    def _log_turn(self, body: dict[str, Any], message: dict[str, Any], final: dict[str, Any]) -> None:
        """학습 재료 기록(11-09) — `--log-dir` 를 줬을 때만. 요청 전체(도구 결과 = 읽은 본문 포함)와 모델 답을 한 줄로.
        도구 목록은 크고 늘 같아 이름만 남긴다. 켜는 것은 공개 사이트 재료를 만드는 밤에만(개인 일이 섞이지 않게).
        ★11-10: 작은 창에서 손자리는 도구 설명을 **줄여서** 보낸다 — 이름만으로는 학습 때 똑같이 못 그린다. 묶음이 처음 보이면
        설명 전체를 `tools_<열쇠>.json` 하나로 남기고, 줄마다 그 열쇠(`tools_key`)를 적는다."""
        if not LOG_DIR[0]:
            return
        try:
            tools = body.get("tools") or []
            tools_key = hashlib.sha1(json.dumps(tools, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12] if tools else ""
            if tools_key:
                schema_path = Path(LOG_DIR[0]) / f"tools_{tools_key}.json"
                if not schema_path.exists():
                    schema_path.write_text(json.dumps(tools, ensure_ascii=False), encoding="utf-8")
            row = {"tools_key": tools_key, "at": datetime.now().isoformat(timespec="seconds"), "upstream": CURRENT_UPSTREAM[0],
                   "think": body.get("think"), "messages": body.get("messages") or [],
                   "tool_names": [str((t.get("function") or {}).get("name") or "") for t in body.get("tools") or []],
                   "response": {"content": message.get("content") or "", "thinking": message.get("thinking") or "",
                                "tool_calls": message.get("tool_calls") or []},
                   "done_reason": final.get("done_reason"), "eval_count": final.get("eval_count")}
            path = Path(LOG_DIR[0]) / f"chat_{datetime.now():%Y%m%d}.jsonl"
            with _LOG_LOCK, path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as error:  # noqa: BLE001 — 기록 실패가 대화를 막으면 안 된다
            sys.stderr.write(f"학습 기록 실패: {error}\n")

    def _chat(self, body: dict[str, Any]) -> None:
        if not body.get("messages"):
            # Ollama 는 빈 대화를 「모델 올려 두기」로 받는다(done_reason=load). 그대로 넘기면 llama-server 대화 틀이
            # `No messages provided` 로 500 을 낸다 — 11-10 노트북 견주기에서 3,961번.
            ok = self.bridge.loaded_context() is not None
            self._json(200 if ok else 503, {"model": MODEL_NAME, "created_at": _now(),
                                            "message": {"role": "assistant", "content": ""},
                                            "done_reason": "load", "done": True}
                       if ok else {"error": "strata 가 응답하지 않음"})
            return
        if UPSTREAM_SEES[0] is False:  # 그림을 못 읽는 모델에는 그림을 떼고 보낸다(받으면 500)
            body = {**body, "messages": [{k: v for k, v in m.items() if k != "images"} if isinstance(m, dict) else m
                                         for m in body.get("messages") or []]}
        self.bridge.remember_front(body)
        stream = body.get("stream", True) is not False
        started = time.time()
        request = to_openai_request(body, stream=stream)
        pin = self.bridge.pin_for(body)
        if pin:
            request["strata_prefix"] = pin
        try:
            response = self.bridge._open("/v1/chat/completions", request)
        except urllib.error.HTTPError as error:
            self._json(error.code, {"error": error.read().decode("utf-8", "replace")})
            return
        except OSError as error:
            self._json(502, {"error": f"strata 연결 실패: {error}"})
            return
        with response:
            if not stream:
                answer = from_openai_response(json.loads(response.read().decode("utf-8")), model=MODEL_NAME,
                                              started=started)
                self._log_turn(body, answer.get("message") or {}, answer)
                self._json(200, answer)
                self.bridge.note_chat_done()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            lines = (raw.decode("utf-8", "replace") for raw in response)
            got = {"content": "", "thinking": "", "tool_calls": []}
            last: dict[str, Any] = {}
            try:
                for chunk in from_openai_stream(lines, model=MODEL_NAME, started=started):
                    data = (json.dumps(chunk, ensure_ascii=False) + "\n").encode("utf-8")
                    self.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
                    self.wfile.flush()
                    if LOG_DIR[0]:
                        piece = chunk.get("message") or {}
                        got["content"] += str(piece.get("content") or "")
                        got["thinking"] += str(piece.get("thinking") or "")
                        got["tool_calls"] += list(piece.get("tool_calls") or [])
                        last = chunk
                self.wfile.write(b"0\r\n\r\n")
                self._log_turn(body, got, last)
            except (BrokenPipeError, ConnectionResetError):
                pass  # 손자리가 끊었다(멈추기) — 위로 닫히면 Strata 쪽 요청도 끝난다
            finally:
                self.bridge.note_chat_done()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="손자리 ↔ Strata 다리 (Ollama 흉내)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=11436)
    parser.add_argument("--upstream", default="http://127.0.0.1:8097")
    parser.add_argument("--front-file", default=str(Path.home() / ".strata_bridge_front.json"),
                        help="마지막 긴 앞부분을 적어 두는 파일(다리를 다시 띄워도 데울 수 있게)")
    parser.add_argument("--report-ctx", type=int, default=0,
                        help="손자리에 알리는 창 크기 상한(예: 32768 — 노트북 작은 창 맥락으로 재료 모으기). 0 이면 그대로")
    parser.add_argument("--log-dir", default="", help="주면 대화마다 요청 전체와 답을 이 폴더에 남긴다(학습 재료 · 공개 사이트 밤에만)")
    args = parser.parse_args(argv)
    REPORT_CTX[0] = max(0, int(args.report_ctx or 0))
    if REPORT_CTX[0]:
        sys.stderr.write(f"알리는 창 상한: {REPORT_CTX[0]}\n")
    if args.log_dir:
        Path(args.log_dir).mkdir(parents=True, exist_ok=True)
        LOG_DIR[0] = args.log_dir
        sys.stderr.write(f"학습 기록 켬: {args.log_dir}\n")
    Handler.bridge = Bridge(args.upstream, Path(args.front_file))
    threading.Thread(target=Handler.bridge.watch, name="strata-bridge-watch", daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    sys.stderr.write(f"strata bridge: http://{args.host}:{args.port} → {args.upstream}\n")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
