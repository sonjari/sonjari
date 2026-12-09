from types import SimpleNamespace

import numpy as np
import pytest
from alture_jarvis.gen3d.char import facefinish, faceskin
from alture_jarvis.gen3d.char import faceparts as fp
from PIL import Image


def _painted_pair(pigment, both=True):
    size = 300
    y, x = np.indices((size, size))
    bare = np.full((size, size, 4), [193, 142, 119, 255], np.uint8)
    art = bare.copy()
    for centre in (109, 191) if both else (109,):
        u, v = x - centre, y - 130
        outline = (u / 24) ** 2 + (v / 12) ** 2 < 1
        basin = (u / 21) ** 2 + (v / 9) ** 2 < 1
        iris = (u / 9) ** 2 + (v / 10) ** 2 < 1
        art[outline, :3] = [25, 18, 15]
        art[basin, :3] = [214, 213, 211]
        art[iris & basin, :3] = pigment
        art[(u * u + v * v < 12) & basin, :3] = [17, 12, 10]
    return art, bare


@pytest.mark.parametrize(
    "pigment", [[145, 42, 35], [98, 61, 31], [38, 160, 157], [45, 40, 38]]
)
def test_recovery_uses_lobes_in_the_changed_drawing_for_any_pigment(pigment):
    art, bare = _painted_pair(pigment)
    result = faceskin.recover_pair(art, bare)
    assert result is not None
    for side, x in (("left", 109), ("right", 191)):
        assert result[side + "_iris"][130, x]
        assert result[side + "_white"][130, x - 14]
        assert not result[side + "_iris"][130, x - 14]
    assert all(not mask[50].any() for mask in result.values())


def test_one_eye_or_unchanged_pair_does_not_make_up_a_match():
    art, bare = _painted_pair([133, 32, 25], both=False)
    assert faceskin.recover_pair(art, bare) is None
    assert faceskin.recover_pair(bare, bare) is None


def test_separation_recovers_eyes_when_both_legacy_tracers_decline(monkeypatch):
    art, bare = _painted_pair([133, 32, 25])

    def decline(*args, **kwargs):
        raise ValueError("legacy pigment evidence missing")

    monkeypatch.setattr(fp.fx, "features", decline)
    monkeypatch.setattr(fp, "_component_eyes", lambda *args: None)
    monkeypatch.setattr(faceskin, "validate_eyes", decline)
    recovered, _, _ = fp.separate(art, bare, whole=True, repair_skin=True)
    assert recovered["left_iris"][130, 109] and recovered["right_iris"][130, 191]


class _AfterBuild(Exception):
    pass


def _stage(tmp_path, monkeypatch, options, *, plate_count=2, chain=None):
    chain = {"faceparts_input": "whole_redraw", **(chain or {})}
    path = tmp_path / "image.png"
    Image.new("RGB", (16, 16)).save(path)
    job = SimpleNamespace(
        options=options, data={"chain": chain}, slot=tmp_path, asset=lambda name: path
    )
    monkeypatch.setattr(fp, "read_backprojected_head", lambda x, y: x)
    monkeypatch.setattr(
        fp,
        "build",
        lambda *_a, **_k: {
            "plate_count": plate_count,
            "parts": {k: {"pixels": 1} for k in fp.NAMES},
        },
    )
    calls = []

    def finish(*args, **kwargs):
        calls.append((kwargs["iris_finish"], kwargs["face_normals"]))
        return {}

    monkeypatch.setattr(facefinish, "apply", finish)
    monkeypatch.setattr(
        fp.Image, "open", lambda *args, **kw: (_ for _ in ()).throw(_AfterBuild())
    )
    return job, calls


@pytest.mark.parametrize(
    "options,chain,expected",
    [
        ({}, {}, [(True, False)]),
        ({"face_finish": True}, {}, [(True, False)]),
        ({"face_finish": False}, {"face_finish": True}, []),
        ({"face_finish": False, "face_normals": True}, {}, [(False, True)]),
    ],
)
def test_face_finish_defaults_on_and_respects_explicit_off(
    tmp_path, monkeypatch, options, chain, expected
):
    job, calls = _stage(tmp_path, monkeypatch, options, chain=chain)
    with pytest.raises(_AfterBuild):
        fp.stage(job)
    assert calls == expected


def test_empty_product_stops_before_finish_and_measurement(tmp_path, monkeypatch):
    job, calls = _stage(tmp_path, monkeypatch, {}, plate_count=0)
    with pytest.raises(fp.FaceEvidenceError, match="원본.*민얼굴"):
        fp.stage(job)
    assert not calls


def test_perimeter_counts_visible_arc_and_ignores_hidden_staircase():
    mask = np.zeros((96, 96), bool)
    y, x = np.indices(mask.shape)
    mask = ((x - 48) / 27) ** 2 + ((y - 49) / 30) ** 2 < 1
    blocker = x > 48
    damaged = mask.copy()
    damaged[((x > 72) & (y % 7 == 0))] = False
    r = facefinish.rim_profile(mask, blocker)
    bad = facefinish.rim_profile(damaged)
    good = facefinish.rim_profile(mask)
    assert 0.42 < r["excluded_fraction"] < 0.55
    assert bad["rms"] > good["rms"]
    assert facefinish.rim_profile(damaged, blocker)["rms"] == pytest.approx(
        r["rms"], abs=0.03
    )


def test_perimeter_refinement_improves_sides_and_protects_lower_metric():
    y, x = np.indices((96, 96))
    disk = ((x - 48.0) / 23) ** 2 + ((y - 49.0) / 25) ** 2 < 1
    y, x = np.where(disk)
    base = y * 97 + x
    used, index = np.unique(base[:, None] + [0, 1, 97, 98], return_inverse=True)
    yy, xx = np.divmod(used, 97)
    quads = index.reshape(-1, 4)
    tris = np.vstack((quads[:, [0, 2, 1]], quads[:, [1, 2, 3]]))
    uv = np.column_stack((xx, yy)) / 96.0
    pos = np.column_stack((xx, -yy, np.zeros(len(xx)))) * 0.001
    rgba = np.full((96, 96, 4), 255, np.uint8)
    rgba[~disk, 3] = 0
    result, receipt = facefinish.refine_perimeter(
        pos, tris, uv, rgba, (np.array([0.048, -0.049, 0.0]), 3200.0)
    )
    assert result is not None and receipt["moved"] > 40
    assert receipt["after"]["sides_rms"] < 0.65 * receipt["before"]["sides_rms"]
    assert receipt["lower"][1] <= receipt["lower"][0]
