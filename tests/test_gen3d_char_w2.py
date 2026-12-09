import numpy as np
import pytest


def test_cylinder():
    from alture_jarvis.gen3d.char import hair

    t, z = np.meshgrid(np.arange(40) * 2 * np.pi / 40, np.linspace(0, 0.24, 121))
    points = np.stack((0.012 * np.cos(t), 0.012 * np.sin(t), z), -1).reshape(-1, 3)
    pick = np.ones(len(points), bool)
    pick[::13] = False
    result = hair.centerline(points, pick, [0, 0, -0.10], 0.006)
    assert result["mask"].sum() == pick.sum()
    assert result["length"] == pytest.approx(0.24, abs=0.02)
    assert np.median(result["radius"]) == pytest.approx(0.012, abs=0.002)


def test_strands_and_tie():
    from alture_jarvis.gen3d.char import hair

    curve = np.array([[0, 0, t] for t in np.linspace(0.12, 0.4, 24)])
    mesh = hair.strands(curve, np.full(24, 0.018), 24, np.full((4, 3), 0.5))
    assert len(mesh["faces"]) == 11344
    assert mesh["min_strand_gap_ratio"] >= 0.6
    np.testing.assert_allclose(mesh["weights"].sum(1), 1)
    for f in mesh["faces"]:
        v = mesh["points"][f[f >= 0]]
        assert np.linalg.norm(v - np.roll(v, 1, axis=0), axis=1).min() > 0
    tie = hair.tie(mesh, 0.002, 0.001, 3)
    assert abs(tie["axis"] @ [0, 0, 1]) > np.cos(np.deg2rad(3))
    roots = mesh["points"][mesh["root"]]
    assert np.hypot(roots[:, 0], roots[:, 1]).max() < tie["inner"]
    assert np.linalg.norm(tie["points"], axis=1).min() > 0.10
    assert tie["kill_radius"] <= tie["outer"]


@pytest.mark.parametrize("ratio,passes", [(1.011, True), (1.03, False)])
def test_sphere_gate(ratio, passes):
    from alture_jarvis.gen3d.char import assemble

    if passes:
        assert assemble.validate([0, 0, 0], 1, [0.01, 0, 0], ratio)["radius_error"] < 0.02
    else:
        with pytest.raises(ValueError, match="반경"):
            assemble.validate([0, 0, 0], 1, [0, 0, 0], ratio)


def test_spring_and_keys():
    from alture_jarvis.gen3d.char import sway

    overshoots = []
    for z in (0.35, 0.70):
        x = prev = 0.0
        sample = []
        for _ in range(3000):
            x, prev = sway.step(x, prev, 1.0, 0.15, z), x
            sample.append(x)
        peak = max(sample) - 1
        assert peak == pytest.approx(np.exp(-z * np.pi / np.sqrt(1 - z * z)), rel=0.03)
        overshoots.append(peak)
    assert overshoots[0] > overshoots[1]
    q = sway.continuous([[1, 0, 0, 0], [-1, 0, 0, 0]])
    assert q[0] @ q[1] >= 0


def test_color_roundtrip():
    from alture_jarvis.gen3d.char import color

    source = np.repeat(np.linspace(0.01, 0.96, 200)[:, None], 3, axis=1)
    # Bright highlights retain their original exposure; shadows were darkened.
    dark = source * np.interp(source[:, 0], [0.01, 0.50, 0.96], [0.35, 0.42, 0.96])[:, None]
    dark = np.vstack((dark, source))
    source = np.vstack((source, source))
    labels = np.repeat([0, 1], 200)
    fixed, info = color.correct(dark, labels, dark, labels, source, labels, 1.0)
    assert np.median(color.delta(fixed[:200], source[:200])) < 1
    np.testing.assert_allclose(fixed[200:], source[200:])
    same, _ = color.correct(source, labels, source, labels, source, labels, 1.0)
    assert color.delta(same, source).max() < 0.5
    legacy = dark[:200] * np.median(source[:200], 0) / np.median(dark[:200], 0)
    assert np.mean((legacy > 1).any(axis=1)) > 0.01
    assert info["clipped"] <= 0.01

    # Learn the labels in UV sample space, then apply ONLY the skin correction to this atlas.
    observed = np.array([[[0.45, 0.22, 0.16], [0.79, 0.72, 0.70], [0.11, 0.18, 0.32]]], float)
    labels = np.array([[0, 1, 2]])
    atlas = color.classify_atlas(observed, observed, labels)
    np.testing.assert_array_equal(atlas, labels)
    texture = color.linear(observed)
    target = texture.copy()
    target[:, 0] *= 1.4
    fixed, _ = color.correct(texture, atlas, texture, labels, target, labels)
    np.testing.assert_allclose(fixed[:, 1:], texture[:, 1:])
    assert color.delta(fixed[:, 0], target[:, 0]).max() < 1


