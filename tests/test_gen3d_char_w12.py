import numpy as np
from alture_jarvis.gen3d.char import faceskin as skin


def fixture():
    y, x = np.mgrid[:64, :96]
    inside = ((x - 48) / 24) ** 2 + ((y - 40) / 9) ** 2 < 1
    disk = inside & ((x - 48) ** 2 + (y - 40) ** 2 < 49)
    rgb = np.zeros((64, 96, 3), np.uint8) + [0, 0, 0]
    rgb[:] = [150, 105, 84]
    rgb[inside] = [214, 209, 203]
    rgb[disk] = [42, 58, 68]
    bare = rgb.copy()
    bare[inside] = [150, 105, 84]
    return rgb.astype("uint8"), bare.astype("uint8"), inside, disk


def test_aperture_preserves_swept_iris_but_not_the_oversized_white():
    rgb, _bare, inside, disk = fixture()
    oc = np.zeros_like(inside)
    white = inside & ~disk
    opening = skin.aperture(white, disk, oc)
    assert opening[disk].all()
    assert (opening & inside).sum() > 0.97 * inside.sum()
    assert (opening & ~inside).sum() < 10
    filled = skin.eye_colour(rgb, white, opening)
    assert np.max(abs(filled[disk].astype(int) - 214)[:, 0]) <= 1


def test_white_metric_clean_and_enlarged():
    rgb, bare, inside, _disk = fixture()
    ring = skin.expand(inside, 4) & ~inside
    bad = bare.copy()
    bad[ring] = [210, 208, 205]
    white = np.zeros_like(rgb) + [214, 209, 203]
    assert not skin.contamination(bare, bare, white, ring).any()
    assert skin.contamination(bad, bare, white, ring).sum() == ring.sum()


def test_forehead_band_follows_mismatch_and_preserves_hair():
    yy, _xx = np.mgrid[:50, :80]
    source = 20 + np.zeros(80, int)
    mesh = source - 3
    band = skin.fringe_band(source, mesh, np.ones(80, bool), yy.shape)
    assert band[18, 40] and not band[15, 40] and not band[31, 40]
    hair = yy < mesh
    assert not band[hair].any()
    rgb = np.zeros((50, 80, 3), np.uint8)
    rgb[:] = [161, 115, 90]
    rgb[yy < source] = [210, 211, 212]
    fixed = skin.fringe_colour(rgb, band, source, mesh)
    assert np.array_equal(fixed[hair], rgb[hair])
    assert tuple(fixed[18, 40]) == (161, 115, 90)
    ref = np.broadcast_to([161, 115, 90], rgb.shape)
    pigment = np.broadcast_to([210, 211, 212], rgb.shape)
    assert skin.contamination(rgb, ref, pigment, band).sum() > 0
    assert skin.contamination(fixed, ref, pigment, band).sum() == 0


def test_flat_forehead_has_no_supported_mesh_boundary():
    y, _x = np.mgrid[:80, :100]
    depth = 0.1 + y * 0.0001
    bare = np.zeros((80, 100, 3), np.uint8) + 160
    _, _, trusted = skin.boundaries(
        bare, depth, np.ones_like(y, bool), [(22, 54, 43, 63), (56, 54, 77, 63)], 1
    )
    assert not trusted.any()


def test_eye_island_increases_local_sampling():
    scale = skin.island_scale(0.8)
    assert scale >= 2 and scale * 0.8 > 1


def test_traced_lids_clip_the_white_backing():
    _rgb, _bare, inside, disk = fixture()
    rows, cols = np.where(inside)
    line = np.zeros_like(inside)
    wide = np.zeros_like(inside)
    for x in np.unique(cols):
        y = rows[cols == x]
        line[y.min() - 1, x] = line[y.max() + 1, x] = True
        wide[y.min() - 3 : y.max() + 4, x] = True
    assert np.array_equal(skin.aperture(wide & ~disk, disk, line), inside)


def test_mislabeled_iris_row_does_not_tint_the_sclera():
    rgb, _, inside, disk = fixture()
    white = inside & ~disk
    rgb[white & (np.indices(white.shape)[0] == 39)] = [88, 138, 95]
    repaired = skin.eye_colour(rgb, white, inside)
    assert np.max(abs(repaired[inside].astype(int) - [214, 209, 203])) <= 1


def test_edges_not_hair_luminance_define_the_boundary():
    y, _x = np.mgrid[:90, :110]
    ceiling = np.full(110, 22)
    depth = np.where(y < ceiling, 0.19, 0.12)
    # Bright hair on light skin and dark hair on darker skin have the same boundary.
    for hair, skin_colour in (
        ([205, 205, 210], [218, 194, 180]),
        ([42, 40, 45], [73, 59, 52]),
    ):
        rgb = np.where((y < 25)[..., None], hair, skin_colour).astype(np.uint8)
        src, mesh, ok = skin.boundaries(
            rgb, depth, np.ones_like(y, bool), [(18, 51, 44, 63), (61, 51, 87, 63)], 1
        )
        assert ok[50] and abs(mesh[50] - 22) <= 2 and abs(src[50] - 25) <= 2


