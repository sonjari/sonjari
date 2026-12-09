"""Known pixel masks, surfaces and independent cameras for face parts."""

import numpy as np
from PIL import Image
import pytest


def images():
    from test_gen3d_char_texfix_w6 import face

    a = np.full((240, 240, 4), 255, np.uint8)
    a[..., :3] = [209, 153, 123]
    a[20:220, :, :3] = face()
    for x in (75, 165):
        a[125:128, x - 3 : x, :3] = 252
    b = a.copy()
    b[..., :3] = [209, 153, 123]
    return a, b


def test_no_difference_and_seam_accounting():
    from alture_jarvis.gen3d.char import faceparts as fp

    a, b = images()
    masks, _, _ = fp.separate(a, a)
    assert not any(x.any() for x in masks.values())
    b[2:5, 5:21, :3] += 18
    masks, other, components = fp.separate(a, b)
    assert other[2:5, 5:21].all() and components
    audit = fp.pair_audit(a, b, masks)
    assert audit["outside_changed"] == 48
    almost = a.copy()
    almost[0, 0, 0] -= 1
    assert fp.pair_audit(a, almost, masks)["outside_changed"] == 1
    assert fp.pair_audit(a, a, masks)["outside_changed"] == 0
    assert all(not mask[2:5, 5:21].any() for mask in masks.values())
    assert np.array_equal(
        sum(x.astype(int) for x in [other, *masks.values()]), fp.difference(a, b)
    )


def test_original_eye_pigments_and_sclera_under_the_disk():
    from alture_jarvis.gen3d.char import faceparts as fp

    a, b = images()
    masks, _, _ = fp.separate(a, b)
    for side, x in [("left", 75), ("right", 165)]:
        assert masks[side + "_iris"][133, x]
        assert masks[side + "_highlight"][126, x - 2]
        assert masks[side + "_white"][130, x + 15]
        assert masks[side + "_line"].any() and masks[side + "_brow"].any()
    assert masks["mouth"].any()
    skin, patch = fp.skin_paint(a, b, masks)
    assert (
        patch[133, 75] and np.max(abs(skin[133, 75].astype(int) - a[130, 90, :3])) < 16
    )


def test_offset_surface_maintains_front_pixel_and_normal_distance():
    from alture_jarvis.gen3d.char import faceparts as fp

    cam = fp.Camera(256, 49.13)
    pts = np.array([[0.12, 0.05, 0.15], [-0.10, -0.02, 0.17]])
    normals = np.array([[0.6, 0, 0.8], [-0.6, 0, 0.8]])
    px = cam.project(pts)[:, :2]
    lifted = cam.lift(pts, normals, 0.015)
    np.testing.assert_allclose(cam.project(lifted)[:, :2], px, atol=1e-6)
    np.testing.assert_allclose(((lifted - pts) * normals).sum(1), 0.015, atol=1e-7)
    assert np.allclose(fp.FACEPART_OFFSETS["highlight"], 0.026)


def test_wrong_camera_and_shift_reduce_independent_iou():
    from alture_jarvis.gen3d.char import faceparts as fp

    ref = fp.Camera(256, 49.13)

    def render(camera, shift):
        uv = np.array([[48, 108], [68, 108], [48, 120], [68, 120]]) + [shift, 0]
        p = camera.at_depth(uv, np.full(4, 0.28))
        owner, _ = fp.hits(ref, p, np.array([[0, 2, 1], [1, 2, 3]]))
        return owner >= 0

    truth = render(ref, 0)
    assert fp.iou(truth, render(ref, 0)) == 1
    assert fp.iou(truth, render(ref, 10)) < 0.5
    assert fp.iou(truth, render(fp.Camera(256, 60), 0)) < 0.90


