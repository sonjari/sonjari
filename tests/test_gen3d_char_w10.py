import numpy as np
from alture_jarvis.gen3d.char import facesocket as fs


def test_positive_groove_is_found_but_flat_or_occluded_is_not():
    yy, xx = np.indices((80, 96))
    line = (abs(yy - 40) <= 1) & (xx > 12) & (xx < 80)
    skin = np.ones_like(line)
    groove = -0.012 * np.exp(-(((yy - 44) / 2.8) ** 2))
    found = fs.tracks(groove, skin, line, line & False, 1)
    assert len(found) > 45 and np.median(found[:, 1] - found[:, 0]) == 4
    assert not len(fs.tracks(groove * 0, skin, line, line & False, 1))
    assert not len(fs.tracks(groove, ~skin, line, line & False, 1))


def test_curvature_uses_arc_length_and_is_tilt_invariant():
    angle = np.linspace(-0.5, 0.5, 151)[:, None]
    for tilt in (0, 0.8):
        u = 0.25 * np.sin(angle + tilt)
        v = -0.25 * np.cos(angle + tilt)
        np.testing.assert_allclose(fs.section_curvature(u, v, 1)[3:-3], 4.0, atol=0.002)


def test_liner_shift_respects_original_pixel_scale():
    trace = np.array([[20.0, 25.0, float(x), 1.0] for x in range(8, 53)])
    shift = fs.shift_field(trace, (64, 64), 50)
    assert 0 < shift[20, 30] <= 0.301


def test_socket_follows_opening_and_preserves_surroundings():
    y, x = np.indices((80, 120))
    eye = ((x - 60) / 27) ** 2 + ((y - 40) / 12) ** 2 < 1
    field = fs.socket_weight(eye)
    assert field[40, 60] > 0.98 and field[40, 5] == 0
    assert field[40, 83] < field[40, 60] and np.max(abs(np.diff(field, axis=0))) < 0.24


def test_toon_two_levels_soft_boundary_and_skin_limit():
    normals = np.array([[-1, 0, 0], [0, 0, 0], [1, 0, 0], [-1, 0, 0]], float)
    tone = fs.toon_gain(normals, np.array([1, 1, 1, 0]), light=[1, 0, 0])
    assert np.all(tone[0] < tone[1]) and np.all(tone[1] < tone[2])
    assert tone[0, 0] > tone[0, 2] and np.all(tone[3] == 1)


def test_carve_keeps_camera_rays_and_spares_remote_skin():
    from types import SimpleNamespace
    from alture_jarvis.gen3d.char import faceparts as fp

    n = 84
    y, x = np.indices((n, n))
    eye = ((x - 40) / 24) ** 2 + ((y - 39) / 14) ** 2 < 1
    line = (abs(y - 52) < 2) & (x > 23) & (x < 58)
    z = -0.015 * np.exp(-(((y - 52) / 2.4) ** 2))
    cam = fp.Camera(n)
    pixels = np.stack((x + 0.5, y + 0.5), axis=-1).reshape(-1, 2)
    p = cam.at_depth(pixels, z.ravel())
    ix = (y[:-1, :-1] * n + x[:-1, :-1]).ravel()
    faces = np.vstack(
        (
            np.stack((ix, ix + n, ix + 1), axis=1),
            np.stack((ix + n + 1, ix + 1, ix + n), axis=1),
        )
    )
    mesh = SimpleNamespace(positions=p, faces=faces)
    masks = {k: np.zeros_like(eye) for k in fp.NAMES}
    masks["left_white"] = eye
    masks["left_line"] = line
    valid = np.ones_like(eye)
    valid[-1] = False
    valid[:, -1] = False
    owner = np.clip(y * (n - 1) + x, 0, len(ix) - 1)
    surf = dict(
        height=1.0, valid=valid, connected=valid, hair=~valid, depth=z, owner=owner
    )
    np.testing.assert_array_equal(fs.geometry(mesh, cam, surf, masks, "keep", 0), p)
    moved = fs.geometry(mesh, cam, surf, masks, "keep", 0.02)
    np.testing.assert_allclose(cam.project(moved)[:, :2], pixels, atol=1.0e-8)
    assert np.max((p - moved)[:, 2]) > 0.019 and np.array_equal(moved[:n], p[:n])
    filled = fs.geometry(mesh, cam, surf, masks, "fill", 0)
    assert (filled - p)[:, 2].max() > 0.001 and np.array_equal(filled[:n], p[:n])


def test_align_moves_toward_groove_but_rejects_backface():
    from alture_jarvis.gen3d.char import faceparts as fp

    cam = fp.Camera(60)
    y, x = np.indices((61, 61))
    points = cam.at_depth(
        np.stack((x, y), axis=-1).reshape(-1, 2), np.zeros(x.size)
    ).reshape(61, 61, 3)
    normals = np.zeros_like(points)
    normals[..., 2] = 1
    valid = np.ones((60, 60), bool)
    s = dict(
        valid=valid,
        connected=valid,
        hair=~valid,
        corner_skin=np.ones_like(y, bool),
        height=1.0,
        points=points,
        normals=normals,
        groove_shift={"left_line": np.full(valid.shape, 2.0)},
    )
    cy, cx = np.array([30]), np.array([27])
    original = points[cy, cx]
    result, _ = fs.bend_plate(cam, s, "left_line", cy, cx, original, normals[cy, cx])
    assert abs(cam.project(result)[0, 1] - 33) < abs(cam.project(original)[0, 1] - 33)
    s["corner_skin"][32] = False
    result, _ = fs.bend_plate(cam, s, "left_line", cy, cx, original, normals[cy, cx])
    np.testing.assert_array_equal(result, original)


def test_toon_albedo_cannot_change_which_faces_receive_parts(tmp_path, monkeypatch):
    from PIL import Image
    from alture_jarvis.gen3d.char import faceparts as fp
    from test_gen3d_char_faceparts_w8 import images
    from test_gen3d_char_texfix_w6 import textured_plane

    a, b = images()
    Image.fromarray(a).save(tmp_path / "original.png")
    Image.fromarray(b).save(tmp_path / "bare.png")
    clean = tmp_path / "albedo.glb"
    toon = tmp_path / "toon.glb"
    textured_plane(clean, b[..., :3])
    textured_plane(toon, (b[..., :3] * 0.6).astype(np.uint8))
    expected = fp.ts.Material(clean).base
    surface = fp._surface

    def checked(material, *args, **kwargs):
        np.testing.assert_array_equal(material.base, expected)
        return surface(material, *args, **kwargs)

    monkeypatch.setattr(fp, "_surface", checked)
    files = (tmp_path / "original.png", tmp_path / "bare.png")
    results = []
    for model in (clean, toon):
        fp.build(*files, model, tmp_path, whole=True, coverage_model=clean)
        results.append(fp.read_plates(tmp_path / "faceparts.glb"))
    assert results[0].keys() == results[1].keys() and "left_iris" in results[0]
    for key in results[0]:
        np.testing.assert_array_equal(results[0][key][0], results[1][key][0])
