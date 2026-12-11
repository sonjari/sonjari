"""Ollama HTTP contract for a single local llama-server. No Strata process control."""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import json
import logging
import os
import re
import shutil
import socket
import threading
import time
import urllib.error
import urllib.request

from . import engine_http
from collections import OrderedDict, deque
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

MODEL = "qwen4-35b-a3b"
BRIDGE_URL = "http://127.0.0.1:11437"


def private_engine(config):
    return str(getattr(config, "ollama_base_url", "")).rstrip("/") == BRIDGE_URL

MANAGED = re.compile(r"front-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-zA-Z_.-]+\.bin\Z")
LOG = logging.getLogger(__name__)
SHORT_REQUEST_BYTES = 8192
PRELOAD_MIN_BYTES = 512 * 1024**2
# Four distinct prefixes covered the observed native prompt-cache working set across mode switches.
# After two minutes a hidden native entry is too uncertain to defer a cold prime.
RECENT_FULL_LIMIT = 4
RECENT_FULL_SECONDS = 120.0
#: 디스크에 남기는 앞부분 저장본 수(한 개 0.1~2GB). 저장 전에 디스크 여유 10GB 를 따로 본다(`_save`).
SAVED_FRONTS_KEEP = 6
#: 「느린 상태로 굳은 엔진」 판정(`stale_reads` · 12-07). 새로 읽은 토큰이 이만큼 넘는 차가운 읽기만 재고,
#: 혼자 돈 마지막 둘이 모두 이 엔진 최고 속도의 1/3 아래면 굳었다고 본다. 최고 속도를 아직 못 쟀으면(이만큼도 안 됨) 판정하지 않는다.
STALE_READ_TOKENS = 8192
STALE_READS = 2
STALE_RATIO = 1 / 3
STALE_BEST_FLOOR = 400.0


