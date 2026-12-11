"""Deterministic surface fixtures with a known reference and matching UVs."""

import numpy as np
from alture_jarvis.gen3d.char import carve


def patch():
    xy = np.linspace(-0.12, 0.12, 19)
    x, y = np.meshgrid(xy, xy)
    p = np.column_stack(
        (x.ravel(), y.ravel(), (0.045 - 1.1 * x * x - 0.55 * y * y).ravel())
    )
    a = np.arange(len(p)).reshape(x.shape)[:-1, :-1].ravel()
    tri = np.vstack(
        (np.column_stack((a, a + 1, a + 20)), np.column_stack((a, a + 20, a + 19)))
    )
    return p, tri


def test_smooth_patch_is_an_exact_noop():
    p, tri = patch()
    result = carve.FormPatch(p, tri, 1.0, False).targets()
    assert np.array_equal(result["target"], p)


def test_wing_is_identified_and_reduced_with_anchored_boundary():
    p, tri = patch()
    mid = len(p) // 2
    p[mid, 2] += 0.025
    surf = carve.FormPatch(p, tri, 1.0, False)
    field = surf.targets()
    assert field["wing"][mid] and field["target"][mid, 2] < p[mid, 2] - 0.012
    new, log = surf.advance(field, lambda q: 0.0)
    assert log and 0 < p[mid, 2] - new[mid, 2] < 0.0251
    assert np.array_equal(new[surf.boundary], p[surf.boundary])


def test_oval_eye_keeps_its_low_order_shape_and_uv_projection():
    p, tri = patch()
    mid = len(p) // 2
    p[mid, 2] += 0.002
    field = carve.FormPatch(p, tri, 1.0, True).targets()
    assert field["target"][mid, 2] < p[mid, 2] - 0.001
    assert np.array_equal(field["target"][:, :2], p[:, :2])


def test_stretch_checks_shear_and_compression():
    p = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]])
    tri = np.array([[0, 1, 2]])
    assert np.allclose(carve.form_stretch(p, p, tri), 1)
    q = p.copy()
    q[2] *= 0.5
    assert np.allclose(carve.form_stretch(p, q, tri), 2)


def test_deliberately_asymmetric_source_refuses_reflection():
    x = np.arange(41)

    def lid(xs, top):
        return dict(xs=xs, top=top, bottom=top + 8, span=len(xs), height=8)

    a = lid(x, 0.013 * (x - 20) ** 2)
    b = lid(70 + x, a["top"][::-1])
    assert carve.form_drawing([a, b])["mirror"]
    b = lid(70 + x, a["top"][::-1] + 6 * np.sin(np.pi * x / 40))
    assert not carve.form_drawing([a, b])["mirror"]


def test_long_clean_crease_is_not_a_wing():
    p, t = patch()
    p[:, 2] = abs(p[:, 0]) * 0.65
    surf = carve.FormPatch(p, t, 1.0, False)
    field = surf.targets()
    mid = len(p) // 2
    assert field["peak"][mid] > 45 and field["chain"][mid]
    assert not field["wing"][mid] and np.array_equal(field["target"][mid], p[mid])


def test_skin_flood_cannot_cross_unrelated_or_hair_faces():
    from alture_jarvis.gen3d.char.carve_stage import _face_grow

    c = np.array([[0.0, 0, 0], [1, 0, 0], [1.0, 0, 0.001], [2.0, 0, 0], [3.0, 0, 0]])
    seeds = np.array([1, 0, 0, 3, 0], np.uint8)
    pairs = np.array([[0, 1], [1, 3], [3, 4]])
    out = _face_grow(seeds, c, pairs, 9, seeds == 3)
    assert out.tolist() == [1, 1, 0, 3, 0]


def test_reflected_rim_moves_only_the_receiver_connected_sheet():
    from alture_jarvis.gen3d.char.carve_stage import _rim_transfer, _reflection

    rim = np.array([[0.12, -0.02, 0.2], [0.13, -0.02, 0.2], [0.14, -0.02, 0.2]])
    donor = rim.copy()
    donor[:, 0] *= -1
    donor[:, 1] += 0.008
    plane = (np.array([1.0, 0, 0]), np.zeros(3))
    goal = _reflection(donor, *plane)
    p = np.vstack((rim, rim[1] + [0, 0, 0.0001], rim[1] + [0, 0.01, 0]))
    nb = [{1}, {0, 2, 4}, {1}, set(), {1}]
    move, _ = _rim_transfer(p, dict(rim=rim, goal=goal), 1.0, nb)
    assert np.allclose((p + move)[:3], goal)
    assert np.array_equal(move[3], [0, 0, 0]) and 0 < move[4, 1] < 0.008


