"""Known target-relative upper-lid colours and a retained baked shadow."""

import numpy as np
from alture_jarvis.gen3d.char import texfix as fx
from test_gen3d_char_texfix_w6 import face


def test_ink_without_target_support_fails_even_when_connected_to_existing_ink():
    base = face()
    f = fx.features(base)
    ref = base.copy()
    e = f["eyes"][0]
    x = e["xs"][-9]
    y = e["top"][-9] - 3
    ref[y - 3 : y + 1, x - 3 : x + 1] = [132, 93, 78]
    base[y - 3 : y + 1, x - 3 : x + 1] = [132, 93, 78]
    painted = base.copy()
    painted[y - 3 : y + 1, x - 3 : x + 1] = 30
    guide = fx.lid_reference(base, f, ref, f)
    clean = fx.dark_receipt(base, base, guide)
    bad = fx.dark_receipt(base, painted, guide)
    assert clean["area"] == 0 and clean["accepted"]
    assert bad["area"] == 16 and bad["largest"] == 16 and not bad["accepted"]
    ref[y - 3 : y + 1, x - 3 : x + 1] = 30
    assert (
        fx.dark_receipt(base, painted, fx.lid_reference(base, f, ref, f))["area"] == 0
    )


def test_no_eyeliner_is_not_invented():
    pic = face()
    pic[np.all(pic == [40, 31, 30], axis=2)] = [209, 153, 123]
    f = fx.features(pic)
    mask, out = fx.liner_proposal(pic, f, pic, f)
    assert not mask.any()
    assert np.array_equal(out, pic)


def test_curve_fills_an_interruption_in_the_baked_outline():
    ref = face()
    rf = fx.features(ref)
    eye = rf["eyes"][0]
    i = len(eye["xs"]) // 4
    x, y = eye["xs"][i], eye["top"][i]
    baked = ref.copy()
    baked[y - 6 : y + 1, x - 2 : x + 2] = 190
    f = fx.features(baked)
    mask, new = fx.liner_proposal(baked, f, ref, rf)
    assert fx.upper_gaps(baked, f)[0] > 0
    assert fx.upper_gaps(new, f)[0] == 0
    assert np.array_equal(new[f["iris"]], baked[f["iris"]])


def test_approved_ink_sets_the_center_rgb_and_measured_corner_branches():
    pic = face()
    ink = np.all(pic == [40, 31, 30], axis=2)
    pic[ink] = [82, 51, 44]
    f = fx.features(pic)
    eye = f["eyes"][0]
    profile = fx._lid_profile(pic, f, eye, True)
    assert np.allclose(
        np.rint(np.median(profile["core"], axis=0)), [82, 51, 44], atol=1
    )
    assert fx.lid_branches(pic, f, eye, 0) == []
    x, y = eye["xs"][-1], eye["top"][-1]
    # One isolated rising terminal stroke with a known direction.
    for step in range(9):
        pic[y - step // 3, x + step] = [82, 51, 44]
    branch = fx.lid_branches(pic, f, eye, 0)
    assert len(branch) == 1 and branch[0]["corner"] == "inner"
    assert -30 < branch[0]["angle"] < -6 and 7 <= branch[0]["length"] < 10


def test_half_closed_unsupported_mesh_never_receives_a_curve():
    import pytest

    pic = face()
    f = fx.features(pic)
    eye = f["eyes"][0]
    f = {**f, "eyes": [{**eye, "bottom": eye["top"] + 1}, f["eyes"][1]]}
    with pytest.raises(ValueError, match="윤곽"):
        fx.liner_proposal(pic, f, pic, fx.features(pic))


def test_one_visible_stroke_across_two_disjoint_uv_islands():
    from alture_jarvis.gen3d.glb import Mesh
    from alture_jarvis.gen3d.char.texsurface import View

    xyz = np.array(
        [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 0, 0], [1, 1, 0], [0, 1, 0]], float
    )
    uv = np.array(
        [
            [0.05, 0.45],
            [0.45, 0.45],
            [0.45, 0.05],
            [0.55, 0.95],
            [0.95, 0.55],
            [0.55, 0.55],
        ]
    )
    view = View(Mesh(xyz, np.arange(6).reshape(2, 3), uv), 32)
    atlas = np.full((128, 128, 3), 200, np.uint8)
    keep = np.zeros_like(view.valid)
    keep[15:17, 4:-4] = True
    goal = view.render(atlas)
    goal[keep] = [84, 52, 42]
    locked = np.zeros(atlas.shape[:2], bool).ravel()
    out = view.match_visible(atlas.copy(), keep, goal, locked, keep)
    assert np.max(abs(view.render(out)[keep].astype(int) - goal[keep])) <= 1
    assert np.any(atlas[:64] != out[:64]) and np.any(atlas[64:] != out[64:])


def test_oblique_filter_cannot_introduce_extreme_pigments():
    from types import SimpleNamespace
    from alture_jarvis.gen3d.char.texsurface import View

    # One contributor also belongs to an immutable black lash. The front
    # sample cannot reach the target exactly without a too-bright neighbour.
    view = SimpleNamespace(
        valid=np.array([[True]]),
        footprint=lambda shape: (
            np.array([[0, 1, 0, 1]]),
            np.array([[0.5, 0.5, 0.0, 0.0]]),
        ),
    )
    atlas = np.zeros((1, 2, 3), np.uint8)
    goal = np.array([[[91, 62, 51]]], np.uint8)
    out = View.match_visible(
        view,
        atlas.copy(),
        view.valid,
        goal,
        np.array([True, False]),
        view.valid,
        bounded=True,
    )
    assert np.array_equal(out[0, 0], atlas[0, 0])
    assert np.array_equal(out[0, 1], goal[0, 0])
