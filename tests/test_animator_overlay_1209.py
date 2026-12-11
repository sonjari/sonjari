"""영상 비교 눈금을 정답에 가까운 표본과 일부러 틀린 표본에 대 본다."""
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from alture_jarvis.animator import blender_bridge as bb, overlay_eval as ov, pose_onnx, refpose
from alture_jarvis.animator_tools import AnimatorTools


def _pose(n=6):
    body = {0:(.12,0,1.75), 3:(-.08,0,1.7), 4:(.08,0,1.7), 5:(.27,0,1.5), 6:(-.27,0,1.5),
            7:(.53,0,1.35), 8:(-.4,0,1.17), 9:(.8,0,1.3), 10:(-.59,0,1.02),
            11:(.15,0,1.), 12:(-.15,0,1.), 13:(.15,0,.55), 14:(-.22,0,.56),
            15:(.15,0,.11), 16:(-.1,0,.13), 17:(.28,0,.04), 20:(-.19,0,.04),
            91:(.8,0,1.3), 100:(.91,0,1.32), 112:(-.59,0,1.02), 121:(-.70,0,.97)}
    pose = np.full((n, 133, 3), np.nan)
    for idx, value in body.items():
        pose[:, idx] = value
    xy = pose @ ov.FRONT[:2].T * 100 + [160, 250]
    return pose, xy, np.isfinite(xy).all(axis=-1).astype(float)


def test_flat_reference_is_zero_but_a_quarter_turn_localizes_to_one_forearm():
    pose, xy, score = _pose()
    good = ov.measure(pose, xy, score)
    assert good["summary"]["direction_deg"]["p90"] < 1e-4
    assert good["summary"]["bend_deg"]["p90"] < 1e-4
    arm = pose[:, 9] - pose[:, 7]
    shift = arm[:, [2,1,0]] * [-1,1,1] - arm
    bad = pose.copy()
    bad[:, [9, 91, 100]] += shift[:, None, :]
    got = ov.measure(bad, xy, score)
    for name, angles in got["direction_deg"].items():
        np.testing.assert_allclose(angles, 90 if name == "왼아래팔" else 0, atol=1e-4)
    np.testing.assert_allclose(got["bends"]["오른팔꿈치"]["error"], 0, atol=1e-4)
    assert min(got["bends"]["왼팔꿈치"]["error"]) > 60


def test_knee_overbend_is_detected_and_cropped_landmarks_are_excluded():
    pose, xy, score = _pose()
    pose[:, 15] = [.5, 0, .52]
    score[-1, 15] = .1
    got = ov.measure(pose, xy, score)
    error = got["bends"]["왼무릎"]["error"]
    assert np.all(error[:-1] > 80) and np.isnan(error[-1])
    assert np.max(got["bends"]["오른무릎"]["error"]) < 1e-4
    assert np.isnan(got["direction_deg"]["왼발"][-1])


def test_flip_needs_adjacent_frames_and_clear_depth_on_both_ends():
    pose, xy, score = _pose()
    pose[:, 9, 1] = [-1., 1., .01, -1., 1., 1.]
    out = ov.measure(pose, xy, score, frames=[1, 2, 3, 4, 6, 7])
    assert out["summary"]["depth_flips"]["total"] == 1
    assert out["depth_flips"]["왼아래팔"].tolist() == [False, True, False, False, False, False]


def test_head_bias_has_the_sign_of_the_downward_error():
    pose, xy, score = _pose()
    pose[:, 0, 2] -= .13
    result = ov.measure(pose, xy, score)
    assert result["summary"]["head_pitch_deg"]["mean"] < -50
    assert np.max(result["direction_deg"]["몸통"]) < 1e-4


def test_weighted_camera_recovers_rotation_and_uses_neighbors_for_missing_torso():
    pose, _, score = _pose()
    pose[:, 5, 1] = .2
    pose[:, 12, 1] = -.11
    r = cv2.Rodrigues(np.array([.1, -.2, .24]))[0] @ ov.FRONT
    xy = pose @ r[:2].T * 160 + [220, 350]
    quiet = ov.measure(pose, xy, score)
    assert quiet["summary"]["direction_deg"]["p90"] < 2
    score[2, list(ov.ANCHORS)] = .02
    xy[2, list(ov.ANCHORS)] += 500
    result = ov.measure(pose, xy, score)
    assert result["summary"]["camera_frames"] == 5
    np.testing.assert_allclose(result["projected"][2, 9], quiet["projected"][2, 9], atol=.05)
    assert np.allclose(np.linalg.det(result["cameras"][0]), 1.)


