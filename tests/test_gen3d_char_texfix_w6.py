"""Known drawings and surfaces for post-bake face correction."""

import numpy as np
import pytest
from PIL import Image, ImageDraw
from alture_jarvis.gen3d.char import texfix as fix
from alture_jarvis.gen3d.char import texsurface as surf


def face():
    im = Image.new("RGB", (240, 200), (209, 153, 123))
    d = ImageDraw.Draw(im)
    for cx in (75, 165):
        d.ellipse(
            (cx - 26, 101, cx + 26, 120),
            fill=(218, 210, 208),
            outline=(40, 31, 30),
            width=2,
        )
        d.ellipse((cx - 8, 102, cx + 8, 118), fill=(61, 112, 79))
        d.ellipse((cx - 4, 104, cx + 4, 112), fill=(14, 20, 16))
        d.line((cx - 24, 94, cx + 23, 92), fill=(122, 87, 73), width=3)
    d.line((104, 151, 136, 151), fill=(85, 50, 44), width=2)
    return np.asarray(im).copy()


def test_eye_alignment_and_identity():
    a = face()
    eyes = fix.features(a)
    pts = fix.eye_points(eyes)
    assert pts.shape == (4, 2)
    assert np.allclose(fix.register(pts, pts + np.array([9, -4]))(pts), pts + [9, -4])
    assert not fix.differences(a, a, eyes)


def test_skin_edit_and_ambiguous_change():
    goal = face()
    base = goal.copy()
    base[129, 72] = [114, 61, 47]
    goal[15:18, 30:34] = [71, 83, 177]
    edits = fix.differences(base, goal, fix.features(base))
    assert sorted(e["kind"] for e in edits) == ["skin", "확인"]


def test_first_face_and_uv():
    xyz = np.array(
        [[0, 0, 1], [6, 0, 1], [0, 6, 1], [0, 0, 0], [6, 0, 0], [0, 6, 0]], float
    )
    tri = np.array([[0, 1, 2], [3, 4, 5]])
    i, w = surf.raster(xyz, tri, (7, 7))
    assert i[2, 2] == 0 and np.allclose(w[2, 2] @ xyz[tri[0]], [2, 2, 1])
    assert i[6, 6] == -1


@pytest.mark.parametrize(
    "key",
    [
        "protected",
        "forks",
        "blobs",
        "iris99",
        "gaps",
        "white_error",
        "orm_error",
        "stripe_excess",
    ],
)
def test_quality_gate_both_directions(key):
    stats = dict(
        protected=0,
        forks=0,
        blobs=2,
        iris99=0.009,
        gaps=0,
        white_error=0.029,
        orm_error=0,
    )
    assert fix.failures(stats, 2) == []
    stats[key] = {
        "protected": 1,
        "forks": 1,
        "blobs": 3,
        "iris99": 0.011,
        "gaps": 1,
        "white_error": 0.031,
        "orm_error": 1,
        "stripe_excess": 0.031,
    }[key]
    assert key in fix.failures(stats, 2)


def test_inpaint_removes_only_the_enclosed_mark():
    target = face()
    dirty = target.copy()
    dirty[130:134, 75:79] = [84, 55, 39]
    mask = np.any(dirty != target, axis=2)
    repaired = fix.inpaint(dirty, mask, fix.skin_pixels(dirty))
    assert np.array_equal(repaired, target)
    assert np.array_equal(fix.inpaint(target, mask, fix.skin_pixels(target)), target)


def test_marks_keep_matching_blush():
    target = face()
    target[130:133, 68:75] = [165, 88, 71]
    dirty = target.copy()
    dirty[134:137, 165:169] = [105, 41, 39]
    f = fix.features(dirty)
    ref = fix.features(target)
    mask, pic, records = fix.marks(dirty, f, target, ref, target, ref, [])
    assert not mask[131, 71] and np.array_equal(pic[131, 71], target[131, 71])
    assert (
        mask[135, 167] and np.max(abs(pic[135, 167].astype(int) - target[135, 167])) < 3
    )


def test_four_points_reject_reflection():
    pts = fix.eye_points(fix.features(face()))
    with pytest.raises(ValueError):
        fix.register(pts, pts * [-1, 1])


