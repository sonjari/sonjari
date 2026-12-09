"""동의한 작업의 지휘 모델을 손님 키의 Chat Completions로 부른다."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from secrets import token_hex
import tempfile
from threading import RLock
import time
from typing import Callable
from urllib.parse import urlsplit

import httpx

from .known_secrets import learnable_value
from .messaging.credentials import default_store

CONSENT_VERSION = 1
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
# ★ 12-07 대표: GPU 없는 손님도 키 없이 · 로그인 한 번으로. Kilo AI Gateway 는 무료 모델에 한해 키 없는 호출을 공식 지원한다
#   (kilo.ai/docs/gateway/authentication · IP 당 시간 200회). 12-07 실측: 키 없이 200 · 곱하기 도구 호출 정확(n=1).
KILO = "https://ai-gateway.kilo.ai/api/v1/chat/completions"
RECOMMENDATIONS = (
    ("qwen/qwen4-35b-a3b", "Qwen4 35B-A3B", "0.06", "0.003", "0.36"),
    ("deepseek/deepseek-v4.1-flash", "DeepSeek V4.1 Flash", "0.05", "0.018", "0.48"),
)
#: 무료 모델 — (모델, 이름, 주소, 키 필요). 무료 공급자는 대화를 기록 · 학습에 쓸 수 있다(Kilo 문서 「Auto Free may route your
#: requests to providers that log prompts」 · NVIDIA 「Trial use only」) — 그래서 따로 동의(`free_consent`)를 받는다.
FREE_MODELS = (
    ("kilo-auto/free", "무료 자동 · Kilo", KILO, False),
    ("nvidia/nemotron-3-ultra-550b-a55b:free", "Nemotron 3 Ultra 무료 · OpenRouter", OPENROUTER, True),
)
DEFAULT_MODEL = RECOMMENDATIONS[0][0]
KEY_INFO_URL = "https://openrouter.ai/api/v1/key"
#: (12-07) 무료 사슬의 공급자 이름 — 목록 순서 그대로. 사슬은 이 이름들의 순서 있는 목록이다.
FREE_PROVIDERS = tuple("kilo" if row[2] == KILO else "openrouter" for row in FREE_MODELS)
#: 한도 · 장애로 쉬게 하는 시간(초). 429(한도)는 한 시간(Kilo 는 시간당 한도 · 오픈라우터는 응답이 알려 주는 풀림 시각이 있으면 그것) ·
#: 그냥 안 됨(unavailable)은 잠깐 흔들린 것일 수 있어 10분. 풀림 시각이 와도 한 분~하루 반 안으로만 믿는다.
COOL_LIMIT_SEC = 3600
COOL_DOWN_SEC = 600
COOL_MAX_SEC = 90000
KEY_INFO_TTL = 300
KEY_INFO_FAIL_TTL = 60
MAX_REPLY_BYTES = 8 * 1024**2
PROBE_TOOL = {"type": "function", "function": {"name": "check", "parameters": {
    "type": "object", "properties": {}, "additionalProperties": False}}}


class ApiError(RuntimeError):
    #: 429 응답이 알려 준 풀림 시각(epoch 초) — 없으면 None.
    retry_at: float | None = None


@dataclass(frozen=True)
class Selection:
    endpoint: str
    model: str
    custom: bool

    @property
    def openrouter(self):
        return urlsplit(self.endpoint).hostname == "openrouter.ai"

    @property
    def anthropic(self):
        # Claude API 의 OpenAI 호환 길: Claude 4.7 이후 모델은 temperature 를 1 아래로 주면 400(12-07 공식 문서).
        return urlsplit(self.endpoint).hostname == "api.anthropic.com"

    @property
    def free(self):
        return any(self.endpoint == endpoint and self.model == model for model, _name, endpoint, _key in FREE_MODELS)

    @property
    def keyless(self):
        """키 없이 부르는 길 — 목록의 무료 모델 중 키가 필요 없다고 적은 것만(손님이 적은 주소는 해당 없음)."""
        return not self.custom and any(self.endpoint == endpoint and self.model == model and not needs
                                       for model, _name, endpoint, needs in FREE_MODELS)

    @property
    def credential(self):
        # 주소를 바꿀 때 다른 서버에 기존 키를 넘기지 않는다.
        return "Sonjari/model-api/" + sha256(self.endpoint.encode()).hexdigest()


@dataclass
class Job:
    owner: Byok
    selection: Selection
    consent_time: float
    id: str
    notify: Callable[[str], None]
    session: str
    client: httpx.Client = field(repr=False)
    key: str | None = field(default=None, repr=False)
    # (12-07 무료 사슬) 지금 이 판을 맡은 무료 공급자. 한도 · 안 됨이 나면 사슬의 다음 무료 공급자로 이어 간다(같은 Nemotron · 대표 12-07),
    # 다음도 막혀 있으면 그때 로컬.
    provider: str = ""
    answered: bool = False
    reasoning: dict[str, list] = field(default_factory=dict, repr=False)
    local_only: bool = False
    # 맡긴 AI 가 자리를 골랐을 때만 채워진다(`Byok.job` 의 place) — 실제로 일한 자리를 호스트에 알리려고.
    report: dict = field(default_factory=dict, repr=False)


_job: ContextVar[Job | None] = ContextVar("byok_job", default=None)

# 구간 고르기 답 몫(12-09 맥 실측): Kilo 무료 「자동」이 이어 준 모델(reflection/beam-contributor)은 생각을 못 끈다 —
# 48 토큰이면 생각글 192자에 다 쓰고 본문이 빈다(4/4 · reasoning off · effort none 둘 다). 1,024 면 4/4 번호를 맞게 · 1~3초.
PICK_MAX_TOKENS = 1024


def provider_of(selection):
    """무료 선택의 공급자 이름("kilo" | "openrouter") — 무료가 아니면 빈 글."""
    if not selection.free:
        return ""
    return "kilo" if selection.endpoint == KILO else "openrouter"


def free_selection(provider):
    for model, _name, endpoint, _key in FREE_MODELS:
        if ("kilo" if endpoint == KILO else "openrouter") == provider:
            return Selection(endpoint, model, False)
    raise ValueError("invalid_settings")


def _reset_at(headers, response, now):
    """429 응답이 알려 주는 풀림 시각 — Retry-After(초 뒤) · X-RateLimit-Reset(밀리초 · 초 epoch). 없으면 None."""
    raw = [headers.get("retry-after"), headers.get("x-ratelimit-reset")]
    meta = ((response.get("error") or {}).get("metadata") if isinstance(response.get("error"), dict) else None) \
        if isinstance(response, dict) else None
    inner = meta.get("headers") if isinstance(meta, dict) else None
    if isinstance(inner, dict):
        raw += [inner.get("Retry-After"), inner.get("X-RateLimit-Reset")]
    for index, item in enumerate(raw):
        try:
            value = float(item)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value) or value <= 0:
            continue
        if value > 1e12:
            at = value / 1000.0            # 밀리초 epoch
        elif value > 1e9:
            at = value                     # 초 epoch
        elif index % 2 == 0:
            at = now + value               # Retry-After: 몇 초 뒤
        else:
            continue
        return min(max(at, now + 60), now + COOL_MAX_SEC)
    return None


def _selection(body):
    model = body.get("model", DEFAULT_MODEL)
    if not isinstance(model, str) or not re.fullmatch(r"[!-~]{1,240}", model):
        raise ValueError("invalid_model")
    if body.get("custom") is not True:
        free = next((endpoint for name, _label, endpoint, _key in FREE_MODELS if name == model), None)
        if free:
            return Selection(free, model, False)
        if model not in {row[0] for row in RECOMMENDATIONS}:
            raise ValueError("invalid_model")
        return Selection(OPENROUTER, model, False)
    endpoint = body.get("endpoint")
    if not isinstance(endpoint, str) or len(endpoint) > 2048 or re.search(r"[\x00-\x20\x7f\\]", endpoint):
        raise ValueError("invalid_endpoint")
    try:
        parts = urlsplit(str(httpx.URL(endpoint)))
    except (ValueError, httpx.InvalidURL):
        raise ValueError("invalid_endpoint") from None
    loopback = parts.hostname in {"127.0.0.1", "::1", "localhost"}
    if (not parts.hostname or parts.username is not None or parts.password is not None or
            parts.query or parts.fragment or (parts.scheme != "https" and not (loopback and parts.scheme == "http"))):
        raise ValueError("invalid_endpoint")
    path = parts.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return Selection(parts._replace(path=path).geturl(), model, True)


def _consent(body, *, saved=False, selected=None):
    version = body.get("consent_version" if saved else "version")
    stamp = body.get("consented_at")
    agreed = type(stamp) in (int, float) and 0 < stamp < 2**53 if saved else body.get("consent") is True
    if type(version) is not int or version != CONSENT_VERSION or not agreed:
        raise ValueError("consent_required")
    # 무료 모델은 「공급자가 기록 · 학습에 쓸 수 있음」에 따로 동의해야 한다 — 유료 동의로 대신하지 않는다.
    if selected is not None and selected.free and body.get("free_consent") is not True:
        raise ValueError("free_consent_required")


def _wire_messages(messages, reasoning):
    rows = []
    pending = []
    for index, item in enumerate(messages):
        role = item.get("role")
        content = item.get("content") or ""
        if not isinstance(content, str) or item.get("images"):
            raise ApiError("media")
        if role != "tool" and pending:
            # 요약·접기 후 남은 호출에는 결과가 없을 수 있다. 미완료 호출 묶음은 일반 대화로 보낸다.
            pending[0].pop("tool_calls", None)
            pending[0].pop("reasoning_details", None)
            for reply in pending[1:]:
                reply["role"] = "user"
                reply.pop("tool_call_id", None)
            pending = []
        if role == "tool":
            offset = len(pending) - 1
            if offset >= 0:
                call = pending[0]["tool_calls"][offset]
                row = {"role": "tool", "content": content, "tool_call_id": call["id"]}
                pending.append(row)
                if len(pending) - 1 == len(pending[0]["tool_calls"]):
                    pending = []
            else:
                row = {"role": "user", "content": "기록에 남은 도구 결과(자료)\n" + content}
        elif role in {"system", "user", "assistant"}:
            row = {"role": role, "content": content}
            if role == "assistant" and item.get("tool_calls"):
                row["tool_calls"] = [
                    {"id": f"call_{index}_{offset}", "type": "function", "function": {
                        "name": call["function"]["name"],
                        "arguments": (call["function"]["arguments"] if isinstance(call["function"]["arguments"], str)
                                      else json.dumps(call["function"]["arguments"], ensure_ascii=False, sort_keys=True)),
                    }}
                    for offset, call in enumerate(item["tool_calls"])
                ]
                turn = item.get("_byok_reasoning")
                if isinstance(turn, str) and turn in reasoning:
                    row["reasoning_details"] = reasoning[turn]
                pending = [row]
        else:
            continue
        rows.append(row)
    if pending:
        pending[0].pop("tool_calls", None)
        pending[0].pop("reasoning_details", None)
        for reply in pending[1:]:
            reply["role"] = "user"
            reply.pop("tool_call_id", None)
    return rows


def _message(payload, tools):
    try:
        choice = payload["choices"][0]
        if choice.get("error") or choice.get("finish_reason") == "error":
            raise ApiError("unavailable")
        answer = choice["message"]
        content = answer.get("content") or ""
        if not isinstance(content, str):
            raise ValueError
        calls = answer.get("tool_calls")
        if not calls:
            if choice.get("finish_reason") == "tool_calls":
                raise ApiError("tools")
            if not content.strip():
                raise ApiError("unavailable")
            return {"role": "assistant", "content": content.strip()}
        names = {tool["function"]["name"] for tool in tools or []}
        parsed = []
        for call in calls:
            fn = call["function"]
            args = json.loads(fn["arguments"])
            if fn["name"] not in names or not isinstance(args, dict):
                raise ValueError
            parsed.append({"function": {"name": fn["name"], "arguments": args}})
        return {"role": "assistant", "content": content.strip(), "tool_calls": parsed}
    except (KeyError, IndexError, AttributeError, ValueError, TypeError, RecursionError):
        raise ApiError("tools" if tools else "unavailable") from None


def _number(value, *, integer=False):
    if integer:
        return value if type(value) is int and 0 <= value <= 2**53 else None
    return value if type(value) in (int, float) and 0 <= value < 2**53 and math.isfinite(value) else None


def _api_error(error, has_tools):
    if not isinstance(error, dict):
        return "unavailable"
    code = str(error.get("code"))
    if code in {"401", "403", "invalid_api_key"}:
        return "auth"
    if code in {"402", "insufficient_quota", "insufficient_credits"}:
        return "credits"
    param = str(error.get("param") or "").split(".", 1)[0].split("[", 1)[0]
    return "tools" if has_tools and param in {"tools", "tool_choice", "functions"} else "unavailable"


@lru_cache(maxsize=1)
def _tls():
    return httpx.create_ssl_context(trust_env=False)


class Byok:
    def __init__(self, data, known, *, credentials=None, transport=None):
        self.path = Path(data) / "model_api.json"
        self.known = known
        self.credentials = credentials if credentials is not None else default_store()
        self.transport = transport
        self.lock = RLock()
        self.last_tool_model = None
        self.tool_failures = 0
        self.clock = time.time
        # (12-07 무료 사슬) 한도가 찬 공급자는 풀릴 때까지 쉰다 — 메모리 + 파일(재시작해도 이어짐). 동의 기록(model_api.json)과 따로 둔다.
        self.cooldown_path = Path(data) / "model_api_cooldown.json"
        self.cooldown = self._read_cooldown()
        self._key_info = None          # (확인한 때, 결과 또는 None)
        data, _ = self._read()
        if data.get("endpoint"):
            try:
                self._key(_selection(data))
            except Exception:
                # 키체인이 잠겨 있어도 본체는 시작한다. 쓰기 직전에 다시 확인한다.
                pass

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf8"))
        except (OSError, ValueError, TypeError, AttributeError, httpx.InvalidURL):
            return {}, None
        if not isinstance(data, dict):
            return {}, None
        try:
            selected = _selection(data)
            _consent(data, saved=True, selected=selected)
            return data, selected if data.get("enabled") is True else None
        except (ValueError, httpx.InvalidURL):
            return data, None

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf8") as output:
            name = Path(output.name)
            try:
                json.dump(data, output)
                output.close()
                os.replace(name, self.path)
            finally:
                name.unlink(missing_ok=True)

    # ── 무료 사슬(12-07) ──────────────────────────────────────────────────────────
    def _read_cooldown(self):
        try:
            raw = json.loads(self.cooldown_path.read_text(encoding="utf8"))
        except (OSError, ValueError, TypeError, AttributeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {name: float(until) for name, until in raw.items()
                if name in FREE_PROVIDERS and type(until) in (int, float) and math.isfinite(until)}

    def _save_cooldown(self):
        try:
            self.cooldown_path.parent.mkdir(parents=True, exist_ok=True)
            self.cooldown_path.write_text(json.dumps(self.cooldown), encoding="utf8")
        except OSError:
            pass    # 파일을 못 써도 메모리 값은 이 실행 동안 유지된다

    def _cooling_until(self, provider):
        until = self.cooldown.get(provider)
        return until if until and until > self.clock() else None

    def _cool(self, provider, reason, retry_at=None):
        """한도(rate_limited) · 안 됨(unavailable)이 난 공급자를 쉬게 한다. 이미 더 늦게까지 쉬는 중이면 줄이지 않는다."""
        now = self.clock()
        until = retry_at if retry_at else now + (COOL_LIMIT_SEC if reason == "rate_limited" else COOL_DOWN_SEC)
        with self.lock:
            self.cooldown[provider] = max(until, self.cooldown.get(provider, 0))
            self._save_cooldown()

    def _chain_ids(self, data, selected):
        """켜진 무료 사슬 — 옛 파일(free_chain 없음)은 고른 무료 모델 하나짜리 사슬. 무료가 아니면 사슬 없음."""
        if not selected or not selected.free:
            return []
        ids = []
        raw = data.get("free_chain")
        for item in raw if isinstance(raw, list) else []:
            if item in FREE_PROVIDERS and item not in ids:
                ids.append(item)
        return ids or [provider_of(selected)]

    def _usable(self, provider):
        """사슬에서 쓸 수 있는 공급자인가 — 키 없는 Kilo 는 늘, 오픈라우터는 저장된 키가 있어야."""
        selection = free_selection(provider)
        if selection.keyless:
            return True
        try:
            return bool(self._key(selection))
        except Exception:
            return False

    def _pick(self, data, selected):
        """이 판이 시작할 공급자 — 사슬 순서대로 쓸 수 있고 쉬는 중이 아닌 첫 것. (선택, 까닭) · 없으면 (None, 까닭)."""
        skipped_cooling = False
        for provider in self._chain_ids(data, selected):
            if not self._usable(provider):
                continue
            if self._cooling_until(provider):
                skipped_cooling = True
                continue
            return free_selection(provider), ""
        return None, "free_all_limited" if skipped_cooling else "auth"

    def _key_info_cached(self):
        return self._key_info[1] if self._key_info else None

    def refresh_openrouter_key_info(self, force=False):
        """오픈라우터 키의 한도 · 사용량 · 무료 계정 여부(GET /api/v1/key, 12-07 공식 문서 확인). 5분 안에는 다시 묻지 않는다.

        실패하면 None(1분 뒤 다시). 키는 헤더로만 보내고 어디에도 남기지 않는다."""
        with self.lock:
            now = self.clock()
            if self._key_info and not force and now - self._key_info[0] < (KEY_INFO_TTL if self._key_info[1] else KEY_INFO_FAIL_TTL):
                return self.status()
            try:
                key = self._key(Selection(OPENROUTER, DEFAULT_MODEL, False))
            except Exception:
                self._key_info = None
                return self.status()
        info = None
        try:
            with self._client() as client:
                reply = client.get(KEY_INFO_URL, headers={"Authorization": "Bearer " + key}, timeout=httpx.Timeout(8, connect=5))
                body = reply.json() if reply.status_code == 200 else None
            data = body.get("data") if isinstance(body, dict) else None
            if isinstance(data, dict):
                tier = data.get("is_free_tier")
                info = {"limit": _number(data.get("limit")), "usage": _number(data.get("usage")),
                        "limit_remaining": _number(data.get("limit_remaining")),
                        "is_free_tier": tier if isinstance(tier, bool) else None, "checked_at": now}
                daily = data.get("free_model_daily_requests")
                if isinstance(daily, dict):
                    parts = {name: _number(daily.get(name), integer=True) for name in ("used", "limit", "remaining")}
                    if all(value is not None for value in parts.values()):
                        info["free_daily"] = parts
        except (httpx.HTTPError, ValueError, OSError, RecursionError):
            info = None
        with self.lock:
            self._key_info = (now, info)
            return self.status()

    def disconnect_openrouter(self):
        """저장된 오픈라우터 키를 이 PC 에서 지우고, 그 키가 필요한 켜짐(사슬의 오픈라우터 · 오픈라우터 유료 모델)을 끈다.

        오픈라우터 쪽 키는 그대로 있다 — 원격으로 폐기하지 않는다(화면이 폐기 주소를 안내)."""
        with self.lock:
            self.credentials.delete(Selection(OPENROUTER, DEFAULT_MODEL, False).credential)
            self._key_info = None
            if self.cooldown.pop("openrouter", None) is not None:
                self._save_cooldown()
            data, selected = self._read()
            if selected and data.get("enabled") is True:
                rest = [p for p in self._chain_ids(data, selected) if p != "openrouter"] if selected.free else []
                if rest:
                    first = free_selection(rest[0])
                    self._save({**{k: v for k, v in data.items() if k not in ("endpoint", "model", "custom")},
                                "free_chain": rest, **vars(first)})
                elif selected.free or selected.openrouter:
                    self._save({"enabled": False, **{n: data[n] for n in ("endpoint", "model", "custom") if n in data}})
            self.last_tool_model, self.tool_failures = None, 0
            return self.status()

    def _key(self, selected, supplied=None):
        if selected.keyless:
            # 키 없는 무료 길 — 손님 키가 있어도 그 서버에 보내지 않는다.
            return ""
        key = supplied or self.credentials.read(selected.credential)
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,1200}", key) or not learnable_value(key):
            raise ValueError("key_required")
        self.known.learn(key, "MODEL_API_KEY")
        # 주소와 모델 ID는 설정과 화면에 보인다. 여기에 키가 포함된 입력은 받지 않는다.
        if self.known.hide(selected.endpoint)[1] or self.known.hide(selected.model)[1]:
            raise ValueError("invalid_settings")
        return key

    def status(self):
        with self.lock:
            data, selected = self._read()
            ready = False
            chain = self._chain_ids(data, selected)
            if selected:
                try:
                    if selected.free:
                        # 사슬 중 하나라도 쓸 수 있으면 켜진 것 — 주 공급자의 키가 사라져도 나머지로 간다.
                        chain = [p for p in chain if self._usable(p)]
                        ready = bool(chain)
                        if not ready:
                            selected = None
                    else:
                        ready = selected.keyless or bool(self._key(selected))
                except Exception:
                    selected = None
            if not ready:
                chain = []
            try:
                has_openrouter_key = bool(self._key(Selection(OPENROUTER, DEFAULT_MODEL, False)))
            except Exception:
                has_openrouter_key = False
            return {"enabled": ready, "version": CONSENT_VERSION, "consented_at": data.get("consented_at") if ready else None,
                    "selection": vars(selected) if selected else None, "recommendations": [
                        dict(id=model, name=name, input=price, cached=cached, output=out)
                        for model, name, price, cached, out in RECOMMENDATIONS],
                    "free_models": [dict(id=model, name=name, provider="kilo" if endpoint == KILO else "openrouter",
                                         needs_key=needs) for model, name, endpoint, needs in FREE_MODELS],
                    "has_openrouter_key": has_openrouter_key,
                    # (12-07) 무료 사슬: 켜진 순서 · 공급자별 쉬는 시각(epoch 초 · 없으면 null) · 오픈라우터 키 정보(캐시 · 없으면 null)
                    "free_chain": chain,
                    # (12-07) 「데우는 동안 무료가 메우기」 — 켜져 있으면 무료는 로컬이 준비될 때까지만 쓴다(기본 꺼짐 · 사람이 따로 켬).
                    "warm_bridge": bool(ready and selected and selected.free and data.get("warm_bridge") is True),
                    # (12-08) 긴 페이지 구간 고르기 — 무료 모델이 목차에서 필요한 구간 번호만 고르고, 읽기는 이 PC 가 한다(기본 꺼짐).
                    "section_helper": bool(ready and selected and selected.free and data.get("section_helper") is True),
                    "free_cooldowns": {name: self._cooling_until(name) for name in FREE_PROVIDERS},
                    "openrouter_key_info": self._key_info_cached() if has_openrouter_key else None}

    def save_openrouter_key(self, key):
        """오픈라우터 로그인(OAuth)으로 받은 키를 보안 저장소에. 켜기는 사람이 동의하고 누를 때 따로 한다."""
        with self.lock:
            selected = Selection(OPENROUTER, DEFAULT_MODEL, False)
            self.credentials.write(selected.credential, self._key(selected, key))

    def configure(self, body):
        with self.lock:
            if "warm_bridge" in body and not {"enabled", "chain", "model", "custom", "endpoint"} & set(body):
                return self._set_bridge(body["warm_bridge"])    # 메우기 스위치만 — 무료를 켜거나 동의하지 않는다
            if "section_helper" in body and not {"enabled", "chain", "model", "custom", "endpoint"} & set(body):
                return self._set_switch("section_helper", body["section_helper"])    # 구간 고르기 스위치만
            if body.get("enabled") is False:
                data, _ = self._read()
                # 이전 키는 재시작 뒤에도 가린다. 동의 기록은 지워 전송을 막는다.
                self._save({"enabled": False, **{name: data[name] for name in ("endpoint", "model", "custom") if name in data}})
            else:
                chain = body.get("chain")
                if chain is not None:
                    # 무료 사슬 — 공급자 이름의 순서 있는 목록. 동의한 것만 · 쓸 수 없는 것(키 없는 오픈라우터)은 못 넣는다.
                    if (not isinstance(chain, list) or not 1 <= len(chain) <= len(FREE_PROVIDERS) or len(set(map(str, chain))) != len(chain)
                            or any(item not in FREE_PROVIDERS for item in chain)):
                        raise ValueError("invalid_settings")
                    selected = free_selection(chain[0])
                    _consent(body, selected=selected)
                    for provider in chain:
                        member = free_selection(provider)
                        key = self._key(member, body.get("key") if provider == "openrouter" else None)
                        if body.get("key") and not member.keyless:
                            self.credentials.write(member.credential, key)
                    if body.get("enabled") is not True:
                        raise ValueError("invalid_settings")
                else:
                    selected = _selection(body)
                    _consent(body, selected=selected)
                    key = self._key(selected, body.get("key"))
                    if body.get("enabled") is not True:
                        raise ValueError("invalid_settings")
                    if body.get("key") and not selected.keyless:
                        self.credentials.write(selected.credential, key)
                    chain = [provider_of(selected)] if selected.free else None
                # 사람이 켜 둔 메우기 스위치는 무료 사슬을 고쳐도 그대로 — 무료가 아닌 모델로 바꾸면 사라진다.
                kept = self._read()[0].get("warm_bridge") is True and selected.free
                kept_pick = self._read()[0].get("section_helper") is True and selected.free
                self._save({"enabled": True, "consent_version": CONSENT_VERSION,
                            "consented_at": time.time(), **({"free_consent": True, "free_chain": chain} if selected.free else {}),
                            **({"warm_bridge": True} if kept else {}), **({"section_helper": True} if kept_pick else {}),
                            **vars(selected)})
                self._key_info = None
            self.last_tool_model, self.tool_failures = None, 0
            return self.status()

    def _client(self):
        return httpx.Client(trust_env=False, verify=_tls(), follow_redirects=False, transport=self.transport,
                            timeout=httpx.Timeout(45, connect=6, pool=6))

    def free_on(self):
        """지금 설정이 무료 모델로 일하나(켜짐 · 무료 선택) — 「무료 우선」에서도 개인 · 코드 일은 PC 로 돌리려고 런타임이 묻는다(12-07)."""
        with self.lock:
            _data, selected = self._read()
        return bool(selected and selected.free)

    def bridge_on(self):
        """「데우는 동안 무료가 메우기」(12-07)가 켜져 있나 — 무료 동의가 저장돼 있고 무료가 켜져 있고, 사람이 따로 스위치를 켠 때만."""
        with self.lock:
            data, selected = self._read()
        return bool(selected and selected.free and data.get("warm_bridge") is True)

    def _set_bridge(self, value):
        """메우기 스위치. 켜기는 **이미 저장된** 무료 동의가 있을 때만 — 코드가 대신 동의하거나 무료를 켜지 않는다."""
        return self._set_switch("warm_bridge", value)

    def _set_switch(self, name, value):
        """무료 위에 얹는 따로 스위치(메우기 · 구간 고르기). 켜기는 **이미 저장된** 무료 동의가 있을 때만."""
        if type(value) is not bool:
            raise ValueError("invalid_settings")
        data, selected = self._read()
        if value:
            if not (selected and selected.free and data.get("free_consent") is True):
                raise ValueError("free_consent_required")
            self._save({**data, name: True})
        elif data.get(name) is not None:
            self._save({key: item for key, item in data.items() if key != name})
        self.last_tool_model, self.tool_failures = None, 0
        return self.status()

    def section_helper_on(self):
        """「긴 페이지 구간 고르기」(12-08)가 켜져 있나 — 무료가 켜져 있고 사람이 따로 스위치를 켠 때만."""
        with self.lock:
            data, selected = self._read()
        return bool(selected and selected.free and data.get("section_helper") is True)

    def pick_sections(self, request, previews):
        """무료 모델에게 「이 요청에 필요한 구간 번호」만 묻는다 (12-08 대표 「로컬과 클라우드가 시너지」).

        보내는 것: 요청 글 · 구간마다 번호 · 첫 줄 · 앞 200자(공개 페이지). 본문 전체는 안 보낸다. 받는 것: 번호뿐 — 숫자 · 사실은
        이 PC 가 원문 구간에서 읽는다(무료 모델이 지어내도 근거로 안 쓴다). 못 받으면 None(이 PC 가 요청어로 고르는 옛 길).
        """
        if not self.section_helper_on():
            return None
        running = _job.get()
        if running is not None and not running.local_only:
            # 12-09 대표 확인 중 발견: 이 판은 무료 모델이 맡아 페이지를 통째로 읽는다(무료 우선 · 메우기 판) — 고르기는
            # 「이 PC 모델이 읽는 판」의 덤이다. 여기서 부르면 쓸데없는 바깥 호출만 하나 더 나간다. 한도가 차서 로컬로
            # 넘어간 판(local_only)은 다시 이 PC 가 읽으니 부른다.
            return None
        with self.lock:
            data, selection = self._read()
            picked, _why = self._pick(data, selection)
        if picked is None:
            return None
        try:
            key = self._key(picked)
        except Exception:  # noqa: BLE001
            return None
        listing = "\n".join(f"{n}. {first} — {preview}" for n, first, preview in previews)
        body = {"messages": [
            {"role": "system", "content": "You select sections. Reply with section numbers only, comma-separated, "
                                          "most useful first. No other text."},
            {"role": "user", "content": f"Request:\n{str(request)[:1500]}\n\nSections:\n{listing[:12000]}\n\n"
                                        "Which sections are needed for the request?"},
        ], "max_tokens": PICK_MAX_TOKENS, "temperature": 0}
        if picked.openrouter:
            body["reasoning"] = {"enabled": False}
        started = time.monotonic()
        try:
            with httpx.Client(trust_env=False, verify=_tls(), follow_redirects=False, transport=self.transport,
                              timeout=httpx.Timeout(20, connect=5, pool=5)) as client:
                reply = self._request(client, picked, key, body)
        except ApiError as exc:
            if str(exc) == "rate_limited":
                with self.lock:
                    self._cool(provider_of(picked), "rate_limited", getattr(exc, "retry_at", None))
            return None
        except Exception:  # noqa: BLE001 — 고르기는 덤이다
            return None
        try:
            text = str(_message(reply, None).get("content") or "")
        except Exception:  # noqa: BLE001
            return None
        valid = {n for n, _first, _preview in previews}
        chosen = list(dict.fromkeys(int(item) for item in re.findall(r"\d+", text) if int(item) in valid))
        self.last_pick = {"model": picked.model, "sec": round(time.monotonic() - started, 2), "chosen": chosen[:20]}
        return chosen or None

    @contextmanager
    def job(self, job_id, notify, place=""):
        """판 하나의 모델 자리. place: ""(설정을 따름) · "local"(이 PC 모델로만) · "free"(켜 둔 무료 모델일 때만 API)
        · "free_bridge"(메우기 스위치가 켜져 있을 때만 — 런타임이 「로컬 앞부분이 차갑다」고 보고 고른 판).

        (12-07) 맡긴 바깥 AI 가 고른 자리다. 호스트가 대신 켜거나 동의를 기록하지 않는다 — 무료가 안 켜져 있으면 로컬로 한다.
        yield 하는 dict 에 실제로 일한 자리가 남는다(place 를 준 판만): used("free"|"free_bridge"|"local") · note.
        메우기 스위치가 켜져 있으면(무료는 **데우는 동안만**) 「free_bridge」 · 「free」 가 아닌 판은 늘 로컬이다.
        """
        place = place if place in ("local", "free", "free_bridge") else ""
        report = {"requested": place} if place else {}
        if place == "local":
            report["used"] = "local"
            yield report
            return
        with self.lock:
            data, selection = self._read()
        bridge_mode = bool(selection and selection.free and data.get("warm_bridge") is True)
        if place == "free_bridge":
            report["used"] = "local"
            if not bridge_mode:
                report["note"] = "bridge_not_enabled"
                notify("bridge_not_enabled")
                yield report
                return
        elif bridge_mode and place != "free":
            # 따로 스위치: 무료는 「데우는 동안」에만 쓴다 — 런타임이 고르지 않은 판은 로컬(판 단위 · 도중에 바꾸지 않는다).
            yield report
            return
        if place == "free":
            report["used"] = "local"
            if not (selection and selection.free):
                report["note"] = "free_not_enabled"
                notify("free_not_enabled")
                yield report
                return
        if not selection:
            yield report
            return
        provider = ""
        if selection.free:
            # (12-07 무료 사슬) 사슬에서 쉬는 중이 아닌 첫 공급자로 시작한다. 이 판은 끝까지 그 공급자 — 도중에 바꾸지 않는다
            # (한 대화 안에서 모델이 바뀌면 일이 흔들린다 · 한도가 차면 이 판은 로컬로 마치고 다음 판이 다음 공급자로 시작).
            with self.lock:
                picked, why = self._pick(data, selection)
            if picked is None:
                report["provider"] = "local"
                report["note"] = why
                notify(why)
                yield report
                return
            selection, provider = picked, provider_of(picked)
        try:
            client = self._client()
        except (OSError, ValueError, httpx.HTTPError):
            notify("unavailable")
            if report:
                report["note"] = "unavailable"
            yield report
            return
        session = sha256(("sonjari:" + job_id).encode()).hexdigest()[:32]
        if place == "free_bridge":
            report["bridged"] = True      # 런타임이 「무료로 메우는 판이 돌고 있음」을 알아 로컬 데우기를 이어 가게 한다
        with client:
            token = _job.set(Job(self, selection, data["consented_at"], job_id, notify, session, client,
                                 provider=provider, report=report))
            try:
                yield report
            finally:
                _job.reset(token)

    def _request(self, client, selected, key, body, *, job=None):
        if selected.openrouter:
            # 유료는 기록 금지 · 즉시 삭제 공급자만. 무료 모델은 그런 공급자가 거의 없어 그 조건이면 아예 안 불린다 —
            # 무료는 「기록 · 학습될 수 있음」 동의(free_consent)를 받은 경우에만 조건을 뺀다.
            body["provider"] = ({"require_parameters": True} if selected.free
                                else {"data_collection": "deny", "zdr": True, "require_parameters": True})
            if job:
                body["session_id"] = job.session
        body = self.known.for_storage({"model": selected.model, **body})
        headers = {"Authorization": "Bearer " + key} if key else {}
        if selected.openrouter or selected.keyless:
            # 앱 이름만 — 사용자 · 경로 같은 것은 넣지 않는다.
            headers.update({"HTTP-Referer": "https://sonjari.com", "X-Title": "Sonjari"})
        started = time.monotonic()
        first_byte = None
        response = None
        status = None
        seen = {}
        try:
            with client.stream("POST", selected.endpoint, headers=headers, json=body) as reply:
                first_byte = time.monotonic() - started
                status = reply.status_code
                seen = {name: reply.headers.get(name) for name in ("retry-after", "x-ratelimit-reset")}
                if status not in {200, 400, 422, 429}:
                    raise ApiError({401: "auth", 402: "credits", 403: "auth"}.get(status, "unavailable"))
                raw = bytearray()
                for chunk in reply.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_REPLY_BYTES or time.monotonic() - started > 90:
                        raise ApiError("unavailable")
            response = json.loads(raw)
            if not isinstance(response, dict):
                response = None
                raise ApiError("unavailable")
            if status != 200 or isinstance(response.get("error"), dict):
                reason = _api_error(response.get("error"), bool(body.get("tools")))
                # 429 는 「잔액 없음」(insufficient_quota)일 수도 있다 — 그게 아니면 무료 한도(Kilo IP 당 시간 200 ·
                # 오픈라우터 무료 하루 50)를 다 쓴 것. 「연결 안 됨」과 구분해 알린다.
                failure = ApiError("rate_limited" if status == 429 and reason not in {"credits", "auth"} else reason)
                if str(failure) == "rate_limited":
                    failure.retry_at = _reset_at(seen, response, self.clock())    # 무료 사슬이 언제까지 쉴지(없으면 한 시간)
                raise failure
            return response
        except (httpx.HTTPError, ValueError, RecursionError):
            raise ApiError("unavailable") from None
        finally:
            if job:
                self._receipt(job, response, first_byte, time.monotonic() - started, status)

    def _receipt(self, job, payload, first_byte, elapsed, status):
        from .ollama import append_model_call

        usage = (payload or {}).get("usage")
        usage = usage if isinstance(usage, dict) else {}
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        row = {"place": "api", "model": job.selection.model, "job_id": job.id, "http_status": status,
               "first_byte_sec": round(first_byte, 3) if first_byte is not None else None,
               "elapsed_sec": round(elapsed, 3), "prompt_tokens": _number(usage.get("prompt_tokens"), integer=True),
               "eval_tokens": _number(usage.get("completion_tokens"), integer=True),
               "cached_tokens": _number(cached, integer=True),
               "cost_usd": _number(usage.get("cost")) if job.selection.openrouter else None}
        try:
            append_model_call(self.path.parent, self.known.for_storage(row))
        except (OSError, ValueError):
            pass

    def probe(self, body):
        selected = _selection(body)
        _consent(body, selected=selected)
        key = self._key(selected, body.get("key"))
        with self._client() as client:
            text = {"messages": [{"role": "user", "content": "Reply with OK."}], "max_tokens": 64}
            if selected.openrouter:
                text["reasoning"] = {"enabled": False}
            reply = self._request(client, selected, key, text)
            text_ok = bool(_message(reply, None)["content"])
            tool = {"messages": [{"role": "user", "content": "Call the check function with no arguments."}],
                    "tools": [PROBE_TOOL], "max_tokens": 128,
                    "tool_choice": {"type": "function", "function": {"name": "check"}}}
            if selected.openrouter:
                tool["reasoning"] = {"enabled": False}
            try:
                reply = self._request(client, selected, key, tool)
                calls = _message(reply, [PROBE_TOOL]).get("tool_calls", [])
                tool_ok = len(calls) == 1 and calls[0]["function"]["arguments"] == {}
            except ApiError as exc:
                if str(exc) not in {"tools", "unavailable"}:
                    raise
                tool_ok = False
            return {"text": text_ok, "tools": tool_ok}


def _next_free(owner, job):
    """판 도중 한도가 난 뒤 이어 갈 사슬의 다음 무료 공급자 — 설정이 그대로이고(켜짐 · 같은 동의) 쉬지 않는 것만. 없으면 None."""
    try:
        with owner.lock:
            data, selected = owner._read()
            if selected is None or not selected.free or data.get("consented_at") != job.consent_time:
                return None
            picked, _why = owner._pick(data, selected)
    except Exception:  # noqa: BLE001 — 못 고르면 로컬로(지금까지와 같다)
        return None
    if picked is None or provider_of(picked) == job.provider:
        return None
    return picked


def chat(messages, *, tools, role, temperature, think=False, num_predict=None, on_chunk=None):
    job = _job.get()
    if not job or job.local_only or role not in {"chat", "code"}:
        return None
    try:
        owner = job.owner
        with owner.lock:
            data, selected = owner._read()
            if data.get("consented_at") != job.consent_time or selected is None or not (
                    selected == job.selection or (job.provider and job.provider in owner._chain_ids(data, selected))):
                # 설정이 바뀌었다(꺼짐 · 동의 다시 · 사슬에서 빠짐) — 이 판은 로컬로. 사슬 안 다른 공급자가 주인이어도 시작한 공급자가 남아 있으면 계속.
                return None
            if job.key is None:
                try:
                    job.key = owner._key(job.selection)
                except Exception:
                    raise ApiError("auth") from None
        if any(item.get("images") for item in messages):
            return None
        body = {"messages": _wire_messages(messages, job.reasoning), "stream": False}
        if not job.selection.anthropic:
            body["temperature"] = temperature
        if job.selection.openrouter:
            body["reasoning"] = {"enabled": bool(think)}
        if num_predict is not None:
            body["max_tokens"] = max(1, int(num_predict))
        if tools:
            body["tools"] = tools
        payload = owner._request(job.client, job.selection, job.key, body, job=job)
        answer = owner.known.for_storage(_message(payload, tools))
        with owner.lock:
            if tools and answer.get("tool_calls"):
                owner.last_tool_model, owner.tool_failures = job.selection, 0
                details = payload["choices"][0]["message"].get("reasoning_details")
                if job.selection.openrouter and isinstance(details, list) and details:
                    # 후속 API 호출에만 이어 준다. 원문은 대화 기록과 호출 로그에 남기지 않는다.
                    turn = token_hex(12)
                    answer["_byok_reasoning"] = turn
                    job.reasoning[turn] = owner.known.for_storage(details)
    except (KeyError, TypeError, ValueError, ApiError) as exc:
        reason = str(exc) if isinstance(exc, ApiError) else "unavailable"
        if reason == "media":
            return None
        if reason == "tools":
            with owner.lock:
                if owner.last_tool_model != job.selection:
                    owner.last_tool_model, owner.tool_failures = job.selection, 0
                owner.tool_failures += 1
                if owner.tool_failures < 2:
                    return None
        if job.provider and reason in {"rate_limited", "unavailable"}:
            # 한도가 찬(또는 안 되는) 공급자는 쉬게 한다.
            owner._cool(job.provider, reason, getattr(exc, "retry_at", None))
            # 12-07 대표: 판 도중이라도 사슬의 다음 무료 공급자로 이어 간다 — Kilo 무료와 오픈라우터 무료는 같은 Nemotron 3 Ultra 라
            # 이어 가도 모델이 그대로다. 로컬로 떨어지는 것이 오히려 모델이 바뀌는 것(맥처럼 로컬이 느린 손님에겐 가장 아프다).
            # 다음 공급자도 막혀 있으면 그때 로컬. 쉬게 한 공급자는 다시 고르지 않으므로 사슬 길이만큼만 넘어간다.
            nxt = _next_free(owner, job)
            if nxt is not None:
                old = job.provider
                job.selection, job.provider, job.key, job.reasoning = nxt, provider_of(nxt), None, {}
                job.report.setdefault("switched", []).append([old, job.provider])
                job.notify("free_switched")
                return chat(messages, tools=tools, role=role, temperature=temperature, think=think,
                            num_predict=num_predict, on_chunk=on_chunk)
        job.local_only = True
        if job.report or job.provider:
            job.report["note"] = reason
            if job.report.get("used") in ("free", "free_bridge"):
                job.report["used"] = "mixed"   # 앞은 무료 · 뒤는 로컬 — 「다 클라우드로 했다」고 말하지 않는다
            job.report.pop("bridged", None)    # 이제 로컬 모델을 쓴다 — 데우기를 쉬어야 한다
            if job.provider:
                job.report["provider"] = job.provider if job.answered else "local"
        job.notify(reason)
        return None
    job.answered = True
    if job.provider:
        job.report["provider"] = job.provider
    if job.report.get("requested") in ("free", "free_bridge"):
        job.report["used"] = job.report["requested"]
    if on_chunk:
        # 가리기 전에는 주지 않는다. 응답 중간에 키가 나뉘어 오면 일부가 화면에 남을 수 있다.
        on_chunk(answer)
    return answer
