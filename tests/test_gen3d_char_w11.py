import cv2
import numpy as np

from alture_jarvis.gen3d.char import facestrokes as stroke


def line():
    mask = np.zeros((56, 80), np.uint8)
    cv2.line(mask, (10, 24), (68, 24), 1, 3)
    return mask.astype(bool)


def test_axis_distance_identity_and_five_pixels():
    mask = line()
    assert stroke.metrics(mask, mask)["axis_px"] == 0
    assert abs(stroke.metrics(mask, np.roll(mask, 5, axis=0))["axis_px"] - 5) < 0.1


def test_fork_keeps_three_visible_tips():
    mask = np.zeros((61, 61), np.uint8)
    for point in [(6, 48), (53, 48), (31, 6)]:
        cv2.line(mask, (31, 30), point, 1, 3)
    paths = stroke.paths(mask.astype(bool))
    tips = np.array([p[i] for p in paths for i in (0, -1)])
    for end in [(6, 48), (53, 48), (31, 6)]:
        assert np.linalg.norm(tips - end, axis=1).min() < 4


def test_corner_survives_coarse_spline():
    a = np.column_stack((np.arange(20), np.zeros(20)))
    b = np.column_stack((np.full(19, 19), np.arange(1, 20)))
    data = np.vstack((a, b))
    curve, _, controls = stroke.spline(data, np.ones(len(data)), "few")
    assert controls < len(data) / 2
    assert np.linalg.norm(curve - [19, 0], axis=1).min() < 0.1


def test_single_ink_aa_and_width():
    mask = line()
    rgb = np.full((*mask.shape, 3), 180, np.uint8)
    rgb[mask] = [65, 38, 27]
    rgb[22, 20:60] = [124, 90, 60]
    a, rows = stroke.redraw(rgb, mask, np.ones_like(mask), "many", 1)
    b, _ = stroke.redraw(rgb, mask, np.ones_like(mask), "many", 0.85)
    assert rows and rows[0]["edge_before"] > rows[0]["edge_after"]
    assert 0 < b[..., 3].sum() < a[..., 3].sum()
    assert ((a[..., 3] > 0) & (a[..., 3] < 255)).any()
    assert np.array_equal(a, stroke.redraw(rgb, mask, np.ones_like(mask), "many", 1)[0])


def test_fringe_blocks_every_alpha_sample():
    mask = line()
    allowed = np.ones_like(mask)
    allowed[:, 35:44] = False
    tex, _ = stroke.redraw(
        np.zeros((*mask.shape, 3), np.uint8), mask, allowed, "few", 1
    )
    assert tex[:, :35, 3].any() and tex[:, 44:, 3].any()
    assert not tex[:, 35:44, 3].any()


def test_pupil_touch_is_not_a_lash():
    rgb = np.full((61, 90, 3), [200, 150, 120], np.uint8)
    rgb[22:28, 7:82] = [65, 47, 40]
    rgb[28:40, 39:46] = [32, 54, 35]
    slot = np.zeros(rgb.shape[:2], bool)
    slot[20:30, 7:82] = True
    slot[28:40, 39:46] = True
    ink = stroke.lid_support(rgb, slot)
    assert ink[24, 41] and not ink[34, 41]


def test_dark_lid_continues_but_pale_gap_is_preserved():
    rgb = np.full((42, 100, 3), [210, 160, 130], np.uint8)
    rgb[17:24, 5:95] = [65, 47, 40]
    rgb[17:24, 40:43] = [27, 33, 47]
    rgb[17:24, 56:58] = [210, 160, 130]
    slot = np.zeros(rgb.shape[:2], bool)
    slot[16:25, 5:95] = True
    ink = stroke.lid_support(rgb, slot)
    assert ink[20, 41] and not ink[20, 57]


def test_brow_recovers_visible_pigment_and_stops_at_hair():
    rgb = np.full((40, 90, 3), [198, 150, 116], np.uint8)
    rgb[17:21, 15:75] = [126, 113, 111]
    seed = np.zeros(rgb.shape[:2], bool)
    seed[17:21, 29:66] = True
    visible = np.ones_like(seed)
    visible[:, 22:25] = False
    out = stroke.brow_support(rgb, seed, visible)
    assert out[18, 26] and out[18, 69] and not out[18, 18]


def test_carrier_clears_fold_without_changing_camera_position():
    from alture_jarvis.gen3d.char.faceparts import Camera

    cam = Camera(12)
    keep = np.zeros((12, 12), bool)
    keep[5:7, 5:7] = True
    depth = np.full_like(keep, 0.12, dtype=float)
    depth[6, 5] = 0.125
    points = np.zeros((13, 13, 3))
    points[..., 2] = 0.119
    xyz, tri, uv = stroke.projected_plate(
        cam, dict(points=points, depth=depth, height=0.8), keep
    )
    assert np.allclose(cam.project(xyz)[:, :2], uv * cam.size)
    assert xyz[tri[2], 2].min() > 0.125


def test_second_observed_brow_across_fringe_survives_separately():
    rgb = np.full((40, 100, 3), [198, 150, 116], np.uint8)
    mask = np.zeros(rgb.shape[:2], bool)
    mask[17:21, 12:51] = True
    mask[17:21, 61:83] = True
    rgb[mask] = [126, 113, 111]
    visible = np.ones_like(mask)
    visible[:, 51:61] = False
    out = stroke.brow_support(rgb, mask, visible)
    assert out[18, 72] and out[18, 34] and not out[:, 51:61].any()
