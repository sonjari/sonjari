"""Regression cases for the jaw target and the dihedral acceptance gate."""

import numpy as np
import pytest
from alture_jarvis.gen3d.char import carve, tools


def jaw():
    y, x = np.mgrid[0:33, -24:25]
    points = np.stack((x, y, 12 - x**2 / 75 - (y - 14) ** 2 / 150), -1).reshape(-1, 3)
    i = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
    faces = np.vstack(
        (np.stack((i, i + 1, i + 50), axis=1), np.stack((i, i + 50, i + 49), axis=1))
    )
    return points, faces


def test_smooth_widening_passes():
    p, f = jaw()
    q = p.copy()
    q[:, 0] *= 1.24
    result = carve.fold_receipt(p, q, f)
    assert result["edges"] > 4000 and result["over_10"] == 0 and result["accepted"]


def test_stair_is_rejected_despite_matching_outline():
    p, f = jaw()
    q = p.copy()
    q[:, 2] += (q[:, 0] > 3) * 2.5
    result = carve.fold_receipt(p, q, f)
    assert result["over_10"] >= 30 and not result["accepted"]


def test_hinge_relaxation_preserves_exterior_and_uv_seams():
    p, f = jaw()
    p = np.vstack((p, p[200]))
    f[f == 200] = np.where(np.arange((f == 200).sum()) % 2, len(p) - 1, 200)
    d = p * 0
    support = (abs(p[:, 0]) < 19) & (p[:, 1] > 2) & (p[:, 1] < 31)
    d[support, 2] = np.where(p[support, 0] > 3, 0.7, -0.3)
    new = carve.relax_folds(p, f, d)
    assert carve.fold_receipt(p, p + d, f)["over_10"] > 30
    assert carve.fold_receipt(p, p + new, f)["accepted"]
    assert np.array_equal(new[~support], d[~support])
    assert np.array_equal(new[200], new[-1])


def profile(widths):
    return dict(
        widths=widths, rows=[4, 20, 32], mouth=0.0, chin=40.0, eye=-64.0, center=0.0
    )


def test_target_drawing_transfers_relative_widths_and_preserves_cheek():
    original = profile([60, 40, 20])
    drawing = profile([72, 50, 32])
    target = carve.jaw_target(original, drawing, profile([80, 62.5, 48]))
    assert target["widths"] == pytest.approx([60, 50, 30])
    x = np.r_[np.asarray(original["widths"]) / 2, 0, 0]
    points = np.column_stack((x, [4, 20, 32, 0, 40], np.full(5, 100)))
    change = carve.jaw_field(points, original, target, front_depth=0)
    assert 2 * (x[:3] + change[:3, 0]) == pytest.approx(target["widths"], rel=0.02)
    assert np.all(change[:, 1:] == 0) and not change[3:].any()


def test_tool_exposes_optional_target_drawing():
    spec = tools.CARVE_TOOL["function"]["parameters"]
    assert (
        "target_image" in spec["properties"] and "target_image" not in spec["required"]
    )


@pytest.mark.parametrize("fault", [None, "fold", "silhouette"])
def test_target_acceptance_checks_saved_mesh(tmp_path, monkeypatch, fault):
    from types import SimpleNamespace
    from PIL import Image
    from alture_jarvis.gen3d.char import carve_stage

    source = tmp_path / "original.glb"
    source.write_bytes(b"original")
    stage = SimpleNamespace(
        slot=tmp_path, options={"target_image": "strong"}, asset=lambda key: source
    )
    observed = profile([36, 24, 12])
    goal = profile([36, 30, 18])
    p, faces = jaw()
    p[:, 2] += 100
    unit = 0.001
    world = p[:, [0, 2, 1]] * [unit, -unit, -unit]
    white = Image.new("RGBA", (64, 64), "white")
    for i in range(3):
        white.save(tmp_path / f"before_head_{i}.png")
    for i in range(2):
        white.save(tmp_path / f"before_{i}.png")
    if fault == "fold":
        # Candidate retains its front projection, but has an artificial depth step.
        def staircase(points, faces, offsets):
            bad = offsets.copy()
            bad[:, 2] += (points[:, 0] > 3) * 2.5
            return bad

        monkeypatch.setattr(carve, "relax_folds", staircase)

    def render(tag, guides, **kw):
        delta = np.load(kw["delta"])
        px = p[:, 0] + delta[:, 0] / unit
        widths = []
        for y, w in zip(observed["rows"], observed["widths"]):
            left = (p[:, 1] == y) & (p[:, 0] == -w / 2)
            right = (p[:, 1] == y) & (p[:, 0] == w / 2)
            widths.append(float(px[right][0] - px[left][0]))
        for i in range(2):
            white.save(tmp_path / f"{tag}_{i}.png")
        for i in range(3):
            im = white.copy()
            if i == 2 and fault == "silhouette":
                im.paste((0, 0, 0, 0), (0, 0, 32, 64))
            im.save(tmp_path / f"{tag}_head_{i}.png")
        kw["output"].write_bytes(b"candidate")
        return [profile(widths), observed]

    result = carve_stage.fit_target_jaw(
        stage,
        None,
        world,
        faces,
        p,
        [observed, observed],
        goal,
        [{"render": {}, "angle": a} for a in (0, -20)],
        render,
        0,
        unit,
        1.0,
    )
    saved = (tmp_path / "carved.glb").read_bytes()
    if fault is None:
        assert result["accepted"] and saved == b"candidate"
        assert result["after"][0]["widths"][1:] == pytest.approx(
            goal["widths"][1:], rel=0.02
        )
    else:
        assert not result["ok"] and not result["accepted"] and saved == b"original"
        assert result["after"][0] == observed


