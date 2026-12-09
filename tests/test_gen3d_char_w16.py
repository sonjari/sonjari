from types import SimpleNamespace

import numpy as np
from alture_jarvis.gen3d.char import faceaudit


def test_angle_grid_covers_back_diagonals_and_all_face_elevations():
    full, close = faceaudit.angles()
    assert len(full) == 60 and len(close) == 39
    assert len(set(full)) == len(full)
    assert all((yaw, pitch) in full for yaw in (45, 135, 225, 315) for pitch in (0, 25))
    assert all(
        (yaw, pitch) in close for yaw in range(-90, 91, 15) for pitch in (-25, 0, 25)
    )


def test_colour_candidates_exclude_true_hair_reference_gray_and_white():
    tissue = np.full((30, 50, 3), [205, 150, 130], np.uint8)
    image = tissue.copy()
    image[9:14, 7:13] = [137, 132, 130]
    image[9:14, 17:23] = [137, 132, 130]
    image[9:14, 27:33] = [137, 132, 130]
    image[9:14, 37:43] = [137, 132, 130]
    hair = np.zeros(tissue.shape[:2], bool)
    hair[9:14, 17:23] = True
    white = np.zeros_like(hair)
    white[9:14, 27:33] = True
    original = tissue.copy()
    original[9:14, 37:43] = image[9:14, 37:43]
    out = faceaudit.colour_candidates(
        image, tissue, original, np.ones_like(hair), hair, white
    )
    assert out.sum() == 30
    assert out[11, 9] and not out[11, [19, 29, 39]].any()


def test_depth_relief_requires_verified_skin_and_keeps_a_clearance_floor():
    xyz = np.array(
        [[0.2, 0.1, 0.034], [0.3, 0.2, 0.011], [0.1, 0.1, 0.043], [0.3, 0.3, 0.045]]
    )
    adjusted = faceaudit.relieve_depth(
        xyz,
        np.array([0.010, 0.010, np.nan, 0.010]),
        np.array([True, True, True, False]),
        0.002,
        0.004,
    )
    assert np.array_equal(adjusted[:, :2], xyz[:, :2])
    assert adjusted[0, 2] == 0.012
    assert np.array_equal(adjusted[1:], xyz[1:])


def test_artifact_counters_do_not_count_a_line_hidden_by_the_head():
    line = np.zeros((24, 32), bool)
    line[6, 4:16] = True
    line[6, 18:25] = True
    iris = np.zeros_like(line)
    iris[3:13, 6:20] = True
    visible = np.ones_like(line)
    visible[:, 17:] = False
    assert faceaudit.components(line) == 2
    assert faceaudit.components(line & visible) == 1
    assert faceaudit.above_line(iris & visible, line & visible) == 30
    assert faceaudit.above_line(iris & visible, np.zeros_like(line)) == 0


def test_relieved_stroke_keeps_registered_image_position(monkeypatch):
    cam = faceaudit.fp.Camera(500)
    pos = np.array([[0.11, 0.065, 0.193], [0.125, 0.072, 0.181]])
    line = SimpleNamespace(xyz=pos.copy())

    def save(layer, revised):
        layer.xyz = revised

    ref = SimpleNamespace(cam=cam)
    model = SimpleNamespace(height=0.5, parts={"left_line": line}, update_position=save)
    monkeypatch.setattr(
        faceaudit,
        "_eligible_contacts",
        lambda *_, **kw: {
            "left_line": (np.array([0.180, 0.180]), np.array([True, True]))
        },
    )
    triangle = np.array([[[-0.3, -0.3, 0.18], [0.6, -0.3, 0.18], [0.1, 0.7, 0.18]]])
    monkeypatch.setattr(faceaudit, "_receiving_triangles", lambda *_: triangle, raising=False)
    counts = faceaudit.repair_plates(model, ref)
    assert counts == {"left_line": 1}
    assert line.xyz[0, 2] < pos[0, 2]
    assert np.array_equal(line.xyz[1], pos[1])
    assert np.allclose(
        cam.project(pos)[:, :2], cam.project(line.xyz)[:, :2], rtol=0, atol=1e-6
    )


def test_replaced_skin_atlas_preserves_the_imported_image_prefix():
    prim = {"material": 0}
    doc = {
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "textures": [{"source": 0}],
        "images": [{"name": "Skin_eye_colour"}],
    }
    model = SimpleNamespace(
        writer=SimpleNamespace(doc=doc, sampler=0, view=lambda data: 1)
    )
    layer = SimpleNamespace(
        name="Skin_eye_uv", prim=prim, texture=np.zeros((2, 2, 4), np.uint8)
    )
    faceaudit.Model.update_texture(model, layer)
    assert doc["images"][-1]["name"].startswith("Skin_eye_colour")


