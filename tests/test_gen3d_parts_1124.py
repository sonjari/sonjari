"""치수 부품(gen3d/parts.py · 11-24) — 레시피 + 숫자 → 닫힌 부품 · 판 나누기 · 검사 · 같은 숫자 같은 바이트."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest

from alture_jarvis.gen3d.glb import Mesh
from alture_jarvis.gen3d.parts import (
    PartError, RECIPES, heightfield_mesh, make_part, recipe_card, resolve_params, tile_plan,
)
from alture_jarvis.gen3d.printing import check_printable


def _closed(pos, faces):
    c = check_printable(Mesh(pos, faces))
    return c["watertight"] and c["boundary_edges"] == 0 and c["non_manifold_edges"] == 0 and c["flipped_edges"] == 0


def test_heightfield_steps_are_closed_and_conforming():
    # 높이가 셋인 계단 · 빈칸이 낀 모양 — T 이음이 있으면 경계 모서리가 남는다
    h = np.zeros((6, 5))
    h[1:5, 1:4] = 2.0
    h[2:4, 2] = 5.0
    h[1, 1] = 3.4
    pos, faces = heightfield_mesh(h, 0.5)
    assert _closed(pos, faces)
    assert pos[:, 2].max() == pytest.approx(5.0)
    assert pos[:, 2].min() == 0.0


def test_heightfield_with_hole_is_one_closed_ring():
    h = np.full((5, 5), 3.0)
    h[2, 2] = 0.0   # 가운데 구멍(틈)
    pos, faces = heightfield_mesh(h, 1.0)
    assert _closed(pos, faces)
    assert check_printable(Mesh(pos, faces))["parts"] == 1


def test_litter_mat_default_tiles_and_dims(tmp_path):
    r = make_part("litter_mat", {}, tmp_path)
    assert r["tiles"]["count"] == 2 and r["tiles"]["tile_width_mm"] == pytest.approx(150.0)
    by = {p["part"]: p for p in r["parts"]}
    assert by["tray"]["dims_mm"] == [150.0, 250.0, 40.0]
    gx, gy, gz = by["grate"]["dims_mm"]
    assert gx == pytest.approx(150 - 2 * (2.4 + 0.4), abs=0.6) and gy == pytest.approx(250 - 2 * (2.4 + 0.4), abs=0.6)
    assert gz == pytest.approx(4.0 + 2.6, abs=0.3)          # 윗판 두께 + 돌기
    assert all(p["watertight"] for p in r["parts"])
    assert all(p["faces"] < p["faces_before_simplify"] for p in r["parts"])   # 면 줄이기가 먹음


def test_same_numbers_same_bytes(tmp_path):
    a = make_part("litter_mat", {"width": 200, "depth": 120, "pitch": 1.0}, tmp_path / "a")
    b = make_part("litter_mat", {"width": 200, "depth": 120, "pitch": 1.0}, tmp_path / "b")
    for pa, pb in zip(a["parts"], b["parts"]):
        ha = hashlib.sha256(open(pa["files"]["stl"], "rb").read()).hexdigest()
        hb = hashlib.sha256(open(pb["files"]["stl"], "rb").read()).hexdigest()
        assert ha == hb


def test_gap_changes_slots():
    _, p6 = resolve_params("litter_mat", {"width": 150, "depth": 100, "pitch": 1.0})
    _, p10 = resolve_params("litter_mat", {"width": 150, "depth": 100, "pitch": 1.0, "gap": 10})
    g6 = RECIPES["litter_mat"].build(p6, 150)[1][1]
    g10 = RECIPES["litter_mat"].build(p10, 150)[1][1]
    assert (g10 == 0).sum() > (g6 == 0).sum()   # 틈을 넓히면 빈칸이 늘어남


@pytest.mark.parametrize("given, word", [
    ({"gap": 1.0}, "out_of_range"),            # 범위 밖
    ({"gap": 1.2, "bar": 6}, "out_of_range"),
    ({"bump_r": 4, "bar": 6}, "check_failed"),  # 돌기가 막대보다 큼
    ({"wall": 1.0}, "out_of_range"),
    ({"colour": 1}, "unknown_param"),
])
def test_bad_numbers_are_refused(given, word):
    with pytest.raises(PartError, match=word):
        resolve_params("litter_mat", given)


def test_unknown_recipe_and_too_deep(tmp_path):
    with pytest.raises(PartError, match="unknown_recipe"):
        make_part("rocket", {}, tmp_path)
    with pytest.raises(PartError, match="too_deep"):
        make_part("litter_mat", {"depth": 250}, tmp_path, bed_mm=180)


def test_tile_plan():
    assert tile_plan(300, 256) == (2, 150.0)
    assert tile_plan(200, 256) == (1, 200.0)
    assert tile_plan(800, 256)[0] == 4


def test_ledge_is_stepped_wall_not_floating():
    # 받침 통의 턱은 바닥부터 이어진 기둥이라 지지대가 필요 없다(높이 지도 꼴이라 공중 부분이 생길 수 없음)
    _, p = resolve_params("litter_mat", {"width": 150, "depth": 100, "pitch": 0.5})
    tray = RECIPES["litter_mat"].build(p, 150)[0][1]
    heights = sorted(set(np.round(tray.ravel(), 2)))
    assert heights == [p["floor"], p["height"] - 4.0, p["height"]]


def test_recipe_card_lists_ranges():
    card = recipe_card("litter_mat")
    assert card["params"]["gap"]["range"] == [2, 15] and "짐작" in card["params"]["gap"]["what"]


def test_random_heightfields_always_closed():
    # 무작위 높이 지도(빈칸 · 여러 높이 · 대각선 맞닿음이 흔함) — 어떤 모양이든 닫혀야 한다
    rng = np.random.default_rng(1124)
    for _ in range(50):
        h = rng.choice([0.0, 0.0, 1.0, 2.0, 3.4, 5.0], size=(7, 6))
        if not (h > 0).any():
            continue
        pos, faces = heightfield_mesh(h, 0.5)
        c = check_printable(Mesh(pos, faces))
        assert c["boundary_edges"] == 0 and c["non_manifold_edges"] == 0 and c["flipped_edges"] == 0, h


class _Packs:
    def __init__(self, on):
        self.on = on

    def is_enabled(self, pack_id):
        return self.on and pack_id == "gen3d"


class _Config:
    def __init__(self, root):
        self.data_dir, self.documents_dir, self.output_dir = root / "data", root / "docs", root / "out"
        self.gen3d_bin_dir = self.gen3d_models_dir = ""


def test_tool_lists_recipes_then_makes_parts(tmp_path):
    from alture_jarvis.gen3d_tools import Gen3DTools

    tools = Gen3DTools(_Config(tmp_path), resolve=lambda raw: tmp_path / raw, packs=_Packs(True))
    listing = tools.gen_3d_part({})
    assert listing["ok"] and listing["recipes"][0]["name"] == "litter_mat"
    bad = tools.gen_3d_part({"recipe": "litter_mat", "params": {"gap": 99}})
    assert bad["ok"] is False and "out_of_range" in bad["error"] and bad["card"]["name"] == "litter_mat"
    made = tools.gen_3d_part({"recipe": "litter_mat", "params": {"width": 150, "depth": 100, "pitch": 1.0}})
    assert made["ok"] and made["tiles"]["count"] == 1
    assert all(Path(p["files"]["stl"]).is_file() for p in made["parts"])
    off = Gen3DTools(_Config(tmp_path), resolve=lambda raw: tmp_path / raw, packs=_Packs(False))
    with pytest.raises(PermissionError, match="pack_disabled"):
        off.gen_3d_part({})