def test_no_target_keeps_legacy_low_widths(tmp_path, monkeypatch):
    from PIL import Image
    from types import SimpleNamespace
    from alture_jarvis.gen3d import glb
    from alture_jarvis.gen3d.char import carve_stage

    image = tmp_path / "ruler.png"
    Image.new("RGB", (320, 320), "white").save(image)
    observations = {
        k: dict(
            center=160,
            eye=60,
            mouth=120,
            chin=180,
            lower=0.5,
            widths=[120, *low],
            rows=[126, 150, 168],
            left=[100, 160 - low[0] / 2, 160 - low[1] / 2],
            right=[220, 160 + low[0] / 2, 160 + low[1] / 2],
        )
        for k, low in (("drawing", (90, 50)), ("render", (70, 36)))
    }
    specs = [
        dict(
            image="front",
            ruler=[160, 0, 320],
            angle=a,
            reference="drawing",
            render="render",
        )
        for a in (0, -20)
    ]
    stage = SimpleNamespace(slot=tmp_path, options={}, asset=lambda k: image)
    monkeypatch.setattr(
        glb, "read_glb", lambda _: SimpleNamespace(bbox=(np.zeros(3), np.ones(3)))
    )
    monkeypatch.setattr(carve, "read_profile", lambda image, guide: observations[guide])

    def baseline_only(name, views, dump, **kw):
        for v in views:
            Image.open(image).save(v["render"])
        # Put the vertex at the chin in the 320-pixel orthographic crop.
        np.savez(
            dump,
            world=[[0.5, 0.25, 0.295 - (180 - 159.5) / 640]],
            edges=np.empty((0, 2), int),
        )

    stage.host = baseline_only
    result = carve_stage.fit_head(stage, {"views": specs})
    assert result["measurement"] == "head_profile" and result["target_met"]
    assert not result["accepted"] and result["after"][0]["widths"] == [120, 70, 36]


def test_jaw_field_spreads_through_inner_face_and_spares_neck():
    observed = profile([60, 40, 20])
    goal = profile([60, 48, 30])
    # Same horizontal positions on the cheek surface, behind the jaw and on the chin line.
    points = np.array([[4, 20, 100], [-4, 20, 100], [20, 20, 22], [20, 60, 100]], float)
    dx = carve.jaw_field(points, observed, goal, front_depth=0)[:, 0]
    assert dx[0] > 0.1 and dx[0] == pytest.approx(-dx[1])
    assert dx[2] == 0 and dx[3] == 0


def test_dump_has_faces_on_the_world_vertex_ruler(tmp_path):
    import os
    from alture_jarvis.gen3d import blender
    from test_gen3d_char_w2_blender import cube

    exe = os.environ.get("CHAR_BLENDER") or blender.find_blender()["exe"]
    if not exe:
        pytest.skip("블렌더 없음")
    model = tmp_path / "cube.gltf"
    cube(model, [0, 0, 0], 1.0)
    dump = tmp_path / "mesh.npz"
    result = blender.run_script(
        "char_carve.py", dict(input=str(model), dump=str(dump), views=[]), exe=exe
    )
    assert result["ok"] and result["rc"] == 0
    with np.load(dump) as mesh:
        p, faces = mesh["world"], mesh["faces"]
        assert faces.shape == (12, 3)
        assert carve.fold_receipt(p, p, faces)["edges"] == 18
