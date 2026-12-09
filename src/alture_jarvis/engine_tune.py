"""마법사의 글 생성 측정으로 엔진 배치를 비교한다."""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import socket
import statistics
import threading
from dataclasses import asdict, replace
from pathlib import Path

from .setup_profile import micro_bench

ROUNDS = 2
MIN_GAIN = 0.08
# 첫 판은 프롬프트 약 2만 토큰, 답은 수백 토큰이다. 두 중앙 속도를 이 작업량의 시간으로 바꾼다.
REFERENCE_PROMPT_TOKENS = 20_000
REFERENCE_OUTPUT_TOKENS = 300
GPU_NOISE_MIB = 256
RAM_NOISE_MIB = 512
PROBE_PROMPT = ("아래 기록은 시험용입니다. 기록을 그대로 출력하지 마세요.\n" * 20
                + "1부터 64까지 숫자를 쉼표로 이어서 적으세요.\n")


class TuneProbe:
    """공용 micro_bench에 네이티브 타이밍을 전달하고, 손님 요청 때 소켓을 닫는다."""

    def __init__(self):
        self.lock = threading.Lock()
        self.connection = None
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()
        self.interrupt()

    def interrupt(self):
        with self.lock:
            if self.connection and self.connection.sock:
                try:
                    self.connection.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def run(self, port, model, ctx, slot, sample_index):
        def post(_url, body, _timeout):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
            try:
                conn.connect()
                with self.lock:
                    if self.cancelled.is_set():
                        raise InterruptedError("요청이 들어와 실측을 멈췄습니다")
                    self.connection = conn
                native = {"prompt": body["prompt"], "n_predict": body["options"]["num_predict"],
                          "id_slot": slot, "cache_prompt": False, "temperature": 0,
                          "ignore_eos": True, "stream": False}
                conn.request("POST", "/completion", json.dumps(native), {"Content-Type": "application/json"})
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise OSError("생성 측정 응답 실패")
                    data = json.load(response)
                timings = data["timings"]
                return {"response": data.get("content"), "eval_count": timings["predicted_n"],
                        "eval_duration": int(timings["predicted_ms"] * 1e6),
                        "prompt_eval_count": timings["prompt_n"],
                        "prompt_eval_duration": int(timings["prompt_ms"] * 1e6)}
            finally:
                with self.lock:
                    self.connection = None
                conn.close()
        return micro_bench(f"http://127.0.0.1:{port}", model, ctx, post=post,
                           prompt=f"표본 {sample_index + 17}\n" + PROBE_PROMPT, num_predict=32)


def tune_key(device, driver, model, build, candidates):
    values = [2, device, driver, model, build, [asdict(profile) for profile in candidates]]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


class TuneCache:
    def __init__(self, data):
        self.path = Path(data) / "engine_tune.json"

    def load(self, key, count):
        try:
            row = json.loads(self.path.read_text(encoding="utf8"))
            selected = row["selected"]
            if row["key"] == key and type(selected) is int and 0 <= selected < count:
                return row
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None

    def save(self, key, selected, reason, samples):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(key=key, selected=selected, reason=reason, samples=samples),
                                  ensure_ascii=False, allow_nan=False), encoding="utf8")
        tmp.replace(self.path)


def choose(series):
    """기본(0)과 비교한다. 각 판의 생성·읽기 범위가 모두 있어야 한다."""
    def rates(rows, name):
        values = [r.get(name) for r in rows]
        if len(values) < ROUNDS or not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in values):
            return None
        return min(values), statistics.median(values), max(values)

    def seconds(pre, gen):
        return REFERENCE_PROMPT_TOKENS / pre[1] + REFERENCE_OUTPUT_TOKENS / gen[1]

    if not series:
        return 0
    base_gen = rates(series[0], "tokens_per_sec")
    base_pre = rates(series[0], "prefill_tps")
    if not base_gen or not base_pre:
        return 0
    fastest, selected = seconds(base_pre, base_gen), 0
    for index, rows in enumerate(series[1:], 1):
        gen = rates(rows, "tokens_per_sec")
        pre = rates(rows, "prefill_tps")
        if not gen or not pre or gen[0] < base_gen[2] * (1 - MIN_GAIN):
            continue
        clear_gain = pre[0] > base_pre[2] * (1 + MIN_GAIN) or gen[0] > base_gen[2] * (1 + MIN_GAIN)
        elapsed = seconds(pre, gen)
        if clear_gain and elapsed < fastest:
            fastest, selected = elapsed, index
    return selected


def profile_name(profile):
    layers = "전부" if profile.cpu_layers < 0 else str(profile.cpu_layers)
    offload = "켬" if getattr(profile, "op_offload", True) else "끔"
    cpu_share = getattr(profile, "moe_cpu_share", 0.0)
    share = f" · 캐시 CPU {cpu_share:.0%}" if cpu_share > 0 else ""
    return f"{profile.window:,} · {profile.kv.upper()} · MoE CPU {layers} · {profile.moe_cache}MiB · 옮기기 {offload}{share}"