def test_brow_and_fork_need_a_separate_stroke():
    y, x = np.indices((40, 100))
    stroke = (abs(y - 13) <= 1) & (x > 9) & (x < 90)
    zone = (abs(y - 14) <= 9) & (x > 9) & (x < 90)
    liner = (y >= 21) & (y <= 23)
    clean = np.full((40, 100, 3), 190, np.uint8)
    clean[stroke] = 90
    clean[liner] = 40
    clean[20] = 90
    assert fix.fork_count(clean, stroke, zone & ~liner, liner) == 0
    fork = clean.copy()
    fork[17, 20:70] = 80
    assert fix.fork_count(fork, stroke, zone & ~liner, liner) > 0
    ref = face()
    f = fix.features(ref)
    dirty = ref.copy()
    dirty[fix.grow(f["brow"], 1)] = [60, 38, 30]
    k = fix.features(dirty)
    mask, corrected = fix.brow_proposal(dirty, k, ref, f)
    assert mask.any() and np.mean(corrected[k["brow"]]) > np.mean(dirty[k["brow"]])
    assert np.array_equal(corrected[k["opening"]], dirty[k["opening"]])


def test_sclera_bins_and_stripe_leave_iris_untouched():
    target = face()
    f = fix.features(target)
    source = target.copy()
    bins = fix.height_bins(f)
    for k in range(5):
        source[bins == k] = (target[bins == k] * (0.55 + k * 0.06)).astype(np.uint8)
    mask, pic = fix.sclera_proposal(source, f, target, f)
    assert max(abs(fix.white_levels(target, bins) - fix.white_levels(pic, bins))) < 0.03
    assert np.array_equal(pic[~mask], source[~mask])
    _, area, _ = fix.stripe(target, f)
    stripe = target.copy()
    yy, xx = np.where(area)
    stripe[yy[(xx % 4) == 0], xx[(xx % 4) == 0]] = 255
    assert fix.stripe(stripe, f)[0] > fix.stripe(target, f)[0] + 0.03


def test_mouth_corners_move_with_fixed_width():
    drawing = face()
    goal = drawing.copy()
    goal[147:154, 100:140] = [209, 153, 123]
    for x in range(104, 137):
        y = 151 - round(3 * (abs(x - 120) / 16) ** 2)
        goal[y : y + 2, x] = [85, 50, 44]
    f = fix.features(drawing)
    g = fix.features(goal)
    mask, new, shift = fix.mouth_proposal(drawing, f, drawing, f, goal, g)
    assert shift[0] < 0 and shift[-1] < 0
    assert np.array_equal(new[~mask], drawing[~mask])
    assert np.array_equal(fix.mouth_trace(new, f)[0], fix.mouth_trace(drawing, f)[0])