def test_symmetry_plane_recovers_a_tilted_mirrored_mesh():
    from alture_jarvis.gen3d.char.carve_stage import _form_plane

    p, t = patch()
    theta = 0.11
    rot = np.array(
        [
            [np.cos(theta), -np.sin(theta), 0],
            [np.sin(theta), np.cos(theta), 0],
            [0, 0, 1.0],
        ]
    )
    offset = np.array([0.04, 0.07, 0.12])
    corners = (
        np.array([[-0.1, 0, 0], [-0.05, 0, 0], [0.05, 0, 0], [0.1, 0, 0]]) @ rot.T
        + offset
    )
    normal, center, receipt = _form_plane(p @ rot.T + offset, corners, 0.3)
    assert abs(normal @ rot[:, 0]) > 0.999999 and abs((center - offset) @ normal) < 1e-8
    assert receipt["rms"] < 1e-7


def test_cnc_rejects_symmetry_regression_and_caps_strain():
    p, t = patch()
    mid = len(p) // 2
    p[mid, 2] += 0.025
    surf = carve.FormPatch(p, t, 1, False)
    field = surf.targets()
    q, steps = surf.advance(field, lambda q: np.linalg.norm(q - p))
    assert steps and not steps[-1]["accepted"] and np.array_equal(q, p)
    q, steps = surf.advance(field, lambda _: 0.0)
    assert max(s["move"] for s in steps) < 0.000751
    assert carve.form_stretch(p, q, t).max() <= 1.350001


def test_lower_lid_cleans_only_dark_skin_and_keeps_the_opening():
    from types import SimpleNamespace
    from test_gen3d_char_texfix_w6 import face
    from alture_jarvis.gen3d.char import texfix as fx, texsurface, carve_stage

    ref = face()
    approved = fx.features(ref)
    e = approved["eyes"][0]
    x = int(np.median(e["xs"]))
    y = int(np.interp(x, e["xs"], e["bottom"])) + 3
    for dirty in (False, True):
        pic = ref.copy()
        if dirty:
            pic[y : y + 2, x - 2 : x + 3] = [37, 27, 20]
        h, w = pic.shape[:2]
        view = texsurface.View.__new__(texsurface.View)
        view.valid = np.ones((h, w), bool)
        yy, xx = np.indices((h, w))
        view.uv = np.column_stack(((xx.ravel() + 0.5) / w, (yy.ravel() + 0.5) / h))
        view._footprints = {}
        f = fx.features(pic)
        d = dict(
            features=f,
            view=view,
            pic=pic,
            owner=np.zeros((h, w), int),
            labels=np.array([1]),
            hair=np.zeros((h, w), bool),
        )
        out, log = carve_stage._lid_finish(
            SimpleNamespace(base=pic), d, ref, approved, {"enabled": False}, None
        )
        assert np.array_equal(out[f["opening"]], pic[f["opening"]])
        assert log["protected_pixels_changed"] == 0
        if dirty:
            assert log["applied"] and log["after"] < log["before"]
            assert np.mean(out[y : y + 2, x - 2 : x + 3]) > np.mean(
                pic[y : y + 2, x - 2 : x + 3]
            )
        else:
            assert np.array_equal(out, pic)


def test_folded_strip_opens_without_a_new_sixty_degree_ridge():
    p, tri = patch()
    mid = len(p) // 2
    p[[mid, mid + 19]] += [0.016, 0, 0.010]
    skin = carve.FormPatch(p, tri, 1, False)
    field = skin.targets()
    assert field["folded"].sum() == 4
    q, _ = skin.advance(field, lambda _: 0.0)
    ang, flipped, _, _ = skin.measure(q, field)
    assert not flipped.any()
    assert ang.max() < 60
    assert np.array_equal(q[skin.lock], p[skin.lock])


