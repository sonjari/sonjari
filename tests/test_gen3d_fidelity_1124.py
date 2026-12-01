"""의도 점수(`gen3d/fidelity.py`) — 맞는 모양이 틀린 모양보다 높게 나오나 (11-24 · 3D 2차 개혁).

일부러 깨 보는 쪽으로: 「점수가 나온다」가 아니라 「같은 그림에 대해 더 닮은 3D 가 더 높다」를 본다.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from alture_jarvis.gen3d import fidelity
from alture_jarvis.gen3d.glb import Mesh


def _box(w: float, h: float, d: float, yaw_deg: float = 0.0) -> Mesh:
    """가운데 원점 상자(glTF 축: y 위). 면을 잘게 나눠 점이 고르게 찍히게 한다."""
    n = 60  # 12 로 하면 점 사이가 그림 8칸 — 닫힘(1칸)이 못 메워 실루엣이 듬성해진다(저폴리 한계 · 모듈 설명에 적음)
    pts, faces = [], []

    def quad(origin, du, dv):
        base = len(pts)
        for i in range(n + 1):
            for j in range(n + 1):
                pts.append(origin + du * (i / n) + dv * (j / n))
        for i in range(n):
            for j in range(n):
                a = base + i * (n + 1) + j
                b, c, e = a + 1, a + n + 1, a + n + 2
                faces.extend([(a, c, b), (b, c, e)])

    x, y, z = w / 2, h / 2, d / 2
    X, Y, Z = np.array([w, 0, 0.0]), np.array([0, h, 0.0]), np.array([0, 0, d * 1.0])
    quad(np.array([-x, -y, z]), X, Y)
    quad(np.array([-x, -y, -z]), X, Y)
    quad(np.array([-x, -y, -z]), Z, Y)
    quad(np.array([x, -y, -z]), Z, Y)
    quad(np.array([-x, y, -z]), X, Z)
    quad(np.array([-x, -y, -z]), X, Z)
    p = np.array(pts, dtype=np.float64)
    a = math.radians(yaw_deg)
    rot = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    return Mesh(positions=p @ rot.T, faces=np.array(faces, dtype=np.int64))


def _picture(tmp: Path, w: int, h: int, name: str, alpha: bool = False) -> Path:
    """흰 바탕(또는 투명) 가운데에 회색 직사각형 하나."""
    side = 256
    if alpha:
        img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        fill = (200, 200, 200, 255)
    else:
        img = Image.new("RGB", (side, side), (255, 255, 255))
        fill = (200, 200, 200)
    x0, y0 = (side - w) // 2, (side - h) // 2
    img.paste(fill, (x0, y0, x0 + w, y0 + h))
    path = tmp / name
    img.save(path)
    return path


def test_right_shape_beats_wrong_shape(tmp_path: Path) -> None:
    tall = _picture(tmp_path, 60, 180, "tall.png")
    right = fidelity.measure(_box(1.0, 3.0, 1.0), tall)
    wrong = fidelity.measure(_box(3.0, 1.0, 3.0), tall)  # 납작하고 넓다 — 어느 각도로 봐도 키 큰 그림과 안 맞는다
    assert right["shape_iou"] > 0.8
    assert right["score"] > wrong["score"] + 0.2


def test_finds_the_turned_pose(tmp_path: Path) -> None:
    """trellis 는 물체를 제 자세로 놓는다 — 90° 돌아 있어도 각도 찾기로 맞춰야 한다."""
    pic = _picture(tmp_path, 180, 90, "wide.png")
    straight = fidelity.measure(_box(2.0, 1.0, 0.4), pic)
    turned = fidelity.measure(_box(2.0, 1.0, 0.4, yaw_deg=90), pic)
    assert abs(straight["shape_iou"] - turned["shape_iou"]) < 0.05
    assert turned["shape_iou"] > 0.8


def test_transparent_picture_uses_alpha(tmp_path: Path) -> None:
    pic = _picture(tmp_path, 60, 180, "tall_rgba.png", alpha=True)
    mask, _rgb = fidelity.input_mask(pic)
    assert mask.any() and mask.mean() < 0.6  # 바탕이 물체로 잡히지 않는다
    assert fidelity.measure(_box(1.0, 3.0, 1.0), pic)["shape_iou"] > 0.8


def test_empty_picture_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "blank.png"
    Image.new("RGB", (128, 128), (255, 255, 255)).save(path)
    with pytest.raises(ValueError):
        fidelity.input_mask(path)


def test_sheet_is_written(tmp_path: Path) -> None:
    pic = _picture(tmp_path, 60, 180, "tall.png")
    out = fidelity.measure(_box(1.0, 3.0, 1.0), pic, sheet=tmp_path / "s" / "sheet.png")
    assert Path(out["sheet"]).exists()
    assert set(out) >= {"shape_iou", "color_sim", "score", "best_view", "only_in_image", "only_in_3d", "note"}


def test_rank_puts_better_first_and_missing_last() -> None:
    rows = [{"job_id": "a", "fidelity": {"score": 0.4}}, {"job_id": "b"}, {"job_id": "c", "fidelity": {"score": 0.9}}]
    assert [r["job_id"] for r in fidelity.rank(rows)] == ["c", "a", "b"]