def test_faceratio():
    from alture_jarvis.gen3d.char import faceratio

    left, right = np.array([30, 30, 50, 42]), np.array([70, 30, 90, 42])

    def read(shift=0, covered=False):
        return faceratio.measure(
            [left - [shift, 0, shift, 0], right + [shift, 0, shift, 0]],
            [left, right],
            (20, 100),
            400,
            occluded=covered,
        )

    for shift in (0, 1, 2):
        assert faceratio.compare(read(), read(shift))["eye_centers"] == pytest.approx(5 * shift)
    assert read(covered=True)["status"] == "못 잼"
    hair = np.zeros((100, 120), bool)
    hair[25:50, 37:43] = True
    assert (
        faceratio.measure([left, right], [left, right], None, 400, hair_mask=hair)["status"] == "못 잼"
    )
    assert faceratio.measure(None, None, None, 400)["status"] == "못 잼"


def test_rest_jump_and_final_settling():
    from alture_jarvis.gen3d.char import sway

    bones = np.column_stack((np.zeros(9), np.full(9, 0.07), np.linspace(0.05, -0.3, 9)))
    for preset in "ABC":
        result = sway.simulate(
            bones, sway.turn(pivot=(0.01, 0.02, 0)), np.empty((0, 2)), np.zeros(3), 0.05, preset
        )
        assert result["qa"]["initial_deg"] <= 1
        assert result["qa"]["jumps"] == 0
        assert result["qa"]["min_dot"] >= 0
        assert np.allclose(result["points"][:21], bones)
    sample = np.zeros((8, 2, 3))
    sample[[2, 4], -1, 0] = 0.012
    assert sway.metrics(sample, np.zeros_like(sample), 1, 0.054)["settle_frames"] == 4


def test_decal_support_and_world_units():
    from PIL import Image
    from alture_jarvis.gen3d.char import assemble

    a = np.full((70, 70, 3), 175, np.uint8)
    b = a.copy()
    b[18:33, 10:20] = 100
    b[50:65, 20:55] = 80
    b[28, 40:48] = 20
    gate = np.zeros((70, 70), bool)
    gate[27:30, 38:49] = True
    result, receipt = assemble.face_band(Image.fromarray(a), Image.fromarray(b), [(8, 10, 60, 39)], gate)
    alpha = np.asarray(result)[..., 3]
    assert receipt["outside_changed"] == 15 * 35
    assert not alpha[~gate].any()
    assert alpha[28, 43] > 35
    for key, v in assemble.lengths(0.054, 0.21).items():
        assert assemble.lengths(0.108, 0.42)[key] == pytest.approx(2 * v)


def test_stage_registration_and_missing_blender(monkeypatch, tmp_path):
    from alture_jarvis.gen3d.char import ledger, pipeline, tools

    assert {t["function"]["name"] for t in tools.STAGE_TOOLS} == {
        "char_assemble",
        "char_hair",
        "char_sway",
        "char_color",
    }
    monkeypatch.setattr(pipeline.blender, "find_blender", lambda: {"found": False})
    result = pipeline.execute(tmp_path, "hair", {})
    assert not result["ok"] and "gen_3d_blender" in result["error"]
    ledger.from_folder(tmp_path, {})
    monkeypatch.setattr(pipeline.Stage, "hair", lambda self: {"faces": 10})
    first = pipeline.execute(tmp_path, "hair", {"who": "담당", "why": "두 번째 다발"}, exe="dummy")
    other = pipeline.execute(tmp_path, "hair", {}, exe="dummy")
    assert first["ok"] and first["folder"] != other["folder"]
    assert ledger.read(tmp_path)["touches"][0]["what"] == "hair_v1"


def test_coplanar_and_degenerate_faces():
    from alture_jarvis.gen3d.char import hair

    square = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float)
    faces = np.array([[0, 1, 2, 3], [4, 5, 6, 7]])
    assert hair.check_surface(np.vstack((square, square + [1, 0, 0])), faces, 1e-7)["zero_edges"] == 0
    with pytest.raises(ValueError, match="겹침"):
        hair.check_surface(np.vstack((square, square + [0.3, 0, 0])), faces, 1e-7)
    with pytest.raises(ValueError, match="모서리"):
        hair.check_surface(square, np.array([[0, 1, 2, 2]]), 1e-7)


def test_diagonal_voxels_and_detected_band():
    from PIL import Image
    from alture_jarvis.gen3d.char import hair

    i = np.arange(120)[:, None]
    points = np.tile(i, (1, 3)) * 0.006 + 0.001
    result = hair.centerline(points, np.ones(120, bool), [0, 0, 0])
    assert result["mask"].all()
    img = Image.new("RGB", (16, 16), (100, 35, 12))
    w, c = hair.band_sample(img, [(3, 2), (3, 6)], 0.002)
    assert w == pytest.approx(0.008) and c[0] > c[1] > c[2]