@lru_cache(maxsize=1)
def codec():
    # 12-09: 변환 코드는 패키지 안(`ollama_bridge.py`)에 있다 — 스토어 · 맥 판에는 `scripts/` 가 없어 예전 경로로는 엔진 다리가 못 떴다.
    path = Path(__file__).resolve().with_name("ollama_bridge.py")
    spec = importlib.util.spec_from_file_location("_engine_ollama_codec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def one_front_enabled() -> bool:
    """생각 끔 호출도 켬과 같은 앞부분으로 그리나(`JARVIS_ENGINE_ONE_FRONT` · 기본 켬 · 12-08)."""
    try:
        from .config import setting

        return str(setting("JARVIS_ENGINE_ONE_FRONT", "1")).strip().lower() not in {"0", "false", "off", "no"}
    except Exception:  # noqa: BLE001
        return True


def engine_request(body, *, model=MODEL):
    messages = body["messages"]
    # Observe the first model delta even for Ollama callers that want a single JSON reply.
    req = codec().to_openai_request({**body, "messages": messages}, stream=True)
    kwargs = req.setdefault("chat_template_kwargs", {})
    if body.get("think") is False and one_front_enabled():
        # 12-08: 템플릿은 첫 줄에 「Reasoning effort is set to off/high」를 그린다 — 끔 · 켬 앞부분이 46번째 글자부터 갈려
        # 칸 둘에 같은 대화를 두 벌 쌓았고(쌍 데우기), 칸들이 창 하나를 같이 써 쓰기가 매 토큰 두 벌을 훑었다(초당 48 → 비우면 106).
        # 끔도 켬 템플릿으로 그리고 생각만 0토큰으로 막는다 — 엔진 실측: 생각 0자 · 같은 도구 호출 · 토큰 +2.
        kwargs.pop("enable_thinking", None)
        req["reasoning_budget_tokens"] = 0
        req["reasoning_budget_message"] = "\n"
    if body.get("think") is not False:
        effort = req.pop("reasoning_effort", None) or body.get("reasoning_effort")
        if effort:
            # The shipped template supports off/low/high/xhigh. Its enabled default is high.
            kwargs["reasoning_effort"] = "high" if effort == "medium" else effort
    if one_front_enabled() and kwargs.get("reasoning_effort", "high") == "high":
        # 표식(`front_key`)도 같게 — 템플릿 기본이 high 라 그린 글은 같아도, 칸이 적혔나 · 비었나로 표식이 갈려 칸 둘에 두 벌이 쌓였다
        # (12-08 실제 판 0fdb4c9a: 켬 `think:"medium"`→high 를 적고 끔은 비워 표식 둘 · 칸 0 9만 6천 + 칸 1 7만 3천).
        kwargs["reasoning_effort"] = "high"
    if isinstance(body.get("preserve_thinking"), bool):
        kwargs["preserve_thinking"] = body["preserve_thinking"]
    if one_front_enabled() and kwargs.get("reasoning_effort") == "high":
        # 끔(`preserve_thinking: False`)은 지난 답의 생각을 `<think></think>` 로 지우고 그려, 켬과 대화 중간부터 글이 갈렸다(엔진 그리기로 확인).
        # 같은 칸에 켬이 이미 읽어 둔 글이라 끔이 지난 생각을 함께 읽어도 다시 읽는 값은 거의 없다.
        kwargs["preserve_thinking"] = True
    if not kwargs:
        del req["chat_template_kwargs"]
    resume = body.get("_sonjari_thinking_resume")
    if isinstance(resume, str) and resume and body.get("think") is not False:
        # b12973의 샘플러가 이 글을 생각 끝 표식 앞에 넣는다. 템플릿과 프롬프트는 건드리지 않는다.
        # 예산 메시지도 특수 토큰으로 파싱되므로 생성된 글 안의 표식을 무력화한다.
        req["reasoning_budget_tokens"] = 0
        req["reasoning_budget_message"] = "\n" + resume[-2000:].replace("<", "＜") + "\n"
    for src, dst in zip(messages, req["messages"]):
        if src.get("role") == "assistant" and src.get("thinking"):
            dst["reasoning_content"] = src["thinking"]
    req["model"] = model
    return req


def front_key(request):
    systems = []
    for msg in request["messages"]:
        if msg["role"] != "system":
            break
        systems.append(msg)
    components = [
        systems,
        request.get("tools", []),
        request.get("chat_template_kwargs"),
        request.get("reasoning_effort"),
    ]
    # Preserve order inside schemas as well as in the tools list.
    return hashlib.sha256(json.dumps(components, ensure_ascii=False).encode()).hexdigest()[:32]


def tools_prefix_key(request):
    # The shipped Qwen template renders reasoning effort and tools before system text.
    return front_key({**request, "messages": [{"role": "system", "content": ""}]})


@dataclass
class Slot:
    tools_prefix: str = ""
    key: str = ""
    used: float = 0
    order: int = 0
    busy: bool = False
    dirty: bool = False
    pending: str = ""
    warm: bool = False


class EngineBridge:
    def __init__(self, upstream, data, model_sha, build, kv, context, slots, *, size=0, cache_dir=None,
                 model=MODEL, family="qwen4exp", ram_swap=False):
        self.upstream = upstream
        #: 12-10 시험 스위치 — 참이면 칸 교대 때 디스크 저장 · 되살리기를 건너뛰고 엔진 램 캐시에 맡긴다
        #:   (`engine_runtime.ram_swap_enabled` · 램 캐시가 켜진 엔진에서만). 쉬는 틈 저장(`checkpoint`)은 그대로 — 재시작 예비.
        self.ram_swap = bool(ram_swap)
        #: 이번 엔진 실행 중 칸에 올라온 적 있는 앞부분 — 이것만 램 캐시에 있을 수 있다. 처음 보는 앞부분(재시작 직후 등)은
        #:   디스크 예비에서 되살린다(12-10 운영 첫 데우기: 스위치만 보고 디스크를 건너뛰어 1.9만 토큰을 처음부터 읽었다).
        self.ram_seen: set[str] = set()
        self.model, self.family = model, family
        self.data = Path(data)
        self.folder = Path(cache_dir) if cache_dir is not None else self.data / "engine_slots"
        self.folder.mkdir(parents=True, exist_ok=True)
        if not re.fullmatch("[a-f0-9]{16}", model_sha) or not re.fullmatch("[A-Za-z0-9_.-]+", build):
            raise ValueError("invalid cache identity")
        self.identity = f"-{model_sha}-{build}-{kv}-{context}.bin"
        self.projector_loaded = False
        self.text_only = self.data / "engine_text_only.flag"
        self.size = size
        self.vram = 0
        # 엔진 카드 전용 몫의 기준과 밀린 양(MiB) — 감시(`engine_runtime._look_card_push`)가 채운다.
        self.dedicated_base_mib = None
        self.pushed_mib = 0
        self.context = context
        self.slots = [Slot() for _ in range(slots)]
        self.condition = threading.Condition()
        self.foreground = 0
        self.sequence = 0
        self.prime_cancelled = threading.Event()
        self.prime_socket = None
        self.probe_slots = set()
        self.probe_incomplete = None
        self.closed = False
        self.log_lock = threading.Lock()
        self.disk_lock = threading.Lock()
        self.preload_s = 0.0
        self.preloaded_slots = 0
        self.mode_ticket = self.mode_active = self.mode_prefix = ""
        self.mode_deadline = 0.0
        self.prime_running = False
        self.last_large_foreground = ""
        self.recent_full = OrderedDict()
        # 엔진이 일한 구간(시작 · 끝 · 큰 읽기면 토큰 수와 초)과 이 엔진의 최고 읽기 속도 — `stale_reads` 가 본다.
        self.spans = deque(maxlen=64)
        self.best_read_rate = 0.0
        self._prune()

    def size_vram(self):
        """`/api/ps` 의 카드 몫 — **엔진이 정한 배치 그대로면 파일 크기와 같다**(비율 1.0 · 12-07 대표).

        엔진은 일부(줄 임베딩)를 일부러 램에 둔다. 그것까지 「카드 밖」으로 세면 Qwen4 는 늘 84% 라
        「일부가 그래픽카드에 안 들어가 느릴 수 있다」가 판마다 떴다. 이제 다른 프로그램 때문에 윈도우가 민 몫만 뺀다.
        """
        base = self.dedicated_base_mib or 0
        if not self.size:
            return self.vram
        if not base or not self.pushed_mib:
            return self.size
        kept = max(0.0, (base - self.pushed_mib) / base)
        return int(self.size * kept)

    def capabilities(self):
        caps = ["completion", "tools", "thinking"]
        if self.projector_loaded and not self.text_only.exists():
            caps.append("vision")
        return caps

    def set_picture_input(self, enabled):
        previous = "vision" in self.capabilities()
        if enabled:
            if not self.projector_loaded:
                raise ValueError("projector_unavailable")
            self.text_only.unlink(missing_ok=True)
        else:
            self.text_only.touch()
        if bool(enabled) != previous:
            self.set_mode_ticket("")

    def probe_projector(self):
        try:
            with self._open("/props", timeout=3) as response:
                return json.load(response)["modalities"]["vision"] is True
        except (KeyError, TypeError, OSError, ValueError):
            return False

    def _prune(self, keep=()):
        files = []
        for path in self.folder.iterdir():
            if MANAGED.fullmatch(path.name):
                if path.name.endswith(self.identity):
                    files.append(path)
                else:
                    path.unlink(missing_ok=True)
            elif path.name.endswith(".partial") and MANAGED.fullmatch(path.name[:-8]):
                path.unlink(missing_ok=True)
        files.sort(key=lambda p: (p in keep, p.stat().st_mtime_ns), reverse=True)
        # 12-07: 4 → 6. PC 몫(생각 켬 · 끔 둘 + 모드 하나)에 짝지은 맥 몫(둘)이 들어가면 4 로는 서로 밀어냈다.
        for path in files[SAVED_FRONTS_KEEP:]:
            path.unlink(missing_ok=True)

    def _open(self, path, body=None, timeout=900):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(self.upstream + path, data, {"Content-Type": "application/json"})
        return engine_http.urlopen(req, timeout=timeout)

    def ready(self):
        try:
            with self._open("/health", timeout=2) as response:
                return json.load(response).get("status") == "ok"
        except (ValueError, OSError):
            return False

    def window_matches(self, expected):
        """자동 배치 후보가 설정한 창을 실제로 내놓는지 본다."""
        try:
            with self._open("/slots", timeout=3) as response:
                slots = json.load(response)
            return len(slots) == len(self.slots) and all(slot["n_ctx"] == expected for slot in slots)
        except (KeyError, TypeError, ValueError, OSError):
            return False

    def probe_generation(self):
        """빈 슬롯 한 곳에서 생성 확인. 건너뜀은 None, 실제 확인 실패는 False."""
        with self.condition:
            if self.closed or self.foreground or any(slot.busy for slot in self.slots):
                return None
            candidates = [i for i, slot in enumerate(self.slots) if not (slot.key or slot.warm or slot.dirty)]
            if not candidates:
                return None
        try:
            with self._open("/slots", timeout=2) as response:
                native = json.load(response)
            with self.condition:
                if self.closed or self.foreground or any(slot.busy for slot in self.slots):
                    return None
                active = {row["id"] for row in native if row["is_processing"]}
                if active:
                    return False if active == {self.probe_incomplete} else None
                # 공유 KV가 꽉 차면 유휴 비우기 옵션과 별개로 서버가 슬롯을 회수할 수 있다.
                count = {row["id"]: row.get("n_prompt_tokens") for row in native}
                if any(i not in count or (slot.key and count[i] is None)
                       for i, slot in enumerate(self.slots)):
                    return None
                if sum(n or 0 for n in count.values()) + 512 >= self.context:
                    return None
                index = None
                for candidate in reversed(candidates):
                    tokens = count[candidate] or 0
                    probe_only = candidate in self.probe_slots and tokens <= 32
                    if not self.slots[candidate].key and (tokens == 0 or probe_only):
                        index = candidate
                        break
                if index is None:
                    return None
                slot = self.slots[index]
                slot.busy = True
                self.probe_slots.add(index)
                self.probe_incomplete = index
            try:
                request = {"id_slot": index, "prompt": "1 + 1 =", "n_predict": 1,
                           "cache_prompt": False, "ignore_eos": True, "stream": False}
                with self._open("/completion", request, timeout=5) as response:
                    result = json.load(response)
                ok = result.get("tokens_predicted") == 1
                if ok:
                    self.probe_incomplete = None
                return ok
            finally:
                with self.condition:
                    slot.busy = False
                    self.condition.notify_all()
        except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError):
            return False

    @contextmanager
    def completion(self, req, prime):
        if not prime:
            with self._open("/v1/chat/completions", req) as response:
                yield response
            return
        url = urlsplit(self.upstream)
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=300)
        try:
            conn.connect()
            with self.condition:
                if self.prime_cancelled.is_set():
                    raise InterruptedError("foreground arrived")
                self.prime_socket = conn.sock
            conn.request(
                "POST", "/v1/chat/completions", json.dumps(req).encode(), {"Content-Type": "application/json"}
            )
            with conn.getresponse() as response:
                if response.status != 200:
                    raise OSError("prime failed")
                yield response
        except (OSError, http.client.HTTPException) as exc:
            if self.prime_cancelled.is_set():
                raise InterruptedError("foreground arrived") from exc
            raise
        finally:
            with self.condition:
                self.prime_socket = None
            conn.close()

    def _cancel_prime(self):
        self.prime_cancelled.set()
        if self.prime_socket is not None:
            try:
                self.prime_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # The upstream already closed it.

    def set_mode_ticket(self, ticket):
        with self.condition:
            if self.prime_running and self.mode_active != ticket:
                self._cancel_prime()
            self.mode_ticket = ticket
            self.mode_prefix = ""
            self.mode_deadline = time.monotonic() + 45
            self.condition.notify_all()

    def forget_mode_ticket(self, ticket):
        with self.condition:
            if self.mode_ticket == ticket:
                self.mode_ticket = self.mode_prefix = ""
                self.mode_deadline = 0
                self.condition.notify_all()

    def action(self, index, action, filename):
        started = time.monotonic()
        try:
            with self._open(f"/slots/{index}?action={action}", {"filename": filename}, timeout=30) as response:
                result = json.load(response)
        finally:
            # 저장 · 되살리기도 엔진을 멈춰 세운다 — 그동안 돈 읽기는 「혼자 돈 읽기」가 아니다(`stale_reads`).
            self._busy_span(started, time.monotonic())
        count = "n_saved" if action == "save" else "n_restored"
        if not result.get(count):
            raise ValueError("empty slot state")
        native_ms = (result.get("timings") or {}).get(f"{action}_ms")
        return native_ms / 1000 if isinstance(native_ms, (int, float)) and native_ms >= 0 else None

    def _busy_span(self, started, ended, read=None):
        """엔진이 일한 구간 하나를 적는다. `read` 는 (새로 읽은 토큰, 읽기 초) — 차가운 큰 읽기일 때만."""
        with self.log_lock:
            self.spans.append((started, ended, read))
            if read:
                self.best_read_rate = max(self.best_read_rate, read[0] / read[1])

    def stale_reads(self):
        """이 엔진이 「느린 상태로 굳었나」 (2026-12-07 · 같은 판 09:05 뒤 2,700→650 으로 굳고 다시 띄우자 3,500).

        다른 일과 겹치지 않고 **혼자 돈** 차가운 큰 읽기 마지막 둘이 모두 이 엔진 최고 속도의 1/3 아래면 참.
        겹친 읽기(다른 칸 읽기 · 저장 · 되살리기와 시간이 겹침)는 판정에서 뺀다 — 겹치면 엔진이 나눠 쓰느라 느린 것이 정상이다.
        """
        with self.log_lock:
            spans = list(self.spans)
            best = self.best_read_rate
        if best < STALE_BEST_FLOOR:
            return False
        alone = []
        for i, (start, end, read) in enumerate(spans):
            if read and not any(j != i and other_start < end and start < other_end
                                for j, (other_start, other_end, _) in enumerate(spans)):
                alone.append(read[0] / read[1])
        recent = alone[-STALE_READS:]
        return len(recent) == STALE_READS and all(rate < best * STALE_RATIO for rate in recent)

    def _file(self, key):
        return self.folder / f"front-{key}{self.identity}"

    def saved_keys(self):
        """이 엔진 판(identity)으로 디스크에 저장된 앞부분 열쇠들."""
        keys = []
        with suppress(OSError):
            for path in self.folder.glob(f"front-*{self.identity}"):
                if MANAGED.fullmatch(path.name):
                    keys.append(path.name[6:38])
        return keys

    def _save(self, index, wanted=None, metrics=None):
        slot = self.slots[index]
        if not slot.key or not slot.dirty:
            return
        target = self._file(slot.key)
        partial = target.with_suffix(".bin.partial")
        started = None
        try:
            if shutil.disk_usage(self.folder).free < 10 * 1024**3:
                return
            started = time.perf_counter()
            native_s = self.action(index, "save", partial.name)
            if metrics is not None:
                metrics["server_save_s"] = native_s
            os.replace(partial, target)
            slot.dirty = False
            self._prune(keep=(target, wanted))
        except (OSError, ValueError, http.client.HTTPException):
            LOG.warning("engine slot %d save unavailable", index)
        finally:
            with suppress(OSError):
                partial.unlink(missing_ok=True)
            if started is not None and metrics is not None:
                metrics["save_s"] = time.perf_counter() - started

    def _restore(self, index, key, metrics=None):
        path = self._file(key)
        if not path.is_file():
            return 0.0
        started = time.perf_counter()
        try:
            native_s = self.action(index, "restore", path.name)
            if metrics is not None:
                metrics["server_restore_s"] = native_s
            return time.perf_counter() - started
        except (ValueError, OSError, http.client.HTTPException) as exc:
            if isinstance(exc, ValueError) or getattr(exc, "code", None) in (400, 422):
                with suppress(OSError):
                    path.unlink(missing_ok=True)
            return 0.0
        finally:
            if metrics is not None:
                metrics["restore_s"] = time.perf_counter() - started

    def preload(self, stopping):
        """Restore recent large states once, while the service is still starting."""
        if len(self.slots) < 3:
            return 0
        started = time.perf_counter()
        candidates = []
        for path in self.folder.glob(f"front-*{self.identity}"):
            if MANAGED.fullmatch(path.name):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_size >= PRELOAD_MIN_BYTES:
                    candidates.append((stat.st_mtime_ns, path.name[6:38]))
        for _, key in sorted(candidates, reverse=True):
            index = self.preloaded_slots
            if stopping() or index >= len(self.slots) - 1:
                break
            if self._restore(index, key):
                self.slots[index] = Slot(key=key, used=time.monotonic(), order=-index, warm=True)
                self.preloaded_slots += 1
        self.preload_s = time.perf_counter() - started
        return self.preloaded_slots

    @contextmanager
    def lease(self, key, prime, *, short=False, metrics=None):
        started = time.perf_counter()
        metrics = {} if metrics is None else metrics
        scratch = short and len(self.slots) >= 3
        lanes = range(len(self.slots))
        if len(self.slots) >= 3:
            lanes = lanes[-1:] if scratch else lanes[:-1]
        lane = "shared" if len(self.slots) < 3 else "large"
        metrics.update(queue_s=0.0, save_s=0.0, restore_s=0.0, server_save_s=None,
                       server_restore_s=None, slot_hit=False, lane="short" if scratch else lane)
        index = None
        success = False
        with self.condition:
            if not prime:
                self.foreground += 1
                self.mode_ticket = ""
                if self.mode_active:
                    self.mode_prefix = ""
                self._cancel_prime()
                self.condition.notify_all()
        try:
            with self.condition:
                while True:
                    if self.closed:
                        metrics["queue_s"] = time.perf_counter() - started
                        raise ConnectionError("engine is stopping")
                    ticket = metrics.get("mode_ticket", "")
                    if ticket and self.mode_ticket != ticket:
                        metrics["skip_reason"] = "stale_selection"
                        break
                    if ticket and self.prime_running and not self.foreground:
                        # The lower-priority, cancelled prime still owns its slot until upstream exits.
                        self.condition.wait()
                        continue
                    if prime and (self.foreground or any(s.busy for s in self.slots)):
                        metrics["skip_reason"] = "foreground_busy"
                        break
                    matches = [i for i in lanes if (self.slots[i].pending or self.slots[i].key) == key]
                    prefix = metrics.get("tools_prefix", "")
                    partial = [i for i in lanes if prefix and self.slots[i].warm and not self.slots[i].busy
                               and self.slots[i].tools_prefix == prefix and (ticket or self.slots[i].key == prefix
                               or (self.mode_prefix == prefix and time.monotonic() < self.mode_deadline))]
                    if ticket:
                        self.mode_prefix = prefix
                        if partial:
                            metrics.update(skip_reason="already_resident", slot=partial[0])
                            break
                    if prime and any(self.slots[i].warm for i in matches):
                        metrics.update(skip_reason="already_resident", slot=matches[0], slot_hit=True)
                        break
                    if prime and prefix in self.recent_full:
                        previous, seen = self.recent_full[prefix]
                        remaining = RECENT_FULL_SECONDS - (time.monotonic() - seen)
                        if remaining > 0:
                            # A shorter prime can trim a longer checkpoint inside llama-server's own RAM cache.
                            metrics.update(skip_reason="recent_full_prompt", recent_front_key=previous,
                                           retry_after_s=round(remaining, 3))
                            break
                    pool = matches or (partial if not prime else []) or lanes
                    keep = self.last_large_foreground if ticket else metrics.get("keep_front")
                    if prime and keep and not matches:
                        pool = [i for i in lanes if self.slots[i].key != keep] or lanes
                    if prime and not ticket and time.monotonic() < self.mode_deadline and self.mode_prefix and not matches:
                        pool = [i for i in pool if self.slots[i].tools_prefix != self.mode_prefix]
                        if not pool:
                            metrics["skip_reason"] = "selected_mode_resident"
                            break
                    available = [i for i in pool if not self.slots[i].busy]
                    if available:
                        index = min(available, key=lambda i: (bool(self.slots[i].key), self.slots[i].order))
                        break
                    self.condition.wait()
                restored = 0.0
                metrics["queue_s"] = time.perf_counter() - started
                if index is not None:
                    slot = self.slots[index]
                    self.probe_slots.discard(index)
                    if self.probe_incomplete == index:
                        self.probe_incomplete = None
                    slot.busy = True
                    slot.pending = key
                    metrics["slot_hit"] = slot.key == key
                    metrics["tools_prefix_hit"] = bool(not matches and not prime and index in partial)
                    self.sequence += 1
                    slot.order = self.sequence
                    if prime:
                        self.mode_active = ticket
                        self.prime_running = True
                        self.prime_cancelled.clear()
            if index is not None and not metrics["slot_hit"]:
                if (self.ram_swap and key in self.ram_seen
                        and not scratch and not metrics.get("tools_prefix_hit") and not ticket):
                    # 12-10 시험: 디스크를 건너뛰고 엔진 램 캐시에 맡긴다 — 영수증에 길을 남겨 운영 맞대기에서 가른다.
                    metrics["swap_path"] = "ram"
                elif not scratch and not metrics.get("tools_prefix_hit") and not ticket:
                    metrics["swap_path"] = "disk"
                    waiting = time.perf_counter()
                    with self.disk_lock:
                        metrics["queue_s"] += time.perf_counter() - waiting
                        wanted = self._file(key)
                        self._save(index, wanted, metrics)
                        restored = self._restore(index, key, metrics)
                        if restored:
                            with suppress(OSError):
                                wanted.touch()
                slot.key, slot.dirty = key, False
            yield index, restored
            success = True
        finally:
            with self.condition:
                if index is not None:
                    slot = self.slots[index]
                    if prime and ticket and self.mode_ticket != ticket:
                        success = False
                    slot.busy = False
                    slot.pending = ""
                    slot.used = time.monotonic()
                    # A disconnected caller cannot invalidate affinity. llama-server
                    # verifies the token prefix before reuse on the following call.
                    slot.dirty = success
                    slot.warm = success
                    if success and slot.key:
                        self.ram_seen.add(slot.key)
                    slot.tools_prefix = metrics.get("tools_prefix", "") if success else ""
                    if prime:
                        self.prime_running = False
                        self.mode_active = ""
                        if success and ticket and self.mode_ticket == ticket:
                            self.mode_deadline = time.monotonic() + 45
                    elif success and not scratch:
                        self.last_large_foreground = key
                        if slot.tools_prefix:
                            self.recent_full[slot.tools_prefix] = (key, slot.used)
                            self.recent_full.move_to_end(slot.tools_prefix)
                            if len(self.recent_full) > RECENT_FULL_LIMIT:
                                self.recent_full.popitem(last=False)
                if not prime:
                    self.foreground -= 1
                self.condition.notify_all()

    def checkpoint(self, *, closing=False, save=True):
        with self.condition:
            if closing:
                self.closed = True
                self._cancel_prime()
                self.condition.notify_all()
        if not save:
            return
        count = len(self.slots) - (1 if len(self.slots) >= 3 else 0)
        for i in range(count):
            with self.condition:
                if not closing and (self.closed or self.foreground or any(s.busy for s in self.slots)):
                    return
                slot = self.slots[i]
                if slot.busy or not slot.dirty or (not closing and time.monotonic() - slot.used < 20):
                    continue
                slot.busy = True
            try:
                with self.disk_lock:
                    self._save(i)
            finally:
                with self.condition:
                    slot.busy = False
                    self.condition.notify_all()

    def receipt(self, row):
        # 엔진에 실제로 보낸 구간만 적는다 — 같은 부르기 앞의 되살리기는 `action` 이 따로 적는다(제 되살리기와 겹쳤다고 빼지 않게).
        upstream_at = row.pop("_upstream_mono", None)
        if isinstance(upstream_at, (int, float)):
            # 12-10: llama.cpp 의 prompt_n 이 곧 「새로 읽은 몫」이다(cache_n 은 따로 · 12-09 실측 34 = 21 + 13).
            #   예전 셈(prompt_n − cache_n)은 운영 영수증 2,798건 중 2,337건에서 음수 · 큰 읽기 203건을 놓쳤다.
            fresh = row.get("prompt_n") or 0
            seconds = row.get("prefill_s") or 0
            read = ((fresh, seconds) if row.get("status") == "ok" and fresh >= STALE_READ_TOKENS and seconds > 0
                    else None)
            self._busy_span(upstream_at, time.monotonic(), read)
        try:
            with self.log_lock, (self.data / "engine_calls.jsonl").open("a", encoding="utf8") as out:
                out.write(json.dumps(row) + "\n")
        except OSError:
            LOG.warning("engine receipt unavailable")

    def handler(self):
        bridge = self
        shared = codec()

        class Handler(shared.Handler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                path = self.path.partition("?")[0]
                if path in ("/", "/api/version"):
                    return super().do_GET()
                if path == "/bridge/pins":
                    with bridge.condition:
                        large = bridge.slots[:-1] if len(bridge.slots) >= 3 else bridge.slots
                        state = {"slots": len(bridge.slots), "large_slots": len(large),
                                 "resident_ctx": bridge.context,
                                 "warm_keys": [slot.key for slot in large if slot.warm and not slot.busy]}
                    # 디스크에 저장본이 있는 앞부분 — 짝지은 기기(맥) 몫은 여기 있으면 다시 데우지 않는다(12-07).
                    state["saved_keys"] = bridge.saved_keys()
                    state["card_pushed_mib"] = bridge.pushed_mib
                    return self._json(200, state)
                if path not in ("/api/ps", "/api/tags"):
                    return self._json(404, {"error": "unknown route"})
                rows = [self.row()] if path == "/api/tags" or bridge.ready() else []
                if path == "/api/ps" and rows:
                    rows[0].update(
                        size_vram=bridge.size_vram(),
                        card_pushed_mib=bridge.pushed_mib,
                        expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
                    )
                self._json(200, {"models": rows})

            def row(self):
                return {
                    "name": bridge.model,
                    "model": bridge.model,
                    "digest": bridge.identity,
                    "capabilities": bridge.capabilities(),
                    "size": bridge.size,
                    "context_length": bridge.context,
                    "details": {"format": "gguf", "family": bridge.family},
                }

            def do_POST(self):
                path = self.path.partition("?")[0]
                body = self._body()
                if not isinstance(body, dict):
                    return self._json(400, {"error": "expected JSON object"})
                if path == "/api/show":
                    return self._json(
                        200,
                        {
                            "capabilities": bridge.capabilities(),
                            "projector_loaded": bridge.projector_loaded,
                            "template": "",
                            "parameters": "",
                            "details": self.row()["details"],
                            "model_info": {
                                "general.architecture": bridge.family,
                                f"{bridge.family}.context_length": bridge.context,
                            },
                        },
                    )
                if path not in ("/api/chat", "/api/generate"):
                    return self._json(
                        400
                        if path in ("/api/pull", "/api/delete", "/api/create", "/api/copy", "/api/push")
                        else 404,
                        {"error": "unsupported route"},
                    )
                generate = path == "/api/generate"
                if generate:
                    body = {
                        **body,
                        "messages": [{"role": "user", "content": body.get("prompt") or "",
                                      "images": body.get("images") or []}]
                        if body.get("prompt") or body.get("images")
                        else [],
                        "stream": False,
                    }
                if not body.get("messages"):
                    if not bridge.ready():
                        return self._json(503, {"error": "engine unavailable"})
                    return self._json(
                        200,
                        {
                            "model": bridge.model,
                            "response": "",
                            "message": {"role": "assistant", "content": ""},
                            "done": True,
                            "done_reason": "load",
                        },
                    )
                self.infer(body, generate)

            def infer(self, body, generate):
                started = time.perf_counter()
                wall = time.time()
                prime = self.headers.get("X-Sonjari-Prime") == "1"
                stream = body.get("stream", True) is not False
                images = 0
                for message in body["messages"]:
                    attached = message.get("images")
                    if not attached:
                        continue
                    if ("vision" not in bridge.capabilities() or message.get("role") != "user"
                            or not isinstance(attached, list) or not all(isinstance(v, str) and v for v in attached)):
                        return self._json(400, {"error": "image input is unavailable or invalid"})
                    images += len(attached)
                req = engine_request(body, model=bridge.model)
                key = front_key(req)
                row = {
                    "at": shared._now(),
                    "slot": None,
                    "front_key": key,
                    "resident_ctx": bridge.context,
                    "requested_ctx": None,
                    "tools": len(req.get("tools") or []),
                    "image_count": images,
                    "thinking_enabled": body.get("think") is not False,
                    "prompt_n": None,
                    "cache_n": None,
                    "restored": 0.0,
                    "preread_tokens": 0,
                    "preread_hit": False,
                    "first_chunk_s": None,
                    "upstream_headers_s": None,
                    "upstream_first_s": None,
                    "prefill_s": None,
                    "server_queue_s": None,
                    "startup_restore_s": bridge.preload_s,
                    "startup_restored_slots": bridge.preloaded_slots,
                    # 다른 프로그램 때문에 윈도우가 엔진 카드 몫을 시스템 메모리로 민 양(MiB · 12-07). 0 이 아니면 읽기가 몇 배 느리다.
                    "card_pushed_mib": bridge.pushed_mib,
                    "gen_tps": None,
                    "prime": prime,
                    "status": "error",
                }
                options = body.get("options")
                if isinstance(options, dict) and type(options.get("num_ctx")) is int:
                    row["requested_ctx"] = options["num_ctx"]
                call_id = self.headers.get("X-Sonjari-Call-Id", "")
                if re.fullmatch(r"[0-9a-f]{32}", call_id):
                    row["engine_call_id"] = call_id
                job = self.headers.get("X-Sonjari-Job") or self.headers.get("X-Sonjari-Code-Job", "")
                if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", job):
                    row["job_id"] = job
                    mode = self.headers.get("X-Sonjari-Mode")
                    if mode in ("cowork", "code"):
                        row["workspace_mode"] = mode
                headers_sent = False
                probe = self.headers.get("X-Sonjari-Measure-Id", "")
                if re.fullmatch("[a-f0-9]{32}", probe):
                    row["probe_id"] = probe

                def observe(event):
                    tm = event.get("timings") or {}
                    if isinstance(tm.get("prompt_ms"), (float, int)) and tm["prompt_ms"] >= 0:
                        row["prefill_s"] = tm["prompt_ms"] / 1000
                    for field, source in (
                        ("prompt_n", "prompt_n"),
                        ("cache_n", "cache_n"),
                        ("gen_tps", "predicted_per_second"),
                        # 12-10: 추측 디코딩이 실제 일감에서 몇 토큰을 맞히나 — 설정(MTP 2 · 3 · n-gram)을 운영 숫자로 고르려고.
                        ("predicted_n", "predicted_n"),
                        ("draft_n", "draft_n"),
                        ("draft_accepted", "draft_n_accepted"),
                    ):
                        if source in tm:
                            row[field] = tm[source]
                    for choice in event.get("choices", []):
                        part = choice.get("delta") or choice.get("message") or {}
                        for field, metric in (("content", "first_content_s"), ("tool_calls", "first_tool_delta_s")):
                            if part.get(field) and metric not in row:
                                row[metric] = time.perf_counter() - started
                        if row["first_chunk_s"] is None and any(
                            part.get(k) for k in ("content", "reasoning_content", "tool_calls")
                        ):
                            now = time.perf_counter()
                            row["first_chunk_s"] = now - started
                            row["upstream_first_s"] = now - upstream_started

                try:
                    wire_size = int(self.headers.get("Content-Length", 0))
                    if "reasoning_budget_tokens" in req:
                        original = {key: value for key, value in body.items() if key != "_sonjari_thinking_resume"}
                        wire_size = len(json.dumps(original, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
                    short = not prime and wire_size <= SHORT_REQUEST_BYTES
                    if req.get("tools"):
                        row["tools_prefix"] = tools_prefix_key(req)
                    ticket = self.headers.get("X-Sonjari-Mode-Prepare", "")
                    if prime and re.fullmatch(r"[0-9a-f]{32}", ticket):
                        row["mode_ticket"] = ticket
                    keep = self.headers.get("X-Sonjari-Keep-Front", "") if prime else ""
                    if re.fullmatch(r"[a-f0-9]{32}", keep):
                        row["keep_front"] = keep
                    with bridge.lease(key, prime, short=short, metrics=row) as (index, restored):
                        row["restored"] = restored
                        if index is None:
                            row["status"] = "skipped"
                            skipped = {"done": True, "skipped": True, "reason": row.get("skip_reason"), "front_key": key}
                            if "retry_after_s" in row:
                                skipped["retry_after_s"] = row["retry_after_s"]
                            return self._json(200, skipped)
                        row["slot"] = index
                        req["id_slot"] = index
                        upstream_started = time.perf_counter()
                        row["_upstream_mono"] = time.monotonic()
                        with bridge.completion(req, prime) as response:
                            row["upstream_headers_s"] = time.perf_counter() - upstream_started

                            def lines():
                                finished = False
                                for raw in response:
                                    if prime and bridge.prime_cancelled.is_set():
                                        raise InterruptedError("foreground arrived")
                                    line = raw.decode("utf8")
                                    if line.startswith("data:"):
                                        if line[5:].strip() == "[DONE]":
                                            finished = True
                                        else:
                                            event = json.loads(line[5:])
                                            if "error" in event:
                                                raise ValueError("upstream stream error")
                                            observe(event)
                                            finished |= any(
                                                c.get("finish_reason") is not None
                                                for c in event.get("choices", [])
                                            )
                                    yield line
                                if not finished:
                                    raise ConnectionError("incomplete upstream stream")

                            if stream:
                                self.send_response(200)
                                self.send_header("Content-Type", "application/x-ndjson")
                                self.send_header("Connection", "close")
                                self.end_headers()
                                self.close_connection = True
                                headers_sent = True
                            text, thinking = [], []
                            calls = []
                            for chunk in shared.from_openai_stream(lines(), model=bridge.model, started=wall):
                                if chunk["done"]:
                                    final = chunk
                                    # 12-09: 하네스는 이 값을 「보낸 대화 전체 크기」로 믿고 글자 예산을 맞춘다(`transcript_policy.window_fitted_budget`).
                                    #   새로 읽은 몫(prompt_n)만 알리면 캐시가 잘 맞을수록 「자리가 남았다」로 읽혀 예산이 창 밖까지
                                    #   넓어졌다 — 운영 판 f7dcc30e: 706토큰으로 알려 예산 128,531 → 306,283자 · 실제 99,063토큰에서 창(100K) 넘침.
                                    if row["prompt_n"] is not None:
                                        final["prompt_eval_count"] = row["prompt_n"] + (row["cache_n"] or 0)
                                    # 12-10: 「length」는 출력 한도로도, 창이 꽉 차서도 난다 — 앞부분 + 쓴 것이 창 끝에 닿았으면
                                    #   창이 찬 것이다(운영 판 a1483179: 99,063토큰에서 빈 답). 하네스가 접고 다시 부르게 이름을 가른다.
                                    used = (row["prompt_n"] or 0) + (row["cache_n"] or 0) + (row.get("predicted_n") or 0)
                                    if final.get("done_reason") == "length" and bridge.context and used >= bridge.context - 64:
                                        final["done_reason"] = "context_full"
                                        row["context_full"] = True
                                    break
                                elif stream:
                                    self.wfile.write(json.dumps(chunk, ensure_ascii=False).encode() + b"\n")
                                    self.wfile.flush()
                                else:
                                    message = chunk["message"]
                                    text.append(message.get("content", ""))
                                    if message.get("thinking"):
                                        thinking.append(message["thinking"])
                                    calls.extend(message.get("tool_calls", []))
                        row["status"] = "ok"
                except InterruptedError:
                    row["status"] = "skipped"
                    if not headers_sent:
                        self._json(200, {"done": True, "skipped": True})
                except (ValueError, OSError, http.client.HTTPException) as exc:
                    # 12-09: 엔진이 준 까닭(예: 창 넘침 「exceeds the available context size」)을 버리면 하네스가 접고 다시 부를 수 없다.
                    detail = ""
                    if isinstance(exc, urllib.error.HTTPError):
                        with suppress(Exception):
                            detail = exc.read(2000).decode("utf8", "replace").strip()
                    if detail:
                        row["error_detail"] = detail[:300]
                    if not headers_sent:
                        self._json(getattr(exc, "code", 502),
                                   {"error": "engine request failed" + (f": {detail[:600]}" if detail else "")})
                finally:
                    row["total_s"] = time.perf_counter() - started
                    bridge.receipt(row)
                # An immediately following request (or shutdown) must see a released slot.
                if row["status"] == "ok":
                    if stream:
                        self.wfile.write(json.dumps(final, ensure_ascii=False).encode() + b"\n")
                    else:
                        message = {"role": "assistant", "content": "".join(text)}
                        if thinking:
                            message["thinking"] = "".join(thinking)
                        if calls:
                            message["tool_calls"] = calls
                        if generate:
                            final.pop("message")
                            final["response"] = message["content"]
                        else:
                            final["message"] = message
                        self._json(200, final)

        return Handler
