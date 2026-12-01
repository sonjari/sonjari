# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""치수 부품 — 레시피 + 숫자 → 프린트 파일 (2026-11-24 · 설계 `docs/설계_3D3차_전체정리_2026-11-24.ko.md` §4).

모델이 없다. 같은 숫자 → 같은 바이트. 부품은 **위에서 본 높이 지도(바닥에서 솟은 기둥들)**로 짠다:
칸마다 높이 h(0 = 빈칸)를 주면 닫힌 메시(윗면 · 바닥 · 높이가 다른 이웃 사이 옆벽)가 나온다.
옆벽은 부품 안의 모든 높이 층에서 잘라 꼭짓점을 맞춘다(T 이음 없음 · 슬라이서가 고칠 것이 없게).
바닥에서 솟은 꼴만 되므로 공중에 뜬 턱이 없다 — 지지대 없이 뽑힌다(털이판 턱은 바닥부터 이어진 계단 벽).

레시피는 `RECIPES` 에 이름 · 칸(기본값 · 범위 · 단위 · 뜻) · 출처를 적고 `build(params, tile)` 가 부품별 높이 지도를 돌려준다.
판(기본 256mm)보다 크면 폭 방향으로 같은 조각 여럿으로 나눈다.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

#: 판 가장자리 여유(mm) — 판 크기에서 이만큼 빼고 나눈다.
BED_MARGIN_MM = 5.0
#: 높이 층 맞춤(mm) — 돌기처럼 둥근 높이를 이 간격으로 묶어 옆벽 층 수를 줄인다(층 높이 0.2 와 같게).
LEVEL_STEP_MM = 0.2
MIN_WALL_MM = 1.6
NOZZLE_MM = 0.4


class PartError(ValueError):
    pass


@dataclass
class Param:
    default: float
    lo: float
    hi: float
    unit: str
    what: str


@dataclass
class Recipe:
    name: str
    title: str
    what: str
    params: dict[str, Param]
    build: Callable[[dict[str, float], float], list[tuple[str, np.ndarray, float]]]
    #: 폭 방향(나누는 쪽) 칸 이름 · 깊이 칸 이름 — 판보다 크면 폭을 나눈다.
    width_key: str = "width"
    depth_key: str = "depth"
    source: str = "손자리 자체(11-24 · 3D 팩 라이선스와 같음)"
    checks: Callable[[dict[str, float]], list[str]] | None = None
    notes: list[str] = field(default_factory=list)


# ── 높이 지도 → 닫힌 메시 ───────────────────────────────────────────────

def fill_diagonal_pinches(h: np.ndarray, max_rounds: int = 50) -> np.ndarray:
    """2×2 칸에서 높은 둘이 대각선으로만 맞닿으면(어떤 높이에서 바둑판) 세로 모서리 하나를 면 넷이 나눠 써 닫힘이 깨진다
    (11-24 반례 시험이 잡음). 낮은 둘 중 높은 쪽을 대각선 둘의 낮은 높이까지 올려 메운다 — 칸 하나(격자 칸 크기)만 바뀐다."""
    h = h.copy()
    for _ in range(max_rounds):
        a, b = h[:-1, :-1], h[1:, :-1]
        c, d = h[:-1, 1:], h[1:, 1:]
        changed = False
        # a · d 대각선이 높고 b · c 가 낮음
        m = np.minimum(a, d) > np.maximum(b, c)
        if m.any():
            target = np.minimum(a, d)
            ii, jj = np.nonzero(m)
            for i, j in zip(ii.tolist(), jj.tolist()):
                if h[i + 1, j] >= h[i, j + 1]:
                    h[i + 1, j] = target[i, j]
                else:
                    h[i, j + 1] = target[i, j]
            changed = True
        a, b = h[:-1, :-1], h[1:, :-1]
        c, d = h[:-1, 1:], h[1:, 1:]
        m = np.minimum(b, c) > np.maximum(a, d)
        if m.any():
            target = np.minimum(b, c)
            ii, jj = np.nonzero(m)
            for i, j in zip(ii.tolist(), jj.tolist()):
                if h[i, j] >= h[i + 1, j + 1]:
                    h[i, j] = target[i, j]
                else:
                    h[i + 1, j + 1] = target[i, j]
            changed = True
        if not changed:
            return h
    return h