def test_texture_guard_restores_gray_bridge_if_removal_creates_new_islands(monkeypatch):
    height, width = 10, 14
    rgba = np.full((height, width, 4), [205, 150, 130, 255], np.uint8)
    rgba[3:7, 2:12, :3] = [137, 132, 130]
    edited = rgba.copy()
    edited[3:7, 6:8, :3] = [205, 150, 130]
    y, x = np.indices((height, width))
    uv = (np.column_stack((x.ravel(), y.ravel())) + 0.5) / [width, height]
    addresses = np.arange(height * width)
    old = rgba[..., :3].reshape(-1, 3)
    bare = np.tile([205, 150, 130], (len(addresses), 1))
    eligible = np.ones(len(addresses), bool)
    omitted = ~eligible
    base = faceaudit.colour_candidates(old, bare, bare, eligible, omitted, omitted)
    maps = [(0, eligible, uv, faceaudit._uv_footprint(rgba, uv))]
    guard = (
        (height, width),
        addresses,
        old,
        maps,
        bare,
        bare,
        eligible,
        omitted,
        base,
        lambda _: omitted,
    )
    monkeypatch.setattr(faceaudit, "_colour_guards", lambda *_: iter([guard]))
    model = SimpleNamespace(head=[SimpleNamespace(texture=edited)])
    faceaudit._guard_texture(model, None, {0: rgba})
    assert np.array_equal(edited, rgba)


def test_side_regression_rejects_new_overlap_and_pupil_exposure():
    eyes = {
        side: {"iris_above": 0, "excess_fragments": 0} for side in ("left", "right")
    }
    first = {
        "eyes": eyes,
        "part_outside": {"left_line": 0, "right_brow": 0},
        "depth_tie_pixels": {"left_line": 0, "right_brow": 0},
        "red_parts_unexplained": 0,
    }
    second = {
        **first,
        "depth_tie_pixels": {"left_line": 0, "right_brow": 2},
        "eyes": {**eyes, "left": {**eyes["left"], "iris_above": 3}},
    }
    assert not faceaudit._part_regressions(first, first)
    assert faceaudit._part_regressions(first, second) == {
        "right_brow",
        "left_line",
        "left_brow",
    }


def test_sloping_triangle_distance_is_not_frontal_depth_difference():
    corners = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 1.0]])
    tri = np.array([[0, 1, 2]])
    face = np.zeros((10, 10), np.int32)
    points = np.array([[0.18, 0.21, 0.211], [0.18, 0.21, 0.31]])
    near = faceaudit._near_triangles(
        points, corners, tri, face, np.array([4, 4]), np.array([4, 4])
    )
    assert np.allclose(near, np.array([0.001, 0.1]) / np.sqrt(2), atol=1.0e-7)


def test_plate_relief_rejects_a_larger_exact_gap_even_when_the_ray_gap_shrinks(monkeypatch):
    old = np.array([[0.11, 0.065, 0.193], [0.27, 0.065, 0.193]])
    cam = faceaudit.fp.Camera(500)
    line = SimpleNamespace(xyz=old.copy())
    model = SimpleNamespace(
        height=0.5,
        parts={"left_line": line},
        update_position=lambda layer, revised: setattr(layer, "xyz", revised),
    )
    ref = SimpleNamespace(cam=cam)
    monkeypatch.setattr(
        faceaudit,
        "_eligible_contacts",
        lambda *_, **kw: {"left_line": (np.full(2, 0.180), np.ones(2, bool))},
    )
    triangles = np.array([
        [[0.06, 0.02, 0.195], [0.17, 0.02, 0.195], [0.11, 0.12, 0.195]],
        [[0.21, 0.02, 0.180], [0.34, 0.02, 0.180], [0.27, 0.12, 0.180]],
    ])
    monkeypatch.setattr(faceaudit, "_receiving_triangles", lambda *_: triangles, raising=False)
    assert faceaudit.repair_plates(model, ref) == {"left_line": 1}
    assert np.array_equal(line.xyz[0], old[0])
    assert line.xyz[1, 2] < old[1, 2]


def test_exact_skin_distance_checks_a_second_triangle_inside_the_first_bound():
    triangles = np.array([
        [[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [1.0, 1.0, 0.0]],
        [[-1.0, -1.0, 0.1], [1.0, 1.0, 0.1], [-1.0, 1.0, 0.1]],
    ])
    xyz = np.array([[-0.5, 0.5, 0.01], [0.5, -0.5, 0.02]])
    assert np.allclose(faceaudit._surface_distance(xyz, triangles), [0.09, 0.02])


def test_part_guard_revisits_earlier_views_after_one_layer_is_restored(monkeypatch):
    names = ("left_line", "right_line")
    original = {name: (np.zeros((1, 3)), 0) for name in names}
    model = SimpleNamespace(parts={
        name: SimpleNamespace(xyz=np.ones((1, 3)), prim={"attributes": {"POSITION": 1}})
        for name in names
    })
    ref = SimpleNamespace(frame=lambda _: (None, 1, (8, 8)))
    monkeypatch.setattr(faceaudit, "_all_views", lambda: [("face", 30, -25), ("face", 60, -25)])
    monkeypatch.setattr(faceaudit, "head_view", lambda *_: None)

    def audit(current, _, __, yaw, pitch, **kw):
        left, right = (current.parts[name].xyz.any() for name in names)
        if yaw == 30 and left and not right:
            return {"left_line"}
        if yaw == 60 and right:
            return {"right_line"}
        return set()

    monkeypatch.setattr(faceaudit, "audit_view", audit)
    monkeypatch.setattr(faceaudit, "_part_regressions", lambda a, b: b - a)
    changes = {name: 1 for name in names}
    rejected = faceaudit._guard_parts(model, ref, original, changes)
    assert set(rejected) == set(names)
    assert changes == {}
