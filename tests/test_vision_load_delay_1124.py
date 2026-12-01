"""YOLO 늦게 읽기(11-24) — 본체가 켜지자마자 `torch.load` 하다 네이티브 접근 위반으로 통째로 죽던 것(네 번 · WSL 내린 직후).
첫 화면이 없으면 읽지 않고, 첫 화면이 들어와도 켜진 지 MODEL_LOAD_DELAY_SEC 전에는 읽지 않는다."""
from __future__ import annotations

import sys
import threading
import time
import types
from types import SimpleNamespace

import pytest

from alture_jarvis import vision


class _Events:
    def publish(self, *a, **k):
        pass


@pytest.fixture()
def fake_yolo(monkeypatch):
    loads = []

    class YOLO:
        def __init__(self, path):
            loads.append((time.monotonic(), path))

        def __call__(self, *a, **k):
            return []

    monkeypatch.setitem(sys.modules, "ultralytics", types.SimpleNamespace(YOLO=YOLO))
    return loads


def _svc():
    cfg = SimpleNamespace(vision_model="yolo.pt", person_enter_hits=2, person_enter_window=3, person_exit_after_sec=5.0,
                          vision_fps=2.0, camera_enabled=True, vision_enabled=True)
    return vision.VisionService(cfg, _Events())


def _run(svc):
    t = threading.Thread(target=svc._inference_loop, daemon=True)
    t.start()
    return t


def test_no_frame_never_loads(fake_yolo, monkeypatch):
    monkeypatch.setattr(vision.VisionService, "MODEL_LOAD_DELAY_SEC", 0.0)
    svc = _svc()
    t = _run(svc)
    time.sleep(0.8)
    assert fake_yolo == []                      # 카메라 화면이 없으면 모델을 안 읽는다
    svc._stop.set()
    with svc._condition:
        svc._condition.notify_all()
    t.join(2)
    assert fake_yolo == []


def test_loads_only_after_frame_and_delay(fake_yolo, monkeypatch):
    monkeypatch.setattr(vision.VisionService, "MODEL_LOAD_DELAY_SEC", 0.6)
    svc = _svc()
    started = time.monotonic()
    t = _run(svc)
    with svc._condition:
        svc._latest_frame = object()            # 첫 화면은 바로 들어옴
        svc._condition.notify_all()
    time.sleep(0.3)
    assert fake_yolo == []                      # 기다리는 시간 전에는 안 읽음
    deadline = time.monotonic() + 3
    while not fake_yolo and time.monotonic() < deadline:
        time.sleep(0.05)
    assert fake_yolo and fake_yolo[0][0] - started >= 0.55
    svc._stop.set()
    with svc._condition:
        svc._condition.notify_all()
    t.join(2)


def test_default_delay_is_thirty_seconds():
    assert vision.VisionService.MODEL_LOAD_DELAY_SEC == 30.0