def test_upper_stroke_reflects_past_short_tip_without_moving_the_glint():
    from types import SimpleNamespace
    from test_gen3d_char_texfix_w6 import face
    from alture_jarvis.gen3d.char import texfix as fx, texsurface, carve_stage

    ref = face()
    pic = ref.copy()
    f = fx.features(pic)
    h, w = pic.shape[:2]
    half = (h - 1) / 2
    yy, xx = np.indices((h, w))
    view = texsurface.View.__new__(texsurface.View)
    view.valid = np.ones((h, w), bool)
    view.depth = np.zeros((h, w))
    view.uv = np.column_stack(((xx.ravel() + 0.5) / w, (yy.ravel() + 0.5) / h))
    view._footprints = {}
    donor, receiver = f["eyes"]
    center = (donor["xs"].mean() + receiver["xs"].mean()) / 2
    x = int(donor["xs"][0]) - 2
    y = int(donor["top"][0]) - 2
    rx = int(round(2 * center - x))
    pic[y, x] = [80, 44, 35]
    path = np.array([[rx + i - half, half - y, 0.0] for i in range(-3, 4)])
    data = dict(
        features=f,
        view=view,
        pic=pic,
        owner=np.zeros((h, w), int),
        labels=np.array([1]),
        hair=np.zeros((h, w), bool),
        scale=1.0,
        size=float(h),
        p=np.array([[-1, -1, -1], [1, 1, 1]]),
    )
    plan = dict(enabled=True, recipient=1, donor=0, goal=path, rim=path + [-2, 0, 0])
    plane = (np.array([1, 0, 0.0]), np.array([center - half, 0, 0]))
    out, log = carve_stage._lid_finish(
        SimpleNamespace(base=pic), data, ref, f, plan, plane
    )
    assert log["applied"] and np.array_equal(out[y, rx], pic[y, x])
    assert np.array_equal(out[f["opening"]], pic[f["opening"]])


def test_canthus_fit_unfolds_the_strip_without_collapsing_its_uv():
    p, tri = patch()
    mid = len(p) // 2
    p[[mid, mid + 19]] += [0.016, 0, 0.010]
    surface = carve.FormPatch(p, tri, 1.0, False)
    field = surface.targets()
    band = np.linalg.norm(p[:, :2], axis=1) < 0.07
    target = surface.unfold_patch(field, band)
    assert np.array_equal(p[~band], target[~band])
    assert not surface.measure(target, field)[1].any()
    assert carve.form_stretch(p, target, tri).max() < 1.35
    field["target"] = target
    new, _ = surface.advance(field, lambda q: 0.0)
    assert not surface.measure(new, field)[1].any()


def test_source_with_equal_openings_and_one_long_tip_keeps_its_asymmetry():
    from alture_jarvis.gen3d.char.carve_stage import _stroke_ends

    xs = np.arange(20, 61)
    eyes = [
        dict(
            xs=xs + shift,
            top=np.full(41, 24),
            bottom=np.full(41, 34),
            span=41,
            height=10,
        )
        for shift in (0, 65)
    ]
    ink = np.zeros((60, 150), bool)
    ink[24, 14:20] = True
    ends = []
    for side, e in enumerate(eyes):
        path = _stroke_ends(e, e["top"], ink)
        ends.append([len(t) for t in (path if side == 0 else path[::-1])])
    assert ends == [[6, 0], [0, 0]]
    assert not carve.form_drawing(eyes, ends)["mirror"]


def test_smooth_closed_head_stays_fixed_after_first_hit_skin_and_eye_selection():
    from types import SimpleNamespace
    from test_gen3d_char_texfix_w6 import face
    from alture_jarvis.gen3d.glb import Mesh
    from alture_jarvis.gen3d.char import carve_stage

    atlas = face()
    atlas[:65] = [90, 88, 90]
    count = 96
    angles = np.arange(count) * 2 * np.pi / count
    shell = [(0.0, 0.0, 0.42)]
    triangles = []
    for ring, phi in enumerate(np.linspace(0, np.pi, 73)[1:-1]):
        offset = 1 + ring * count
        for j, theta in enumerate(angles):
            shell.append(
                (
                    0.76 * np.sin(phi) * np.cos(theta),
                    np.sin(phi) * np.sin(theta),
                    0.42 * np.cos(phi),
                )
            )
            a = offset + j
            b = offset + (j + 1) % count
            if ring:
                triangles.extend(((a - count, a, b), (a - count, b, b - count)))
            else:
                triangles.append((0, a, b))
    back = len(shell)
    shell.append((0.0, 0.0, -0.42))
    for j in range(count):
        triangles.append((back, back - count + (j + 1) % count, back - count + j))
    vertices = np.array(shell)
    uv = np.column_stack(((vertices[:, 0] / 0.76 + 1) / 2, (1 - vertices[:, 1]) / 2))
    mesh = Mesh(vertices, np.array(triangles), uv)
    data = carve_stage._surface_input(SimpleNamespace(mesh=mesh, base=atlas), atlas)
    for label in (1, 2):
        faces = data["tri"][data["labels"] == label]
        ids, local = np.unique(faces, return_inverse=True)
        assert len(ids) > 100
        surface = carve.FormPatch(data["p"][ids], local.reshape(-1, 3), 2.0, label == 2)
        after, _ = surface.advance(surface.targets(), lambda _: 0.0)
        assert np.array_equal(after, surface.p)