def test_join_only_the_broken_lid():
    target = face()
    f = fix.features(target)
    dirty = target.copy()
    e = f["eyes"][0]
    x = e["xs"][len(e["xs"]) // 2]
    y = np.where(f["lower"][:, x])[0][0]
    dirty[y - 2 : y + 3, x - 2 : x + 3] = [100, 95, 92]
    assert fix.lower_values(dirty, f)[0] > 0
    _, pic = fix.liner_proposal(dirty, f, target, f)
    assert fix.lower_values(pic, f)[0] < fix.lower_values(dirty, f)[0]
    assert np.array_equal(dirty[f["iris"]], pic[f["iris"]])
    assert fix.upper_gaps(target, f)[0] == 0
    x = e["xs"][len(e["xs"]) // 4]
    t = e["top"][len(e["xs"]) // 4]
    upper = target.copy()
    upper[t - 6 : t + 1, x - 1 : x + 2] = 190
    assert fix.upper_gaps(upper, f)[0] > 0
    _, joined = fix.liner_proposal(upper, f, target, f)
    assert fix.upper_gaps(joined, f)[0] == 0


def test_rule_source_has_no_fixture_regions():
    import inspect, re
    from alture_jarvis.gen3d.char import texfix_stage

    for module in (fix, surf, texfix_stage):
        src = inspect.getsource(module)
        assert not re.search(
            r"generated_reports|paint_lines|heroine_|labels_c|\[\s*\d{3}:\d{3}|\(\s*\d{3}\s*,\s*\d{3}\s*\)",
            src,
        )


@pytest.mark.parametrize("iris_color", [(60, 79, 136), (122, 76, 48)])
def test_scleral_lobes_locate_non_green_eyes(iris_color):
    rgb = face()
    rgb[np.all(rgb == [61, 112, 79], axis=2)] = iris_color
    f = fix.features(rgb)
    assert f["iris"][110, 75] and f["iris"][110, 165]
    blank = np.full_like(rgb, [190, 155, 124])
    with pytest.raises(ValueError):
        fix.features(blank)


def textured_plane(path, rgb):
    import io, json, struct

    pos = np.array([[-1, 1, 0], [1, 1, 0], [-1, -1, 0], [1, -1, 0]], "<f4")
    uv = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], "<f4")
    idx = np.array([0, 2, 1, 2, 3, 1], "<u2")
    image = io.BytesIO()
    Image.fromarray(rgb).save(image, format="PNG")
    data = bytearray()
    views = []
    for blob in (pos.tobytes(), uv.tobytes(), idx.tobytes(), image.getvalue()):
        data.extend(bytes(-len(data) % 4))
        views.append(dict(buffer=0, byteOffset=len(data), byteLength=len(blob)))
        data.extend(blob)
    prim = dict(attributes={"POSITION": 0, "TEXCOORD_0": 1}, indices=2, material=0)
    acc = [
        dict(bufferView=i, componentType=t, count=n, type=s)
        for i, t, n, s in [
            (0, 5126, 4, "VEC3"),
            (1, 5126, 4, "VEC2"),
            (2, 5123, 6, "SCALAR"),
        ]
    ]
    doc = dict(
        asset={"version": "2.0"},
        meshes=[dict(primitives=[prim])],
        nodes=[{"mesh": 0}],
        scenes=[{"nodes": [0]}],
        scene=0,
        accessors=acc,
        bufferViews=views,
        buffers=[dict(byteLength=len(data))],
        images=[dict(bufferView=3, mimeType="image/png")],
        textures=[dict(source=0)],
        materials=[
            dict(
                pbrMetallicRoughness=dict(
                    baseColorTexture=dict(index=0),
                    roughnessFactor=0.5,
                    metallicFactor=0.25,
                )
            )
        ],
    )
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    data.extend(bytes(-len(data) % 4))
    buf = (
        struct.pack("<II", len(body), 0x4E4F534A)
        + body
        + struct.pack("<II", len(data), 0x004E4942)
        + data
    )
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, len(buf) + 12) + buf)


def test_embedded_material_roundtrip_and_independent_rollback(tmp_path, monkeypatch):
    from alture_jarvis.gen3d.char import ledger, pipeline

    goal = np.array(
        Image.fromarray(face()).resize((256, 256), Image.Resampling.NEAREST)
    )
    baked = goal.copy()
    baked[np.all(baked == [218, 210, 208], axis=2)] = [166, 161, 159]
    baked[168:171, 179:183] = [103, 60, 41]
    textured_plane(tmp_path / "head.glb", baked)
    for name in ("front", "approved"):
        Image.fromarray(goal).save(tmp_path / (name + ".png"))
    ledger.from_folder(
        tmp_path, {"head": "head.glb", "front": "front.png", "approved": "approved.png"}
    )
    initial = surf.Material(tmp_path / "head.glb")
    assert np.all(initial.orm == [255, 128, 64])

    def unsafe(pic, f, ref, rf):
        mask = f["white"]
        proposal = pic.copy()
        proposal[mask] = 0
        return mask, proposal

    monkeypatch.setattr(fix, "sclera_proposal", unsafe)
    result = pipeline.execute(tmp_path, "texfix", {"target_image": "approved"})
    assert result["ok"], result
    from pathlib import Path

    out = Path(result["folder"])
    mat = surf.Material(out / "fixed.glb")
    m = result["metrics"]
    assert m["items"]["white"]["status"] == "못 함"
    assert m["items"]["orm"]["status"] == "적용"
    assert m["items"]["skin"]["status"] == "적용"
    assert np.any(mat.orm != initial.orm) and np.array_equal(
        mat.mesh.uv, initial.mesh.uv
    )
    assert mat.pbr["roughnessFactor"] == mat.pbr["metallicFactor"] == 1
    with np.load(out / "changed_texels.npz") as changed:
        assert "white" not in changed and "orm" in changed and len(changed["skin"]) > 0
    assert ledger.read(tmp_path)["touches"] == []


