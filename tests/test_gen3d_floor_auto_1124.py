"""자동 바닥 자르기 · 썬 파일 서포트 재기(11-24 · 설계 §5 · 대표 「바닥면 서포트가 지저분」).
탁이 100mm: 판 닿음 28mm² · 바닥 전체 밑에 PLA 서포트 → 키의 5%(4.1mm) 자르면 1,765mm² · 바닥 0~1mm 서포트 274(3mm) → 171mm(4mm)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from alture_jarvis.gen3d.printing import auto_floor_cut, section_area
from alture_jarvis.gen3d.slicer import support_summary


def _dome_bottom(radius=30.0, sag=4.0, height=60.0, n=48):
    """바닥이 넓은데 가운데만 sag mm 아래로 살짝 처진 기둥(앉은 피규어 바닥 흉내) — 닫힌 메시."""
    ang = np.linspace(0, 2 * np.pi, n, endpoint=False)
    rings = []
    for r_frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        r = radius * r_frac
        z = sag * (1 - r_frac ** 2)          # 가운데가 가장 낮음 → 판에 점으로 닿음
        z_low = sag - z                       # 뒤집어: 가운데 z=0, 가장자리 z=sag
        rings.append([(r * np.cos(a), r * np.sin(a), z_low) for a in ang] if r_frac else [(0.0, 0.0, 0.0)])
    top = [(radius * np.cos(a), radius * np.sin(a), height) for a in ang]
    pos = [p for ring in rings for p in ring] + top + [(0.0, 0.0, height)]
    pos = np.asarray(pos, float)
    faces = []
    # 가운데 부채
    for i in range(n):
        faces.append((0, 1 + (i + 1) % n, 1 + i))
    base = 1
    for k in range(3):
        a0, a1 = base + k * n, base + (k + 1) * n
        for i in range(n):
            j = (i + 1) % n
            faces += [(a0 + i, a0 + j, a1 + j), (a0 + i, a1 + j, a1 + i)]
    outer, ttop = base + 3 * n, base + 4 * n
    for i in range(n):
        j = (i + 1) % n
        faces += [(outer + i, outer + j, ttop + j), (outer + i, ttop + j, ttop + i)]
    cap = len(pos) - 1
    for i in range(n):
        faces.append((ttop + i, ttop + (i + 1) % n, cap))
    return pos, np.asarray(faces)


def test_slightly_sagging_wide_bottom_is_cut():
    pos, faces = _dome_bottom()
    got = auto_floor_cut(pos, faces)
    assert got is not None
    assert got["contact_before_mm2"] < 150          # 탁이처럼 점으로 닿음
    assert got["cut_mm"] == 3.0                     # 키 60mm 의 5%
    assert got["contact_after_mm2"] > 10 * max(got["contact_before_mm2"], 1)


def test_flat_bottom_is_left_alone():
    s = 30.0
    box = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float) * s
    bf = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                   [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    assert auto_floor_cut(box, bf) is None
    assert abs(section_area(box, bf, 15.0) - 900.0) < 40


def test_cut_depth_is_capped():
    pos, faces = _dome_bottom(height=300.0)
    assert auto_floor_cut(pos, faces)["cut_mm"] == 6.0


def test_explicit_zero_disables_auto_cut(monkeypatch, tmp_path: Path):
    import alture_jarvis.gen3d.printing as pr

    called = []
    monkeypatch.setattr(pr, "auto_floor_cut", lambda *a, **k: called.append(1) or {"cut_mm": 4.0})
    # 0 을 주면 자동 판정을 부르지도 않는다(사람이 「자르지 마」라고 한 것)
    src = Path(pr.__file__).read_text(encoding="utf-8")
    assert "auto_floor_cut(pos, faces) if floor_cut_mm is None and not cut else None" in src


def test_support_summary_bands(tmp_path: Path):
    g = tmp_path / "plate_1.gcode"
    g.write_text("\n".join([
        "; FEATURE: Support", "G1 Z0.2", "G1 X1 E2.0", "G1 X2 E-0.5",      # 바닥 띠(0.2mm) · 되감기는 안 셈
        "; FEATURE: Outer wall", "G1 X3 E9.0",                                # 서포트 아님
        "; FEATURE: Support interface", "G1 Z5.0", "G1 X4 E1.5",
        "; FEATURE: Support", "G1 Z30.4", "G1 X5 E3.0",
    ]), encoding="utf-8")
    s = support_summary(g)
    assert s["support_mm"] == round(2.0 + 1.5 + 3.0) and s["interface_mm"] == 2
    assert s["bottom_support_mm"] == 2 and s["support_top_z_mm"] == 30.4


def test_support_summary_on_real_takhi_slice_if_present():
    g = Path(r"D:\takhi_3d\split\sweep\cut4\slice_기본30\plate_1.gcode")
    if not g.is_file():
        return
    s = support_summary(g)
    assert s["bottom_support_mm"] == 171 and s["support_top_z_mm"] == 53.6   # 11-24 손으로 센 값과 같다