def heightfield_mesh(height: np.ndarray, pitch: float) -> tuple[np.ndarray, np.ndarray]:
    """height[i, j] = (x 칸 i, y 칸 j) 기둥 높이(mm · 0 = 빈칸). 바닥 z=0. 돌려주는 면은 바깥을 본다(반시계)."""
    h = np.round(np.asarray(height, dtype=np.float64) / LEVEL_STEP_MM) * LEVEL_STEP_MM
    h[h < LEVEL_STEP_MM / 2] = 0.0
    h = fill_diagonal_pinches(h)
    nx, ny = h.shape
    levels = np.unique(np.concatenate([[0.0], h[h > 0]]))
    level_index = {float(v): k for k, v in enumerate(levels)}
    verts: dict[tuple[int, int, int], int] = {}
    pos: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []

    def vid(ci: int, cj: int, lk: int) -> int:
        key = (ci, cj, lk)
        got = verts.get(key)
        if got is None:
            got = verts[key] = len(pos)
            pos.append((ci * pitch, cj * pitch, float(levels[lk])))
        return got

    def quad(a: int, b: int, c: int, d: int) -> None:
        faces.append((a, b, c))
        faces.append((a, c, d))

    ii, jj = np.nonzero(h > 0)
    for i, j in zip(ii.tolist(), jj.tolist()):
        top = level_index[float(h[i, j])]
        quad(vid(i, j, top), vid(i + 1, j, top), vid(i + 1, j + 1, top), vid(i, j + 1, top))   # 위(+z)
        quad(vid(i, j, 0), vid(i, j + 1, 0), vid(i + 1, j + 1, 0), vid(i + 1, j, 0))           # 바닥(-z)

    def pad(a: np.ndarray) -> np.ndarray:
        return np.pad(a, 1)

    hp = pad(h)
    # x 방향 경계(칸 i 와 i+1 사이 · 모서리 x = i+1): 왼쪽 hl · 오른쪽 hr
    for i in range(-1, nx):
        hl, hr = hp[i + 1, 1:-1], hp[i + 2, 1:-1]
        for j in np.nonzero(hl != hr)[0].tolist():
            a, b = float(hl[j]), float(hr[j])
            lo, hi = level_index[min(a, b)], level_index[max(a, b)]
            x = i + 1
            for lk in range(lo, hi):
                if a > b:   # 벽이 +x 를 봄
                    quad(vid(x, j, lk), vid(x, j + 1, lk), vid(x, j + 1, lk + 1), vid(x, j, lk + 1))
                else:       # -x
                    quad(vid(x, j, lk), vid(x, j, lk + 1), vid(x, j + 1, lk + 1), vid(x, j + 1, lk))
    # y 방향 경계(칸 j 와 j+1 사이 · 모서리 y = j+1)
    for j in range(-1, ny):
        hb, hf = hp[1:-1, j + 1], hp[1:-1, j + 2]
        for i in np.nonzero(hb != hf)[0].tolist():
            a, b = float(hb[i]), float(hf[i])
            lo, hi = level_index[min(a, b)], level_index[max(a, b)]
            y = j + 1
            for lk in range(lo, hi):
                if a > b:   # +y
                    quad(vid(i, y, lk), vid(i, y, lk + 1), vid(i + 1, y, lk + 1), vid(i + 1, y, lk))
                else:       # -y
                    quad(vid(i, y, lk), vid(i + 1, y, lk), vid(i + 1, y, lk + 1), vid(i, y, lk + 1))
    return np.asarray(pos, dtype=np.float64), np.asarray(faces, dtype=np.int64)


def _grid(w_mm: float, d_mm: float, pitch: float) -> tuple[np.ndarray, np.ndarray]:
    """칸 가운데 좌표(mm) — x(폭) · y(깊이)."""
    nx, ny = max(1, round(w_mm / pitch)), max(1, round(d_mm / pitch))
    x = (np.arange(nx) + 0.5) * pitch
    y = (np.arange(ny) + 0.5) * pitch
    return np.meshgrid(x, y, indexing="ij")


# ── 레시피: 고양이 모래 털이판 ─────────────────────────────────────────

