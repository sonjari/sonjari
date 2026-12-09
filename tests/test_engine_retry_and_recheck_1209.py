"""12-09 맥 「model 'qwen4-35b-a3b' not found」 — 두 뿌리.

1. 손님판 엔진은 한 번 실패하면 다시 띄우지 않고 Ollama 로 물러나 꺼진 채 남았다(백엔드 다시 켜기 중 한 번 난 시간 초과).
2. 엔진이 다시 떠도 점검 띠(「토큰이 하나도 안 나왔습니다」)는 옛 결과 그대로였다 — 모델 검사는 켤 때 · 고치기 때만 돈다.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from alture_jarvis import engine_runtime as er
from alture_jarvis import pack_ram
from alture_jarvis.config import JarvisConfig
from alture_jarvis.runtime import JarvisRuntime


class _File:
    def is_file(self):
        return True


def _service(tmp_path, monkeypatch, outcomes):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    svc.exe = svc.model = _File()
    monkeypatch.setattr(er, "managed_files_ready", lambda _data: True)
    monkeypatch.setattr(er, "listening", lambda _port: None)
    monkeypatch.setattr(er, "owner_lock", lambda _data: nullcontext())
    monkeypatch.setattr(er, "CUSTOMER_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(er.sys, "platform", "win32")
    monkeypatch.setattr(pack_ram, "engine_yield", lambda _wait: nullcontext())
    calls = []

    def run(_heavy):
        calls.append(1)
        outcome = outcomes[len(calls) - 1]
        if outcome is not None:
            raise outcome

    svc._run = run
    fell_back = []
    svc.on_failure = fell_back.append
    return svc, calls, fell_back


def test_a_passing_timeout_is_retried_instead_of_falling_back(tmp_path, monkeypatch):
    svc, calls, fell_back = _service(tmp_path, monkeypatch,
                                     [subprocess.TimeoutExpired("nvidia-smi", 10), None])
    svc._watch()
    assert len(calls) == 2
    assert fell_back == []
    rows = [json.loads(line) for line in (tmp_path / er.FAILURE_LOG).read_text("utf8").splitlines()]
    assert rows[0]["type"] == "TimeoutExpired" and rows[0]["retry"] is True
    assert rows[0]["where"], "어디서 늦었는지(파일:줄)가 남아야 한다"


def test_it_still_falls_back_after_repeated_failures(tmp_path, monkeypatch):
    boom = RuntimeError("엔진이 안 뜸")
    svc, calls, fell_back = _service(tmp_path, monkeypatch, [boom, boom, boom, None])
    svc._watch()
    assert len(calls) == 3
    assert fell_back == ["엔진이 안 뜸"]


def test_configuration_errors_fall_back_at_once(tmp_path, monkeypatch):
    svc, calls, fell_back = _service(tmp_path, monkeypatch, [er.EngineConfigurationError("카드 없음"), None])
    svc._watch()
    assert len(calls) == 1 and fell_back == ["카드 없음"]


# ── 2. 점검 다시 재기 ────────────────────────────────────────────────


class _Care:
    def __init__(self, last):
        self.last_boot = last
        self.runs = []
        self.done = threading.Event()

    def boot_check(self, **kwargs):
        self.runs.append(kwargs)
        self.done.set()
        return {"healthy": True}

    def _safe_probe(self, _name):
        return {"state": "ok"}


def _runtime(last):
    rt = JarvisRuntime.__new__(JarvisRuntime)
    rt.self_care = _Care(last)
    rt._setup_completed = lambda: True
    return rt


def _down(tokens, age):
    return {"at": time.time() - age, "down": ["model"],
            "organs": [{"organ": "engine", "state": "ok"},
                       {"organ": "model", "state": "down", "evidence": {"tok_per_sec": tokens}}]}


def test_a_zero_token_failure_is_measured_again_in_the_background(monkeypatch):
    rt = _runtime(_down(0.0, age=600))
    last = rt.self_care.last_boot
    assert rt.self_check_latest() is last  # 물음은 붙잡지 않는다
    assert rt.self_care.done.wait(5)
    assert rt.self_care.runs == [{"include_model": True, "wait": False}]
    # 2분 안의 다음 물음은 다시 띄우지 않는다
    rt.self_check_latest()
    time.sleep(0.05)
    assert len(rt.self_care.runs) == 1


# 표본은 시험이 돌 때 만든다 — 모을 때 만들면 긴 회귀(12분)에서 「10초 전 고장」이 2분 넘은 고장이 된다(12-10 전체 회귀에서 걸림).
@pytest.mark.parametrize(("tokens", "age"), [(0.0, 10), (3.1, 600)])
def test_fresh_or_slow_failures_are_left_for_the_button(tokens, age):
    rt = _runtime(_down(tokens, age=age))
    rt.self_check_latest()
    time.sleep(0.05)
    assert rt.self_care.runs == []
