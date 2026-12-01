"""발 높이 맞추기(11-27 · 마스코트 실물: 오른발은 판에 닿고 왼발이 0.22mm 떠 그 밑에 받침이 깔림 → 떼니 거미줄 자국).
옛 자동 자르기(`auto_floor_cut`)는 닿는 넓이 합계(405mm²)만 봐서 못 잡았다."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from alture_jarvis.gen3d.printing import auto_floor_cut, level_feet

_BOX_F = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                   [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])


def _box(x0, y0, z0, x1, y1, z1):
    return np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                     [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], float)


def _two_feet(lift: float, three: bool = False):
    """발(15×15mm) 둘(또는 셋) 위에 몸통 — 한 발만 lift mm 들어 올린다. 상자끼리 겹쳐도 단면 칠하기는 바깥 테두리로 센다."""
    parts = [_box(-25, -7.5, 0.0, -10, 7.5, 6.0), _box(10, -7.5, lift, 25, 7.5, 6.0)]
    if three:
        parts.append(_box(-7.5, 15, 0.0, 7.5, 30, 6.0))
    parts.append(_box(-30, -12, 4.0, 30, 35 if three else 12, 60.0))
    pos = np.vstack(parts)
    faces = np.vstack([_BOX_F + 8 * i for i in range(len(parts))])
    return pos, faces


def test_one_foot_slightly_up_is_levelled():
    pos, faces = _two_feet(0.3)
    got = level_feet(pos, faces)
    assert got is not None and got["feet"] == 2
    assert 0.25 <= got["gap_mm"] <= 0.35
    assert 0.3 < got["cut_mm"] <= 0.6            # 뜬 발이 넉넉히 닿는 곳 + 반 칸
    assert auto_floor_cut(pos, faces) is None      # 옛 판정은 못 잡던 꼴(합계 넓이 넉넉)


def test_level_feet_are_left_alone():
    pos, faces = _two_feet(0.0)
    assert level_feet(pos, faces) is None


def test_tiny_gap_is_left_alone():
    pos, faces = _two_feet(0.03)                   # 첫 층이 눌러 붙이는 차이
    assert level_feet(pos, faces) is None


def test_lifted_foot_on_purpose_is_left_alone():
    pos, faces = _two_feet(2.5)                    # 차는 발 · 걷는 꼴 — 자르면 모양이 망가진다
    assert level_feet(pos, faces) is None


def test_single_base_is_left_alone():
    pos = _box(-20, -20, 0, 20, 20, 50)
    assert level_feet(pos, _BOX_F) is None


def test_three_feet_one_up():
    pos, faces = _two_feet(0.4, three=True)
    got = level_feet(pos, faces)
    assert got is not None and got["feet"] == 3 and got["cut_mm"] > 0.4


def test_prepare_print_uses_level_feet_only_when_no_cut_given():
    import alture_jarvis.gen3d.printing as pr

    src = Path(pr.__file__).read_text(encoding="utf-8")
    assert "level = level_feet(pos, faces) if floor_cut_mm is None and not cut else None" in src
    assert 'report["floor_level_feet"] = level' in src


def test_real_mascot_if_present():
    p = Path(r"C:\Users\user\Documents\Sonjari\gen3d\g3_20261127_042040_3771c9\print_v1\mascot_eye_v2_s42_70mm.stl")
    if not p.is_file():
        return
    b = p.read_bytes()
    n = int.from_bytes(b[80:84], "little")
    a = np.frombuffer(b[84:84 + n * 50], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    v = a["v"].reshape(-1, 3).astype(float)
    got = level_feet(v, np.arange(len(v)).reshape(-1, 3))
    assert got is not None and got["feet"] == 2 and 0.15 <= got["gap_mm"] <= 0.3   # 11-27 손으로 잰 왼발 0.22mm