def _litter_mat(p: dict[str, float], tile_w: float) -> list[tuple[str, np.ndarray, float]]:
    pitch = p["pitch"]
    d, h = p["depth"], p["height"]
    wall, ledge, ledge_z, clr = p["wall"], p["ledge"], p["height"] - 4.0, p["clearance"]
    # 받침 통: 바닥 · 바깥 벽(전체 높이) · 안쪽 계단 턱(바닥부터 ledge_z 까지 — 공중에 안 뜸)
    X, Y = _grid(tile_w, d, pitch)
    edge = np.minimum.reduce([X, tile_w - X, Y, d - Y])
    tray = np.full(X.shape, p["floor"])
    tray[edge < wall + ledge] = ledge_z
    tray[edge < wall] = h
    # 윗판: 통 안쪽 - 틈 · 두께 grate_t 를 ledge_z 위에 얹음 → 윗판 꼭대기 = h(통 테와 같은 높이) · 돌기는 그 위
    gw, gd = tile_w - 2 * (wall + clr), d - 2 * (wall + clr)
    GX, GY = _grid(gw, gd, pitch)
    t, rim, bar, gap = p["height"] - ledge_z, p["rim"], p["bar"], p["gap"]
    gedge = np.minimum.reduce([GX, gw - GX, GY, gd - GY])
    inner_w = gw - 2 * rim
    n_bars = max(1, int((inner_w - gap) // (bar + gap)))
    used = n_bars * bar + (n_bars + 1) * gap
    x0 = rim + (inner_w - used) / 2 + gap
    centers = x0 + bar / 2 + np.arange(n_bars) * (bar + gap)
    grate = np.zeros(GX.shape)
    grate[gedge < rim] = t
    on_bar = np.zeros(GX.shape, dtype=bool)
    for c in centers:
        on_bar |= np.abs(GX - c) <= bar / 2
    grate[on_bar] = t
    # 가로 보강(아래 절반 두께 · 틈이 위에서는 이어져 보임)
    step = p["rib_step"]
    ys = np.arange(rim + step, gd - rim - step / 2, step)
    for yc in ys:
        band = (np.abs(GY - yc) <= 1.5) & (grate == 0) & (gedge >= rim)
        grate[band] = t / 2
    # 돌기: 막대 위 반구(높이 bump_r · 간격 bump_step)
    r, bs = p["bump_r"], p["bump_step"]
    if r > 0:
        by = np.arange(rim + bs / 2, gd - rim, bs)
        for c in centers:
            for yc in by:
                dist2 = (GX - c) ** 2 + (GY - yc) ** 2
                dome = np.sqrt(np.clip(r * r - dist2, 0, None))
                m = (dist2 < r * r) & on_bar
                grate[m] = np.maximum(grate[m], t + dome[m])
    return [("tray", tray, pitch), ("grate", grate, pitch)]


def _litter_checks(p: dict[str, float]) -> list[str]:
    bad = []
    if p["gap"] <= 3 * NOZZLE_MM:
        bad.append(f"틈 {p['gap']}mm 는 너무 좁다(노즐 {NOZZLE_MM} 의 3배 넘게)")
    if p["bar"] < MIN_WALL_MM * 2:
        bad.append(f"막대 {p['bar']}mm 는 약하다({MIN_WALL_MM * 2}mm 이상)")
    if p["wall"] < MIN_WALL_MM:
        bad.append(f"벽 {p['wall']}mm 는 얇다({MIN_WALL_MM}mm 이상)")
    if p["height"] - 4.0 <= p["floor"] + 5:
        bad.append("높이가 너무 낮아 모래 모일 자리가 없다(높이 ≥ 바닥 + 10mm)")
    if p["bump_r"] * 2 > p["bar"] + 1e-9:
        bad.append(f"돌기 지름 {p['bump_r'] * 2}mm 가 막대 {p['bar']}mm 보다 크다")
    return bad


RECIPES: dict[str, Recipe] = {
    "litter_mat": Recipe(
        name="litter_mat", title="고양이 모래 털이판",
        what="화장실 입구 앞 디딤판 — 받침 통 + 얹는 윗판(막대 · 틈 · 돌기). 발가락 사이 모래가 틈으로 떨어져 통에 모임 · 윗판만 들어서 비움.",
        params={
            "width": Param(300, 80, 800, "mm", "전체 폭(입구 폭 + 양옆 여유 · 입구 20cm 면 30cm)"),
            "depth": Param(250, 80, 256 - BED_MARGIN_MM, "mm", "깊이(판 안 · 한 걸음 디딤)"),
            "height": Param(40, 20, 80, "mm", "윗판 꼭대기 높이(화장실 턱의 절반쯤)"),
            "gap": Param(6, 2, 15, "mm", "틈 폭(두부 모래 6 · 짐작 — 한 조각 먼저 뽑아 확인)"),
            "bar": Param(6, 3.2, 15, "mm", "막대 폭"),
            "bump_r": Param(2.6, 0, 6, "mm", "돌기 반지름(0 = 없음)"),
            "bump_step": Param(14, 6, 40, "mm", "돌기 간격"),
            "rim": Param(8, 4, 20, "mm", "윗판 테두리"),
            "rib_step": Param(60, 20, 200, "mm", "가로 보강 간격"),
            "wall": Param(2.4, 1.6, 6, "mm", "통 벽 두께"),
            "ledge": Param(3, 2, 8, "mm", "윗판 얹는 턱 폭"),
            "floor": Param(2, 1.2, 5, "mm", "통 바닥 두께"),
            "clearance": Param(0.4, 0.1, 1.5, "mm", "윗판 · 통 사이 틈"),
            "pitch": Param(0.5, 0.25, 1.0, "mm", "격자 칸(작을수록 곱고 파일이 큼)"),
        },
        build=_litter_mat, checks=_litter_checks,
        notes=["윗판은 돌기를 위로 · 평평한 바닥을 판에 — 지지대 없음", "통의 턱은 바닥부터 이어진 계단 벽 — 지지대 없음"],
    ),
}


# ── 만들기 ──────────────────────────────────────────────────────────────

def recipe_card(name: str) -> dict[str, Any]:
    r = RECIPES[name]
    return {"name": r.name, "title": r.title, "what": r.what, "source": r.source,
            "params": {k: {"default": v.default, "range": [v.lo, v.hi], "unit": v.unit, "what": v.what} for k, v in r.params.items()}}


def resolve_params(name: str, given: dict[str, Any] | None) -> tuple[Recipe, dict[str, float]]:
    if name not in RECIPES:
        raise PartError(f"unknown_recipe: {name} — 있는 것: {', '.join(RECIPES)}")
    r = RECIPES[name]
    out: dict[str, float] = {}
    unknown = sorted(set(given or {}) - set(r.params))
    if unknown:
        raise PartError(f"unknown_param: {', '.join(unknown)} — 이 레시피의 칸: {', '.join(r.params)}")
    for key, spec in r.params.items():
        raw = (given or {}).get(key)
        value = spec.default if raw in (None, "") else float(raw)
        if not math.isfinite(value) or not spec.lo <= value <= spec.hi:
            raise PartError(f"out_of_range: {key}={raw} — {spec.lo:g}~{spec.hi:g}{spec.unit} ({spec.what})")
        out[key] = value
    bad = r.checks(out) if r.checks else []
    if bad:
        raise PartError("check_failed: " + " · ".join(bad))
    return r, out


def tile_plan(total_w: float, bed_mm: float) -> tuple[int, float]:
    usable = bed_mm - BED_MARGIN_MM
    n = max(1, math.ceil(total_w / usable))
    return n, total_w / n


def make_part(name: str, given: dict[str, Any] | None, out_dir: Path, *, bed_mm: float = 256.0,
              slice_it: bool = False, printer: str = "Bambu Lab X2D",
              slicer: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """레시피 → out_dir 에 부품마다 STL · 3MF(+ 썰기). 영수증을 돌려준다. 같은 입력 → 같은 바이트."""
    from .printing import check_printable, write_3mf, write_stl
    from .glb import Mesh

    recipe, p = resolve_params(name, given)
    if p[recipe.depth_key] > bed_mm - BED_MARGIN_MM:
        raise PartError(f"too_deep: {recipe.depth_key} {p[recipe.depth_key]:g}mm 는 판({bed_mm:g}mm)에 안 들어간다")
    tiles, tile_w = tile_plan(p[recipe.width_key], bed_mm)
    started = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    parts: list[dict[str, Any]] = []
    for part_name, height, pitch in recipe.build(p, tile_w):
        pos, faces = heightfield_mesh(height, pitch)
        raw_faces = int(len(faces))
        # 평평한 면이 많아 면 줄이기가 잘 먹는다 — 닫힘 · 오차 문턱(ADR-3D-2)을 못 지키면 원래 것 그대로.
        from .simplify import simplify_closed
        sm = simplify_closed(pos, faces)
        pos, faces = sm.positions, sm.faces
        check = check_printable(Mesh(pos, faces))
        dims = (pos.max(axis=0) - pos.min(axis=0)).tolist() if len(pos) else [0, 0, 0]
        stem = f"{recipe.name}_{part_name}"
        stl, mf = out_dir / f"{stem}.stl", out_dir / f"{stem}.3mf"
        write_stl(stl, pos, faces)
        write_3mf(mf, pos, faces, stem)
        item: dict[str, Any] = {"part": part_name, "count": tiles, "dims_mm": [round(v, 1) for v in dims],
                                "faces": int(len(faces)), "faces_before_simplify": raw_faces,
                                "watertight": bool(check.get("watertight")),
                                "files": {"stl": str(stl), "3mf": str(mf)}}
        if slice_it:
            from .slicer import slice_3mf
            sliced = (slicer or slice_3mf)(mf, out_dir / f"slice_{part_name}", printer=printer,
                                           overrides={"enable_support": "0"}, mesh_dims=tuple(dims))
            item["slice"] = {k: sliced.get(k) for k in ("ok", "error", "skipped", "files", "estimate") if k in sliced}
        parts.append(item)
    receipt = {"recipe": recipe.name, "title": recipe.title, "params": p, "bed_mm": bed_mm,
               "tiles": {"count": tiles, "tile_width_mm": round(tile_w, 2),
                         "why": "판보다 넓어서 폭을 나눔" if tiles > 1 else "한 판에 들어감"},
               "parts": parts, "notes": recipe.notes, "source": recipe.source, "sec": round(time.time() - started, 2),
               "how_to_print": f"부품마다 {tiles}개씩 뽑는다(같은 파일) · 지지대 끔 · 프린터로 보내는 것은 사람이 뱀부에서"}
    (out_dir / "part.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
    return receipt