class EngineTuning:
    """마법사에서만 운영 엔진을 띄우기 앞서 후보를 한 판씩 잰다."""

    def __init__(self, data):
        self.cache = TuneCache(data)
        self.view = {"state": "disabled", "selected": None, "reason": None}
        self.key = None
        self.candidates = ()
        self.probe = TuneProbe()
        self.wizard_requested = False
        self.choice = None

    def request_wizard(self):
        self.wizard_requested = True
        self.view = {"state": "waiting", "selected": None, "reason": None}

    def skip_wizard(self):
        self.wizard_requested = False
        self.probe.cancel()
        if self.view["state"] in {"waiting", "measuring"}:
            self.view = {**self.view, "state": "default", "reason": "interrupted"}

    def configure(self, device, driver, model, build, candidates):
        self.key = tune_key(device, driver, model, build, candidates)
        self.candidates = candidates
        self.choice = self.cache.load(self.key, len(candidates))
        if self.choice:
            self.wizard_requested = False
            self.view = {"state": "saved", "reason": self.choice["reason"],
                         "selected": profile_name(self.winner())}

    def winner(self):
        return self.candidates[self.choice["selected"]] if self.choice else None

    def current(self, profile):
        if self.choice and replace(profile, vision=False) == self.winner():
            self.view = {**self.view, "state": "saved", "selected": profile_name(profile)}
        elif self.choice:
            self.view = {**self.view, "state": "default", "reason": "saved_profile_unavailable",
                         "selected": profile_name(profile)}

    def abandon(self, profile):
        self.choice = None
        self.view = {"state": "default", "reason": "saved_profile_unavailable", "selected": profile_name(profile)}
        try:
            self.cache.path.unlink(missing_ok=True)
        except OSError:
            pass

    def stop(self):
        if self.view["state"] == "measuring":
            self.skip_wizard()

    def _sample(self, port, profile, repeat, resources, ceiling, busy):
        from .engine_runtime import MODEL

        if busy():
            raise InterruptedError()
        observations = [resources()]
        done = threading.Event()

        def watch():
            while not done.wait(0.15):
                if busy():
                    self.probe.interrupt()
                    return
                try:
                    used, ram, committed = resources()
                except (OSError, ValueError, RuntimeError):
                    self.probe.interrupt()
                    return
                observations.append((used, ram, committed))
                if used > ceiling or min(ram, committed) < 1024:
                    self.probe.interrupt()
                    return

        sampler = threading.Thread(target=watch, daemon=True)
        sampler.start()
        try:
            result = self.probe.run(port, MODEL, profile.window, 0, repeat)
        finally:
            done.set()
            sampler.join()
        if busy():
            raise InterruptedError()
        observations.append(resources())
        vram, ram, commit = zip(*observations)
        if (max(vram) > ceiling or min(min(ram), min(commit)) < 1024
                or max(vram) - min(vram) > GPU_NOISE_MIB or max(ram) - min(ram) > RAM_NOISE_MIB
                or max(commit) - min(commit) > RAM_NOISE_MIB
                or not result.get("ok") or not result.get("prefill_tps")):
            raise RuntimeError("자원 변동 또는 생성 실측 실패")
        self.view = {**self.view, "completed": self.view["completed"] + 1,
                     "tokens_per_sec": result["tokens_per_sec"]}
        return {**result, "peak_vram_mib": max(vram), "min_free_ram_mib": min(ram),
                "min_commit_mib": min(commit)}

    def measure(self, service, heavy_busy, *, vision=False):
        from .engine_runtime import SPILL_MARGIN_MIB, profile_problem

        resources = service.tuning_resources
        ceiling = service.tune_total - SPILL_MARGIN_MIB
        series = [[] for _ in self.candidates]
        baseline = None
        self.view = {"state": "measuring", "reason": None, "selected": None, "completed": 0,
                     "total": len(self.candidates) * ROUNDS, "profile": None}

        def busy():
            return (service.stop_event.is_set() or self.probe.cancelled.is_set()
                    or heavy_busy() or not service.can_probe())

        try:
            for index, candidate in enumerate(self.candidates):
                if busy():
                    raise InterruptedError()
                current = resources()
                if baseline is None:
                    baseline = current
                limits = (GPU_NOISE_MIB, RAM_NOISE_MIB, RAM_NOISE_MIB)
                # 방금 내린 후보의 WDDM 계수가 내려갈 시간을 조금 준다.
                for _ in range(5):
                    if all(abs(a - b) <= limit for a, b, limit in zip(current, baseline, limits)):
                        break
                    if service.stop_event.wait(0.2) or busy():
                        raise InterruptedError()
                    current = resources()
                else:
                    self.view = {**self.view, "state": "default", "reason": "noisy_or_failed"}
                    return
                used, ram, commit = current
                if profile_problem(candidate, service.tune_total, used, ram / 1024, commit / 1024):
                    continue
                self.view = {**self.view, "profile": profile_name(candidate)}
                trial_profile = replace(candidate, vision=vision)
                try:
                    with service.tuning_trial(trial_profile, resources, busy) as port:
                        for repeat in range(ROUNDS):
                            row = self._sample(port, trial_profile, repeat, resources, ceiling, busy)
                            row["ram_increase_mib"] = max(0, ram - row["min_free_ram_mib"])
                            series[index].append(row)
                except InterruptedError:
                    raise
                except (OSError, ValueError, RuntimeError, KeyError):
                    series[index].clear()
            if busy():
                raise InterruptedError()
            usable = [index for index, rows in enumerate(series) if len(rows) == ROUNDS]
            if not usable:
                self.view = {**self.view, "state": "default", "reason": "noisy_or_failed"}
                return
            selected = usable[choose([series[index] for index in usable])]
            reason = "faster" if selected != usable[0] else "within_noise" if len(usable) > 1 else "only_safe_profile"
            self.cache.save(self.key, selected, reason, series)
            self.choice = {"selected": selected, "reason": reason}
            self.view = {**self.view, "state": "saved", "reason": reason,
                         "selected": profile_name(self.candidates[selected])}
        except InterruptedError:
            self.view = {**self.view, "state": "default", "reason": "interrupted"}
        except (OSError, ValueError):
            self.view = {**self.view, "state": "default", "reason": "noisy_or_failed"}
        finally:
            self.wizard_requested = False