def test_nose_and_foreground_hair_disqualify_first_hit():
    from alture_jarvis.gen3d.char import faceparts as fp

    valid = np.ones((12, 12), bool)
    connected = valid.copy()
    hair = np.zeros_like(valid)
    z = np.zeros(valid.shape)
    z[5, 4] = 0.08
    hair[6, 4] = True
    connected[7, 5] = False
    keep = fp.visible_skin(valid, connected, hair, z, np.zeros_like(z), 0.025)
    assert keep[5, 5] and not keep[5, 4] and not keep[6, 4] and not keep[7, 5]


def test_shifted_blue_eyes_follow_changed_components():
    from alture_jarvis.gen3d.char import faceparts as fp

    a, b = images()
    a = np.roll(a, -72, axis=0)
    green = a[..., 1].astype(int) > a[..., 0].astype(int) + 12
    a[green, :3] = [35, 85, 148]
    masks, _, _ = fp.separate(a, b)
    assert masks["left_iris"][61, 75] and masks["right_white"][58, 180]
    assert masks["mouth"].any()


def test_single_colour_surface_and_plate_export(tmp_path):
    from test_gen3d_char_texfix_w6 import textured_plane
    from alture_jarvis.gen3d.char import faceparts as fp

    a, b = images()
    Image.fromarray(a).save(tmp_path / "a.png")
    Image.fromarray(b).save(tmp_path / "b.png")
    path = tmp_path / "plane.glb"
    textured_plane(path, b[..., :3])
    receipt = fp.build(tmp_path / "a.png", tmp_path / "b.png", path, tmp_path)
    result = tmp_path / "faceparts.glb"
    doc, _ = fp.glb._chunks(result.read_bytes())
    assert "KHR_materials_unlit" not in doc["materials"][0].get("extensions", {})
    geo = fp.read_plates(result)
    assert len(geo) == 9 and "left_white" not in geo
    assert np.allclose(geo["left_iris"][0][:, 2], 0.030)
    assert receipt["parts"]["left_iris"]["discarded"] == 0
    blob = result.read_bytes()
    again = fp.build(tmp_path / "a.png", tmp_path / "b.png", path, tmp_path)
    assert again == receipt and blob == result.read_bytes()
    fp.build(tmp_path / "a.png", tmp_path / "a.png", path, tmp_path)
    assert result.read_bytes() == path.read_bytes()


def test_acceptance_rejects_colour_coverage_and_burial():
    from alture_jarvis.gen3d.char import faceparts as fp

    good = dict(
        pixels=10, render_pixels=10, iou=0.95, mean_rgb_error=0.02, buried={"front": 0}
    )
    assert fp.quality({"eye": good.copy()}, 0)["accepted"]
    for change in (dict(iou=0.4), dict(mean_rgb_error=0.15), dict(buried={"front": 1})):
        assert not fp.quality({"eye": {**good, **change}}, 0)["accepted"]


def test_line_lift_and_uv_follow_the_outer_corner():
    from alture_jarvis.gen3d.char import faceparts as fp

    cam = fp.Camera(12)
    yy, xx = np.indices((13, 13))
    pts = cam.at_depth(
        np.column_stack((xx.ravel(), yy.ravel())), np.zeros(xx.size)
    ).reshape(13, 13, 3)
    normals = np.zeros_like(pts)
    normals[..., 2] = 1
    surface = dict(points=pts, normals=normals, height=1.0)
    mask = np.zeros((12, 12), bool)
    mask[5, 3:9] = True
    for side, sign in (("left", -1), ("right", 1)):
        p, tri, uv = fp.plate(cam, surface, side + "_line", mask, (3, 9))
        assert len(tri) == 12 and np.allclose(cam.project(p)[:, :2] / cam.size, uv)
        outer = p[uv[:, 0].argmax(), 2] - p[uv[:, 0].argmin(), 2]
        assert 0.004 < sign * outer <= 0.005
    alpha = fp._alpha(mask)
    assert np.all(alpha[~mask] == 0) and np.all(
        (alpha[mask] > 127) & (alpha[mask] < 255)
    )


