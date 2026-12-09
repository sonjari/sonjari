"""의도 점수 — 넣은 그림과 구운 3D 가 얼마나 같은가 (2026-11-23 · 3D 팩 2차 개혁 1번).

계기(대표 11-23): 「제일 핵심은 모델링 — 클로드가 그린 그림과 프롬프트가 사용자 의도대로 3D 가 되나」. 생성 모델에는 그림 한 장만
들어가고(runner `_command`), 씨앗만 바꿔도 결과가 크게 갈린다(11-15 리락쿠마: 셋 중 하나만 뒤 · 바닥 매끈). 그런데 「어느 판이
그림과 더 같나」를 재는 숫자가 없어서 판 고르기가 클로드 눈에만 기댔다. 이 모듈은 그 숫자를 결정론으로 낸다.

어떻게:
- 그림 쪽: `check.py` 와 같은 규칙으로 물체 가림막(투명도 또는 가장자리 바탕색과의 거리)을 따고, 물체 상자로 잘라 정사각형에 맞춘다.
- 3D 쪽: ★ trellis 는 입력 카메라 각도를 지키지 않고 물체를 제 자세로 놓으며 판마다 좌우가 뒤집히기도 한다(preview.py 11-14 실측).
  그래서 좌우 15° 마다 24방향 × 위아래 3단 × 좌우 뒤집기(144가지)로 실루엣을 찍어 **그림과 가장 잘 겹치는 각도**를 찾는다.
  실루엣은 면을 하나씩 그리지 않고 꼭짓점 · 면 가운데 점을 칸에 찍은 뒤 닫힘(불렸다 깎기)으로 메운다 — 144번이라 빨라야 한다.
- 숫자: shape_iou(모양 겹침 0~1) · color_sim(그 각도에서 겹친 칸의 색 닮음 0~1) · score(0.7 · 모양 + 0.3 · 색).
- 그림: 겹침 판(그림 · 3D 실루엣 · 겹침 — 초록 같음 / 빨강 그림에만 / 파랑 3D 에만)을 남긴다. 판정은 사람과 클로드가 한다.

★ 11-24 실측 — 아직 고르는 자로 쓰지 말 것: 탁이 정면 그림에 6판을 대 보니 사람 눈으로 가장 닮은 판(Pixal3D 한 장 · 대표 판정)이
0.668 로 꼴찌, 얼굴이 흐려진 네 장판이 0.751 로 1등이었다. 96칸 실루엣 + 평균 색이라 얼굴 잔결은 안 잡히고 전체 밝기 차가 색 점수를
끌어내린다. 앞을 안 건드린 「뒤 칠하기」판은 한 장판과 같은 점수(0.669)로 나와 일관성은 맞았다. 쓰려면 얼굴 쪽 잔결 비교(더 큰 칸 ·
특징 비교)부터 붙이고, 사람 판정과 양방향으로 다시 대 본다. 지금은 연구용 — `gen_3d` 에 붙이지 않았다.

한계(정직하게): 실루엣을 점으로 찍으므로 **면을 크게 줄인 모양(저폴리 · 큰 면)은 점이 듬성해 점수가 낮게 나온다**
(11-24 시험: 한 변 12칸 상자 0.58 → 60칸 0.9+). 굽기 결과(수십만 꼭짓점)에 쓰고, 면 줄이기 뒤에는 쓰지 않는다. 그림에 보이는 쪽만 잰다 — 뒤 · 바닥은 이 숫자로 모른다(6방향 판으로 본다). 직교 투영이라 원근이 센 그림은 조금 낮게
나온다. 문턱은 두지 않는다 — 같은 그림의 여러 판을 **줄 세우는 데** 쓴다(서로 다른 그림의 점수끼리는 견주지 않는다).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .glb import Mesh

SIDE = 96
YAWS = tuple(range(0, 360, 15))
PITCHES = (-10.0, 10.0, 25.0)
SHAPE_WEIGHT = 0.7
#: 꼭짓점이 너무 많으면 이만큼만 고르게 뽑는다(실루엣에는 충분하다).
MAX_POINTS = 400_000


def input_mask(path: Path, side: int = SIDE) -> tuple[np.ndarray, np.ndarray]:
    """넣은 그림 → (물체 가림막 bool side×side, 색 float side×side×3). 물체 상자로 잘라 정사각형 가운데에 둔다."""
    from . import check

    rgb, alpha, _size = check._load(Path(path))
    if float((check._border(alpha) < 16).mean()) > 0.5:
        mask = alpha >= 128
    else:
        border = check._border(rgb)
        bg = np.median(border, axis=0)
        mask = np.linalg.norm(rgb - bg, axis=2) > check.BG_DISTANCE
    if not mask.any():
        raise ValueError("그림에서 물체를 못 찾았다(바탕과 구별이 안 된다)")
    ys, xs = np.nonzero(mask)
    return _square(mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1],
                   rgb[ys.min():ys.max() + 1, xs.min():xs.max() + 1], side)


def _square(mask: np.ndarray, rgb: np.ndarray, side: int) -> tuple[np.ndarray, np.ndarray]:
    from PIL import Image

    h, w = mask.shape
    n = max(h, w)
    pad_m = np.zeros((n, n), dtype=bool)
    pad_c = np.zeros((n, n, 3), dtype=np.float32)
    oy, ox = (n - h) // 2, (n - w) // 2
    pad_m[oy:oy + h, ox:ox + w] = mask
    pad_c[oy:oy + h, ox:ox + w] = rgb
    m = np.asarray(Image.fromarray((pad_m * 255).astype(np.uint8)).resize((side, side), Image.Resampling.BILINEAR)) >= 128
    c = np.asarray(Image.fromarray(np.clip(pad_c, 0, 255).astype(np.uint8)).resize((side, side), Image.Resampling.BILINEAR),
                   dtype=np.float32)
    return m, c


def _points(mesh: Mesh) -> tuple[np.ndarray, np.ndarray]:
    """실루엣용 점(꼭짓점 + 면 가운데)과 그 색(바탕색 그림에서). 너무 많으면 고르게 줄인다."""
    from .preview import face_colors

    tri = mesh.positions[mesh.faces]
    centers = tri.mean(axis=1)
    pts = np.concatenate([mesh.positions, centers])
    fc = face_colors(mesh).astype(np.float32)
    vc = np.full((len(mesh.positions), 3), np.nan, dtype=np.float32)
    # 꼭짓점 색 = 그 꼭짓점을 쓰는 면 색 하나(마지막 것) — 실루엣 색 비교에는 충분하다
    vc[mesh.faces.reshape(-1)] = np.repeat(fc, 3, axis=0)
    vc = np.where(np.isnan(vc), 200.0, vc)
    cols = np.concatenate([vc, fc])
    if len(pts) > MAX_POINTS:
        pick = np.linspace(0, len(pts) - 1, MAX_POINTS).astype(np.int64)
        pts, cols = pts[pick], cols[pick]
    return pts, cols


def _view(yaw_deg: float, pitch_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """보는 방향 · 오른쪽 축 · 위 축. yaw 0 · pitch 0 = 앞(+z)에서 물체를 본다(preview 의 「앞」). pitch + = 위에서 내려다봄."""
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    view = np.array([-math.sin(y) * math.cos(p), -math.sin(p), -math.cos(y) * math.cos(p)])
    world_up = np.array([0.0, 1.0, 0.0])
    right = np.cross(view, world_up)
    right /= np.linalg.norm(right)
    up = np.cross(right, view)
    return view, right, up


def _close(mask: np.ndarray) -> np.ndarray:
    """닫힘 한 번(불렸다 깎기) — 찍은 점 사이 빈칸을 메운다."""
    def grow(m: np.ndarray) -> np.ndarray:
        out = m.copy()
        out[1:] |= m[:-1]; out[:-1] |= m[1:]; out[:, 1:] |= m[:, :-1]; out[:, :-1] |= m[:, 1:]
        return out

    def shrink(m: np.ndarray) -> np.ndarray:
        return ~grow(~m)

    return shrink(grow(mask))


def _splat(pts: np.ndarray, right: np.ndarray, up: np.ndarray, mirror: bool, side: int,
           view: np.ndarray | None = None, cols: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray | None]:
    u = pts @ right
    v = pts @ up
    if mirror:
        u = -u
    lo_u, hi_u, lo_v, hi_v = u.min(), u.max(), v.min(), v.max()
    span = max(hi_u - lo_u, hi_v - lo_v, 1e-12)
    cu, cv = (lo_u + hi_u) / 2, (lo_v + hi_v) / 2
    x = np.clip(((u - cu) / span + 0.5) * (side - 1), 0, side - 1).round().astype(np.int64)
    y = np.clip((0.5 - (v - cv) / span) * (side - 1), 0, side - 1).round().astype(np.int64)
    mask = np.zeros((side, side), dtype=bool)
    mask[y, x] = True
    mask = _close(mask)
    if cols is None or view is None:
        return mask, None
    # 색: 칸마다 카메라에 가장 가까운 점의 색
    depth = pts @ view
    order = np.argsort(-depth)  # 먼 것부터 써서 가까운 것이 덮는다
    img = np.full((side, side, 3), np.nan, dtype=np.float32)
    img[y[order], x[order]] = cols[order]
    return mask, img


def measure(mesh: Mesh, image: Path, *, side: int = SIDE, sheet: Path | None = None) -> dict[str, Any]:
    """구운 3D 와 넣은 그림의 의도 점수. sheet 를 주면 겹침 판 png 를 거기 쓴다."""
    want, want_rgb = input_mask(image, side)
    pts, cols = _points(mesh)
    best = (-1.0, 0.0, 0.0, False)
    for pitch in PITCHES:
        for yaw in YAWS:
            _v, right, up = _view(yaw, pitch)
            for mirror in (False, True):
                got, _ = _splat(pts, right, up, mirror, side)
                inter = int((got & want).sum())
                union = int((got | want).sum())
                iou = inter / union if union else 0.0
                if iou > best[0]:
                    best = (iou, float(yaw), float(pitch), mirror)
    iou, yaw, pitch, mirror = best
    view, right, up = _view(yaw, pitch)
    got, got_rgb = _splat(pts, right, up, mirror, side, view=view, cols=cols)
    both = got & want & ~np.isnan(got_rgb[..., 0])
    if both.any():
        dist = np.linalg.norm(want_rgb[both] - got_rgb[both], axis=1)
        color_sim = float(1.0 - np.clip(dist / 441.7, 0, 1).mean())
    else:
        color_sim = 0.0
    out = {
        "shape_iou": round(float(iou), 3),
        "color_sim": round(color_sim, 3),
        "score": round(SHAPE_WEIGHT * float(iou) + (1 - SHAPE_WEIGHT) * color_sim, 3),
        "best_view": {"yaw": yaw, "pitch": pitch, "mirror": bool(mirror)},
        "only_in_image": round(float((want & ~got).sum()) / max(int(want.sum()), 1), 3),
        "only_in_3d": round(float((got & ~want).sum()) / max(int(got.sum()), 1), 3),
        "note": "그림에 보이는 쪽만 잰다(뒤 · 바닥은 6방향 판으로) · 같은 그림의 여러 판을 줄 세우는 데 쓴다",
    }
    if sheet is not None:
        out["sheet"] = _write_sheet(want, want_rgb, got, got_rgb, Path(sheet))
    return out


def _write_sheet(want: np.ndarray, want_rgb: np.ndarray, got: np.ndarray, got_rgb: np.ndarray | None, target: Path) -> str:
    from PIL import Image

    side = want.shape[0]
    scale = 4
    a = np.where(want[..., None], want_rgb, 245).astype(np.uint8)
    b = np.full((side, side, 3), 245, dtype=np.uint8)
    if got_rgb is not None:
        ok = got & ~np.isnan(got_rgb[..., 0])
        b[ok] = np.clip(got_rgb[ok], 0, 255).astype(np.uint8)
        b[got & ~ok] = 160
    c = np.full((side, side, 3), 245, dtype=np.uint8)
    c[want & got] = (90, 180, 90)
    c[want & ~got] = (220, 70, 70)
    c[got & ~want] = (70, 110, 220)
    row = np.concatenate([a, b, c], axis=1)
    img = Image.fromarray(row).resize((row.shape[1] * scale, side * scale), Image.Resampling.NEAREST)
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target)
    return str(target)


def part_overlap(reference, rendered) -> dict[str, Any]:
    """이미 정렬된 같은 크기의 머리 컷아웃에서 부위별 IoU. 양쪽 다 비면 None."""
    from .char.parts import masks

    if reference.size != rendered.size:
        raise ValueError("부위 겹침에는 같은 크기의 정렬된 그림이 필요하다")
    left, right = masks(reference), masks(rendered)
    result = {}
    for name, wanted in left.items():
        found = right[name]
        common = int((wanted & found).sum())
        union = int((wanted | found).sum())
        result[name] = {"intersection": common, "union": union, "iou": common / union if union else None,
                        "reference": int(wanted.sum()), "rendered": int(found.sum())}
    return result


def rank(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[{job_id, fidelity}] → 점수 높은 차례. 점수가 없는 판은 뒤로."""
    return sorted(rows, key=lambda r: -(r.get("fidelity") or {}).get("score", -1))