def test_skin_fold_is_rejected_by_drawing_hair_mask():
    y, _x = np.mgrid[:90, :110]
    depth = np.where(y < 30, 0.22, 0.12)
    rgb = np.where((y < 30)[..., None], [90, 70, 65], [165, 130, 112]).astype(np.uint8)
    hair = y < 11
    _src, _mesh, ok = skin.boundaries(
        rgb, depth, np.ones_like(hair), [(18, 51, 44, 63), (61, 51, 87, 63)], 1, hair
    )
    assert not ok.any()


def test_contour_suppresses_short_steps_preserving_disk_and_antialias():
    _, _, inner, disk = fixture()
    noisy = inner.copy()
    noisy[30:36, 36:39] = True
    curve = skin.lid_contour(noisy, disk)
    coverage = skin.coverage([curve], (0, 0, 96, 64), 2)
    assert coverage.shape == (128, 192)
    assert ((coverage > 0) & (coverage < 1)).any()
    mask = skin.coverage([curve], (0, 0, 96, 64), 1) >= 0.5
    assert mask[disk].all()
    assert abs(np.where(mask[:, 36])[0][0] - np.where(mask[:, 35])[0][0]) <= 1


def test_wrong_pair_outside_the_changed_eyes_is_recovered():
    from alture_jarvis.gen3d.char import faceparts as fp

    y, x = np.mgrid[:130, :180]
    bare = np.zeros((130, 180, 4), np.uint8) + 255
    bare[..., :3] = [189, 142, 118]
    art = bare.copy()
    for cx in (53, 127):
        eye = ((x - cx) / 23) ** 2 + ((y - 55) / 12) ** 2 <= 1
        art[eye, :3] = [220, 218, 223]
        iris = eye & ((x - cx) ** 2 + (y - 55) ** 2 < 75)
        art[iris, :3] = [120, 65, 159]
    wrong = {k: np.zeros(y.shape, bool) for k in fp.NAMES}
    wrong["left_white"][65, 2] = True
    assert skin.validate_eyes(wrong, art, bare)
    assert wrong["left_iris"][55, 53] and wrong["right_iris"][55, 127]
    assert not wrong["left_white"][65, 2]


def test_oblique_views_protect_hair_faces_without_claiming_skin(monkeypatch):
    from types import SimpleNamespace

    # The forward strand and rear skin use different texels. Its owner indices
    # must remain separate after the two oblique first-hit projections.
    quad = np.array([[-0.4, -0.4, 0], [0.4, -0.4, 0], [0.4, 0.4, 0], [-0.4, 0.4, 0]])
    p = np.vstack([quad, quad * 0.5 + [0, 0.12, 0.25]])
    tri = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]])
    uv = np.repeat([[0.25, 0.5], [0.75, 0.5]], 4, axis=0)
    mesh = SimpleNamespace(positions=p, faces=tri, uv=uv, bbox=(p.min(0), p.max(0)))
    base = np.array([[[160, 110, 90], [220, 220, 220]]], np.uint8)
    monkeypatch.setattr(
        skin.fp, "_connected_hair", lambda rgb, fg: (fg & (rgb[..., 2] > 180), fg)
    )
    found = skin.oblique_hair(SimpleNamespace(mesh=mesh, base=base), 96)
    assert found.tolist() == [False, False, True, True]


def test_camera_render_of_contaminated_atlas_and_clean_control(tmp_path):
    from pathlib import Path

    import pytest
    from alture_jarvis.gen3d.char import faceparts as fp
    from alture_jarvis.gen3d.char import ledger, pipeline
    from PIL import Image
    from test_gen3d_char_texfix_w6 import textured_plane

    exe = Path("D:/tools/blender-5.2.3-windows-x64/blender.exe")
    if not exe.is_file():
        pytest.skip("CPU Blender fixture is unavailable")
    ledger.from_folder(tmp_path, {})
    y, x = np.mgrid[:96, :96]
    inner = ((x - 48) / 21) ** 2 + ((y - 64) / 9) ** 2 < 1
    ring = skin.expand(inner, 4) & ~inner
    strip = (y >= 26) & (y < 30) & (x >= 15) & (x < 80)
    base = np.zeros((96, 96, 3), np.uint8)
    base[:] = [150, 105, 84]
    white = np.broadcast_to([214, 209, 203], base.shape)
    hair = np.broadcast_to([81, 68, 61], base.shape)
    for dirty in (False, True):
        slot = tmp_path / str(dirty)
        slot.mkdir()
        image = base.copy()
        if dirty:
            image[ring] = white[ring]
            image[strip] = hair[strip]
        path = slot / "plane.glb"
        textured_plane(path, np.pad(image, ((48, 48), (48, 48), (0, 0)), mode="edge"))
        pipeline.Stage(tmp_path, slot, {}, str(exe)).host(
            "faceparts",
            input=path,
            output=slot,
            size=96,
            reference_fov=fp.DEFAULT_FOV,
            colors=fp.COLORS,
            comparison_only=True,
            layers=["skin"],
            front_only=True,
        )
        pixels = np.array(Image.open(slot / "skin_front.png").convert("RGB"))
        nw = skin.contamination(pixels, base, white, ring).sum()
        nh = skin.contamination(pixels, base, hair, strip).sum()
        if dirty:
            assert nw > ring.sum() * 0.85 and nh > strip.sum() * 0.85
        else:
            assert nw == nh == 0