def test_invalid_alpha_cannot_place_parts():
    from alture_jarvis.gen3d.char import faceparts as fp

    a, b = images()
    b[9, 8, 3] = 0
    with pytest.raises(ValueError):
        fp.separate(a, b)


def test_nearby_skin_entry_is_buried_but_exit_or_hair_is_only_occluded():
    from alture_jarvis.gen3d.char import faceparts as fp

    # Each ray has two head intersections in front of its plate. Inspect the
    # closest crossing to that plate, independent of triangle enumeration order.
    pix = np.array([1, 1, 2, 2, 3, 3])
    depth = np.array([0.7, 0.2, 0.6, 0.1, 0.2, 0.7])
    enter = np.array([True, True, True, False, True, True])
    skin = np.array([True, True, True, True, False, True])
    hidden, buried = fp.shell_crossings(pix, depth, enter, skin)
    assert hidden.tolist() == [1, 2, 3] and buried.tolist() == [1]


def test_existing_tool_routes_faceparts(monkeypatch):
    from alture_jarvis import gen3d_tools
    from alture_jarvis.gen3d.char import tools

    obj = next(
        cls
        for cls in vars(gen3d_tools).values()
        if isinstance(cls, type) and "char_carve" in vars(cls)
    )
    stage = object.__new__(obj)
    monkeypatch.setattr(obj, "_char_dir", lambda self, opt: "folder")
    monkeypatch.setattr(
        tools, "make_stage", lambda root, name, args: (root, name, args["mode"])
    )
    assert stage.char_carve({"mode": "faceparts"}) == (
        "folder",
        "faceparts",
        "faceparts",
    )


def test_lower_lid_retains_the_width_of_the_painted_stroke():
    from alture_jarvis.gen3d.char import faceparts as fp

    a, b = images()
    for cx in (75, 165):
        a[140:144, cx - 6 : cx + 7, :3] = [81, 53, 46]
    masks, _, _ = fp.separate(a, b)
    assert masks["left_line"][140:144, 75].all()


def test_webp_only_source_preserves_head_roughness_and_uses_new_sclera(tmp_path):
    from test_gen3d_char_texfix_w6 import textured_plane
    from alture_jarvis.gen3d.char import faceparts as fp
    import io

    a, b = images()
    raw = tmp_path / "head.glb"
    textured_plane(raw, b[..., :3])
    writer = fp._Output(raw)
    buf = io.BytesIO()
    Image.fromarray(b[..., :3]).save(buf, format="WEBP", lossless=True)
    writer.doc["images"][0] = dict(
        mimeType="image/webp", bufferView=writer.view(buf.getvalue())
    )
    texture = writer.doc["textures"][0]
    src = texture.pop("source")
    texture["extensions"] = {"EXT_texture_webp": {"source": src}}
    writer.doc["extensionsUsed"].append("EXT_texture_webp")
    writer.save(raw)
    im1, im2 = tmp_path / "original.png", tmp_path / "bare.png"
    Image.fromarray(a).save(im1)
    Image.fromarray(b).save(im2)
    fp.build(im1, im2, raw, tmp_path)
    doc, data = fp.glb._chunks((tmp_path / "faceparts.glb").read_bytes())
    pbr = doc["materials"][0]["pbrMetallicRoughness"]
    assert pbr["roughnessFactor"] == 0.5 and pbr["metallicFactor"] == 0.25
    texture = doc["textures"][pbr["baseColorTexture"]["index"]]
    new = doc["images"][texture["source"]]
    view = doc["bufferViews"][new["bufferView"]]
    offset = view["byteOffset"]
    with Image.open(io.BytesIO(data[offset : offset + view["byteLength"]])) as im:
        rgb = np.array(im.convert("RGB"))
    assert new["mimeType"] == "image/png" and not texture.get("extensions")
    assert np.any(rgb != b[..., :3])
