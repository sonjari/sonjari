"""12-06 저녁 대표 「피부 보정 기본으로 켜라」 — 같은 틀(whole_redraw)이면 기본 켬,
기본으로 켠 것이 근거 부족(ValueError)이면 보정 없이 다시 굽고, 일부러 켠 것은 멈춘다."""
from pathlib import Path

import pytest

from alture_jarvis.gen3d.char import faceparts as fp


class Stop(Exception):
    pass


class Job:
    def __init__(self, tmp, options=None, chain=None):
        self.options = options or {}
        self.data = {"chain": chain or {}}
        self.slot = Path(tmp)

    def asset(self, name):
        return self.slot / f"{name}.png"


def run(monkeypatch, tmp_path, *, options=None, whole=True, fail=True):
    calls = []

    def fake_build(*a, repair_skin=False, **kw):
        calls.append(repair_skin)
        if repair_skin and fail:
            raise ValueError("좌우에서 지워진 눈 한 쌍을 확인할 수 없음")
        raise Stop  # 굽기 뒤 단계는 이 시험의 범위가 아님

    monkeypatch.setattr(fp, "build", fake_build)
    monkeypatch.setattr(fp, "read_backprojected_head", lambda head, slot: head)
    chain = {"faceparts_input": "whole_redraw"} if whole else {}
    job = Job(tmp_path, options, chain)
    with pytest.raises((Stop, ValueError)) as err:
        fp.stage(job)
    return calls, err.type


def test_default_on_for_whole(monkeypatch, tmp_path):
    calls, kind = run(monkeypatch, tmp_path, fail=False)
    assert calls == [True] and kind is Stop


def test_default_falls_back_when_evidence_missing(monkeypatch, tmp_path):
    calls, kind = run(monkeypatch, tmp_path)
    assert calls == [True, False] and kind is Stop


def test_explicit_on_still_stops(monkeypatch, tmp_path):
    calls, kind = run(monkeypatch, tmp_path, options={"skin_repair": True})
    assert calls == [True] and kind is ValueError


def test_explicit_off(monkeypatch, tmp_path):
    calls, _ = run(monkeypatch, tmp_path, options={"skin_repair": False})
    assert calls == [False]


def test_default_off_without_whole(monkeypatch, tmp_path):
    calls, _ = run(monkeypatch, tmp_path, whole=False)
    assert calls == [False]