def test_capture_undoes_the_crop_and_keeps_reference_time(monkeypatch, tmp_path):
    monkeypatch.setattr(pose_onnx, "Detector", lambda path: lambda image: np.array([[100, 50, 300, 250]]))
    img = np.zeros((300, 400, 3), np.uint8)
    monkeypatch.setattr(refpose, "iter_frames", lambda *args: iter([(0, .5, img), (1, .5333, img)]))
    legacy = [{"sec": s, "joints": [[144, 23, -192]]*133, "score": [.9]*133} for s in (.5, .5333)]
    reference = ov.capture_reference(tmp_path/"clip.mp4", {"det": None}, .5, .5333, start=12, fps=30, markers=[], legacy=legacy)
    assert [r["frame"] for r in reference["frames"]] == [12, 13]
    assert reference["frames"][0]["xy"] == [[200., 150.]]*133
    assert reference["frames"][0]["score"] == [.9]*133


def test_tool_reuses_reference_and_writes_overlay_without_changing_blend(monkeypatch, tmp_path):
    pose, xy, score = _pose(2)
    ref = {"schema": "overlay_pixels_v1", "start": 1, "fps": 30, "start_sec": 0., "end_sec": 1/30,
           "source": str(tmp_path/"clip.mp4"), "markers": [[1, "1"]],
           "frames": [{"frame": i+1, "sec": i/30, "xy": ov._json_array(xy[i]), "score": score[i].tolist()} for i in range(2)]}
    reference, blend = tmp_path/"ref.json", tmp_path/"scene.blend"
    reference.write_text(json.dumps(ref), encoding="utf-8")
    blend.write_bytes(b"original")

    def run(src, script, args, folder):
        assert src == blend and script == bb.OVERLAY_PY
        from pathlib import Path

        Path(args["out"]).write_text(json.dumps({"frames": [{"frame": i+1, "world": ov._json_array(pose[i])} for i in range(2)],
                                                 "markers": []}), encoding="utf-8")
        return {"armature": "test"}

    image = np.zeros((300, 400, 3), np.uint8)
    monkeypatch.setattr(bb, "run", run)
    monkeypatch.setattr(refpose, "iter_frames", lambda *args: iter([(0, 0., image)]))
    tools = AnimatorTools(SimpleNamespace(output_dir=tmp_path), SimpleNamespace(is_enabled=lambda _: True))
    got = tools.overlay_check({"blend": str(blend), "dense": str(reference)})
    assert got["summary"]["direction_deg"]["p90"] < 1e-4 and got["missing_markers"] == []
    assert cv2.imread(got["overlays"][0]["path"]).max() > 100
    assert len(got["overlays"]) == 1 and image.max() == 0 and blend.read_bytes() == b"original"


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC에 블렌더가 있을 때만")
def test_blender_reads_coco_points_in_world_without_saving(tmp_path):
    from test_animator_rigs_1209 import _BUILD, _MIXAMO, _SKEL, _blender

    blend, out = tmp_path/"rig.blend", tmp_path/"world.json"
    _blender(_BUILD, {"kind": "x_biped", "skel": _SKEL, "mixamo": _MIXAMO, "out": str(blend)}, tmp_path/"build")
    before = blend.read_bytes()
    bb.run(blend, bb.OVERLAY_PY, {"frames": [1, 2], "candidates": bb.bone_candidates(), "out": str(out)}, tmp_path/"read")
    rows = json.loads(out.read_bytes())["frames"]
    assert [row["frame"] for row in rows] == [1, 2] and rows[0]["world"] == rows[1]["world"]
    points = rows[0]["world"]
    assert len(points) == 133 and points[90] == [None]*3
    np.testing.assert_allclose(points[5], [.18, 0, 1.5], atol=1e-6)
    np.testing.assert_allclose(points[15], [.1, 0, .1], atol=1e-6)
    assert points[0][1] < min(points[3][1], points[4][1])
    assert points[100][0] > points[91][0] and points[17][1] < points[15][1]
    assert blend.read_bytes() == before
