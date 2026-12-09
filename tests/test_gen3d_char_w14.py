import numpy as np
import pytest
from alture_jarvis.gen3d.char import facefinish as finish


def test_strip_is_level_in_texels_and_preserves_continuous_colour():
    x = np.arange(64, dtype=float)
    edge = 26 + 6 * np.sin(x / 16)
    y = np.arange(48)[:, None]
    image = np.rint(np.clip(128 + 10 * (y - edge), 0, 255)).astype("uint8")
    xy = np.column_stack([x + 0.5, edge + 0.5])
    uv, strip, ratio = finish.level_strip(image, xy, x, edge + 0.5)
    assert np.ptp(uv[:, 1]) < 1e-6
    assert ratio < 2
    row = round(uv[0, 1] * len(strip) - 0.5)
    assert np.ptp(strip[row, 2:-2]) < 9
    assert np.ptp(image[round(edge.mean()), 2:-2]) > 50


def test_lower_contour_reduces_stairs_preserves_opening_and_upper_edge():
    y, x = np.indices((68, 80))
    mask = ((y - 34) / 23) ** 2 + ((x - 40) / 29) ** 2 < 1
    field, cols, edge = finish.lower_contour(mask)
    assert np.array_equal(field[:34] > 0, mask[:34])
    assert abs(int((field > 0).sum()) - int(mask.sum())) < 50
    assert np.std(np.diff(edge, n=2)[10:-10]) < 0.4
    assert finish.lower_contour(np.zeros_like(mask)) is None


def test_ellipsoid_is_unit_outwards_and_leaves_protected_vertices():
    positions = np.array([[1, 0, 0.5], [-1, 0, 0.5], [0, 2, 0.5], [0, 0, 0]])
    normal = np.tile([0.0, 0.0, 1.0], (4, 1))
    new = finish.ellipsoid_normals(
        positions, normal, [0, 0, 0], [1, 2, 1], [1, 1, 0.5, 0]
    )
    assert np.allclose(np.linalg.norm(new, axis=1), 1)
    assert new[0, 0] > 0.8 and new[1, 0] < -0.8
    assert new[2, 1] > 0.2
    assert np.array_equal(new[3], normal[3])


def test_density_reports_texels_per_gltf_metre_at_different_scales():
    pos = np.array([[0.0, 0, 0], [1.0, 0, 0], [0.0, 1, 0]])
    uv = pos[:, :2]
    tri = np.array([[0, 1, 2]])
    for scale, expect in [(1.0, 256.0), (2.0, 128.0)]:
        row = finish.density(pos * scale, uv, tri, (256, 256))
        assert row["area_weighted_px_per_m"] == pytest.approx(expect)
    assert (
        finish.density(pos * 0, uv, tri, (256, 256))["area_weighted_px_per_m"] is None
    )


def _plate(occupied):
    size = len(occupied)
    y, x = np.where(occupied)
    stride = size + 1
    origin = y * stride + x
    used, slots = np.unique(
        origin[:, None] + [0, 1, stride, stride + 1], return_inverse=True
    )
    row, col = np.divmod(used, stride)
    pixels = np.column_stack((col, row))
    quads = slots.reshape(-1, 4)
    faces = np.vstack((quads[:, [0, 2, 1]], quads[:, [1, 2, 3]]))
    pos = np.column_stack((col, -row, np.zeros(len(col)))) * 0.002
    colours = np.full((size, size, 4), 255, np.uint8)
    colours[..., :3] = [50, 100, 80]
    return pos, faces, pixels / size, colours


def test_iris_grid_is_remeshed_and_reports_a_straight_uv_rim():
    size = 108
    y, x = np.indices((size, size))
    occupied = ((x - 54) / 29) ** 2 + ((y - 54) / 24) ** 2 < 1
    pos, faces, coords, colours = _plate(occupied)
    out, gate = finish.iris_candidate(pos, faces, coords, colours)
    assert gate["rms"][1] < 0.35 < gate["rms"][0]
    assert gate["uv_folded_triangles"] == 0
    assert gate["uv_max_to_min_stretch"] < 2.2
    xyz, tris, uv, tex = out
    assert np.array_equal(xyz[: len(pos)], pos)
    assert tris.max() < len(xyz)
    assert np.count_nonzero(np.isclose(uv[len(pos) :, 1], uv[-1, 1])) > 48
    assert np.prod(tex.shape[:2]) < size**2
    # Already straightened inputs keep their geometry and their texture.
    skipped, why = finish.iris_candidate(xyz, tris, uv, tex)
    assert skipped is None and why["reason"] == "already_continuous_or_non_grid"


def test_half_column_rim_samples_do_not_fold_thin_uv_triangles():
    y, x = np.indices((108, 108))
    mask = ((x - 54) / 29) ** 2 + ((y - 54 - 0.2 * (x - 54)) / 24) ** 2 < 1
    mask &= ~((y > 69) & (x < 50) & (y > 70 + (x - 45) * 0.5) & (x > 42))
    out, gate = finish.iris_candidate(*_plate(mask))
    assert out is not None
    assert gate["uv_folded_triangles"] == 0
    assert gate["uv_max_to_min_stretch"] < 3.3
