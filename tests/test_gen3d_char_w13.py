import numpy as np
from alture_jarvis.gen3d.char import facestrokes as ink
from alture_jarvis.gen3d.char.faceparts import Camera
from alture_jarvis.gen3d.char.texsurface import raster


def fixture():
    size = 96
    y, x = np.indices((size, size))
    mask = (
        (x > 8)
        & (x < 85)
        & (abs(y - (30 + x * 0.2)) < 1 + (1 - abs(x - 46) / 40).clip(0) * 4)
    )
    bare = np.full((size, size, 3), [201, 153, 130], np.uint8)
    rgb = bare.copy()
    rgb[mask] = np.column_stack(
        [60 + x[mask] // 2, 48 + x[mask] // 2, 45 + x[mask] // 2]
    )
    surface = {
        "points": np.zeros((size + 1, size + 1, 3)),
        "depth": np.zeros(mask.shape),
        "height": 1,
    }
    return rgb, bare, mask, surface


def test_cut_outline_contains_fractional_edges_without_changing_uv0():
    rgb, bare, mask, surface = fixture()
    field = ink.stroke_field(mask, mask)
    (pos, tri, uv), tex = ink.cut_stroke(Camera(len(mask)), surface, field, rgb, (0, 0))
    xy = Camera(len(mask)).project(pos)[:, :2]
    assert len(tri) > 0 and np.all(tri >= 0)
    assert np.count_nonzero(np.any(abs(xy - np.round(xy * 2) / 2) > 0.02, axis=1)) > 30
    assert np.allclose(uv, xy / len(mask)) and tex.shape[:2] == mask.shape
    assert np.all(tex[..., 3] == 255)


def test_slanted_lid_has_lower_screen_stair_error_than_pixel_quads():
    size, zoom, slope = 80, 6, 0.27
    y, x = np.indices((size, size))
    mask = (x >= 6) & (x < 70) & (abs(y - (slope * x + 23)) < 3.7)
    field = ink.stroke_field(mask, np.ones_like(mask))
    cam = Camera(size)
    (pts, indices, _), _ = ink.cut_stroke(
        cam,
        {"depth": np.zeros_like(x), "height": 1},
        field,
        np.zeros((size, size, 3), np.uint8),
        (0, 0),
    )
    screen = cam.project(pts)
    screen[:, :2] = screen[:, :2] * zoom - 0.5
    owner, _ = raster(screen, indices, (size * zoom, size * zoom))
    cols = np.arange(12 * zoom, 64 * zoom)

    def edge_rms(image):
        top = image[:, cols].argmax(0)
        return np.std((top + 0.5 - slope * (cols + 0.5)) / zoom)

    squares = np.repeat(np.repeat(mask, zoom, axis=0), zoom, axis=1)
    assert edge_rms(squares) > 0.25
    assert edge_rms(owner >= 0) < 0.17


def test_brow_profile_keeps_source_taper():
    rgb, bare, mask, _ = fixture()
    seed = mask & (
        abs(np.indices(mask.shape)[0] - (30 + np.indices(mask.shape)[1] * 0.2)) < 1.5
    )
    field, color = ink.brow_profile(rgb, bare, seed, np.ones_like(mask))
    assert (field[:, 46] > 0).sum() >= (field[:, 13] > 0).sum() + 4


def test_visible_brow_samples_source_colour_along_its_length():
    rgb, bare, mask, _ = fixture()
    _, color = ink.brow_profile(rgb, bare, mask, np.ones_like(mask))
    assert abs(int(color[44, 70, 0]) - int(color[34, 20, 0])) >= 15


def test_round_brow_tip_keeps_observed_width_without_becoming_a_point():
    y, x = np.indices((70, 100))
    cap = (x - 20) ** 2 + (y - 33) ** 2 <= 36
    mask = cap | ((x >= 20) & (x <= 75) & (abs(y - 33) <= 6))
    bare = np.full((*mask.shape, 3), 184, np.uint8)
    art = bare.copy()
    art[mask] = 78
    field, _ = ink.brow_profile(art, bare, mask, np.ones_like(mask))
    assert abs(int((field[:, 17] > 0).sum()) - int(mask[:, 17].sum())) <= 2


def test_brow_cannot_bridge_foreground_or_draw_on_unchanged_skin():
    rgb, bare, mask, _ = fixture()
    visible = np.ones_like(mask)
    visible[:, 40:46] = False
    field, _ = ink.brow_profile(rgb, bare, mask, visible)
    assert (field[:, 39] > 0).any() and (field[:, 46] > 0).any()
    assert not (field[:, 40:46] > 0).any()
    clean, _ = ink.brow_profile(bare, bare, mask, visible)
    assert not (clean > 0).any()


def test_detached_brow_is_preferred_to_false_eyelid_seed():
    bare = np.full((90, 90, 3), 170, np.uint8)
    rgb = bare.copy()
    opening = np.zeros(bare.shape[:2], bool)
    opening[58:67, 29:57] = True
    eyelid = np.zeros_like(opening)
    eyelid[54:57, 29:57] = True
    brow = np.zeros_like(opening)
    brow[32:38, 26:61] = True
    rgb[brow | eyelid] = 60
    assert np.array_equal(ink.brow_seed(rgb, bare, eyelid, opening), brow)
    assert np.array_equal(ink.brow_seed(bare, bare, eyelid, opening), eyelid)


def test_detached_brow_keeps_observed_tip_across_occluding_fringe():
    bare = np.full((90, 90, 3), 170, np.uint8)
    rgb = bare.copy()
    opening = np.zeros(bare.shape[:2], bool)
    opening[58:67, 29:57] = True
    brow = np.zeros_like(opening)
    brow[32:38, 28:50] = True
    brow[33:36, 53:59] = True
    rgb[brow] = 60
    assert np.array_equal(ink.brow_seed(rgb, bare, brow, opening), brow)


def test_recovered_lid_uses_original_pigment_next_to_red_accent():
    rgb, bare, mask, surface = fixture()
    tex = np.full((*mask.shape, 4), [155, 50, 45, 0], np.uint8)
    opening = np.zeros_like(mask)
    opening[25, 10:85] = True
    geom, paint = ink.contour_part(
        Camera(len(mask)),
        surface,
        "left_line",
        rgb,
        bare,
        mask,
        np.ones_like(mask),
        opening,
        tex,
        {"detail": "many", "width": 1.0},
    )
    pos, _, uv = geom
    origin = np.rint(
        np.median(
            Camera(len(mask)).project(pos)[:, :2] - uv * paint.shape[1::-1], axis=0
        )
    ).astype(int)
    assert np.array_equal(paint[39 - origin[1], 46 - origin[0], :3], rgb[39, 46])