def test_side_samples_require_nearby_visible_depth():
    from types import SimpleNamespace
    from alture_jarvis.gen3d.char.texfix_stage import side_votes

    ids = np.tile(np.arange(3)[:, None], (1, 4))
    rgb = np.full((3, 3, 3), 170, np.uint8)
    side = SimpleNamespace(
        front=np.array([[0, 0, 1.0], [1, 1, -5], [2, 2, 3]]),
        valid=np.eye(3, dtype=bool),
        footprint=lambda shape: (ids, np.ones_like(ids, float) / 4),
        render=lambda atlas: rgb,
    )
    front = SimpleNamespace(depth=np.ones((3, 3)))
    keys, _, _ = side_votes(side, front, rgb, np.ones((3, 3), bool), rgb)
    assert keys.tolist() == [[0, 0, 0, 0]]


def test_brow_ratio_matches_known_skin_and_preserves_surroundings():
    img = np.full((10, 12, 3), [200, 160, 140], np.uint8)
    mask = np.zeros(img.shape[:2], bool)
    mask[4:6, 3:9] = True
    current = {"rgb_ratio": [1, 1, 1]}
    target = {"rgb_ratio": [0.75, 0.8, 0.95]}
    repaired = fix.match_brow_ratio(img, mask, current, target)
    assert np.array_equal(repaired[~mask], img[~mask])
    assert np.all(repaired[mask] == [150, 128, 133])
    assert np.array_equal(fix.match_brow_ratio(img, mask, current, current), img)


def test_target_carve_can_start_from_images_only(monkeypatch):
    from types import SimpleNamespace
    from alture_jarvis.gen3d.char import carve_stage

    stage = SimpleNamespace(data={"chain": {}}, options={"target_image": "approved"})
    guide = {"views": [{"angle": 0}]}
    monkeypatch.setattr(carve_stage, "automatic_profile", lambda stage: guide)
    monkeypatch.setattr(
        carve_stage, "fit_head", lambda stage, profile: {"target_met": profile == guide}
    )
    assert carve_stage.run(stage) == {"target_met": True, "automatic_profile": guide}
    stage.options["model"] = "body"
    with pytest.raises(ValueError):
        carve_stage.run(stage)


def test_classification_uses_mouth_trace_and_eye_layers():
    base = face()
    f = fix.features(base)
    goal = base.copy()
    e = f["eyes"][0]
    x = e["xs"][len(e["xs"]) // 3]
    y = np.flatnonzero(f["lower"][:, x])[0]
    goal[y : y + 1, x - 1 : x + 2] = [1, 1, 1]
    goal[92:94, 83:93] = [65, 35, 34]
    goal[150:151, 114:126] = [87, 52, 45]
    goal[142:144, 125:128] = [22, 92, 205]
    kinds = [e["kind"] for e in fix.differences(base, goal, f)]
    assert all(k in kinds for k in ("liner", "brow", "mouth", "확인"))


def test_unedited_eye_and_brow_are_independently_locked():
    source = face()
    goal = source.copy()
    f = fix.features(source)
    left_brow = f["brow"].copy()
    left_brow[:, 120:] = False
    goal[left_brow] = [97, 66, 60]
    locked = fix.matching_parts(source, f, goal, f)
    assert not locked[left_brow].any()
    assert locked[f["opening"]].all()
    assert locked[f["brow"] & ~left_brow].all()


def test_lid_gap_is_joined_when_features_come_from_the_broken_texture():
    # 12-05 클로드 고침 빼기: 위 시험은 깨끗한 목표 그림에서 아이라인 자리를 읽어
    # 틈 잇기(upper)를 빼도 통과했다. 실제 굽기는 끊긴 텍스처 자신에서 자리를 읽는다.
    target = face()
    f = fix.features(target)
    e = f["eyes"][0]
    x = e["xs"][len(e["xs"]) // 4]
    t = e["top"][len(e["xs"]) // 4]
    broken = target.copy()
    broken[t - 6 : t + 1, x - 1 : x + 2] = 190
    fb = fix.features(broken)
    assert fix.upper_gaps(broken, fb)[0] > 0
    _, joined = fix.liner_proposal(broken, fb, target, f)
    assert fix.upper_gaps(joined, fb)[0] == 0
