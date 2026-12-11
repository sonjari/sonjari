"""Small real Workbench/FBX fixtures with a known collar, cap and sloping face."""

import base64
import json
import os
from pathlib import Path
import numpy as np
import pytest
from alture_jarvis.gen3d import blender
from alture_jarvis.gen3d.char import hair, sway


def cube(path, center, size, shear=0.0):
    # Cube in Blender world coordinates. glTF uses a Y-up frame.
    v = (
        np.array(
            [
                [-1, -1, -1],
                [1, -1, -1],
                [1, 1, -1],
                [-1, 1, -1],
                [-1, -1, 1],
                [1, -1, 1],
                [1, 1, 1],
                [-1, 1, 1],
            ],
            float,
        )
        * size
        + center
    )
    v[:, 1] += shear * v[:, 0]
    pos = np.stack((v[:, 0], v[:, 2], -v[:, 1]), axis=1).astype("<f4")
    idx = np.array(
        [
            [0, 2, 1],
            [0, 3, 2],
            [4, 5, 6],
            [4, 6, 7],
            [0, 1, 5],
            [0, 5, 4],
            [1, 2, 6],
            [1, 6, 5],
            [2, 3, 7],
            [2, 7, 6],
            [3, 0, 4],
            [3, 4, 7],
        ],
        "<u2",
    )
    raw = pos.tobytes() + idx.tobytes()
    data = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [
            {
                "byteLength": len(raw),
                "uri": "data:application/octet-stream;base64," + base64.b64encode(raw).decode(),
            }
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": pos.nbytes},
            {"buffer": 0, "byteOffset": pos.nbytes, "byteLength": idx.nbytes},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 8,
                "type": "VEC3",
                "min": pos.min(0).tolist(),
                "max": pos.max(0).tolist(),
            },
            {"bufferView": 1, "componentType": 5123, "count": idx.size, "type": "SCALAR"},
        ],
    }
    path.write_text(json.dumps(data), "utf8")


def test_workbench_rig_fbx(tmp_path, monkeypatch):
    exe = os.environ.get("CHAR_BLENDER") or blender.find_blender()["exe"]
    if not exe or not Path(exe).is_file():
        pytest.skip("Workbench/FBX 실행 파일 없음")

    def run(name, **job):
        return blender.run_script(
            "char_" + name + ".py",
            {k: str(v) if isinstance(v, Path) else v for k, v in job.items()},
            exe=exe,
        )

    cube(tmp_path / "cap.gltf", [0, 0, 0], 0.05)
    cube(tmp_path / "body.gltf", [0, 0, -0.095], [0.075, 0.075, 0.065])
    np.save(tmp_path / "remove.npy", np.empty((0, 3)))
    join = run(
        "assemble",
        head=tmp_path / "cap.gltf",
        body=tmp_path / "body.gltf",
        remove=tmp_path / "remove.npy",
        head_bounds=[[-0.05] * 3, [0.05] * 3],
        face_bounds=[-0.045, 0.045, -0.025, 0.045],
        scale=1.0,
        translation=[0, 0, 0],
        grids=[],
        front=-1,
        clearance=0.001,
        target=[0, 0, 0],
        span=0.4,
        output=tmp_path / "joined.blend",
        preview=tmp_path / "front.png",
        inspection=tmp_path / "objects.png",
    )
    assert join["ok"], join
    assert join["inside"] == join["front_hits"] == 0
    curve = np.array([[0, 0.06, z] for z in np.linspace(0.04, -0.18, 24)])
    bundle = hair.strands(curve, np.full(24, 0.005), 12, np.ones((4, 3)) * 0.6)
    tie = hair.tie(bundle, 0.001, 0.0001)
    geom = dict(
        **bundle,
        ring=tie["points"],
        ring_faces=tie["faces"],
        tie_color=[0.5, 0.1, 0.2],
        kill_radius=tie["kill_radius"],
        band_width=tie["pitch"] * 2 + 0.001,
        knot=np.empty((0, 3)),
        r=0.05,
    )

    def rig(geom):
        np.savez(tmp_path / "strand.npz", **geom)
        return run(
            "hair",
            scene=tmp_path / "joined.blend",
            geometry=tmp_path / "strand.npz",
            output=tmp_path / "hair.blend",
            preview=tmp_path / "hair.png",
        )

    embedded = {**geom, "ring": geom["ring"] - [0, 0.035, 0]}
    rejected = rig(embedded)
    assert not rejected["ok"] and "덮개" in rejected["error"], rejected
    ok = rig(geom)
    assert ok["ok"], ok
    sim = sway.simulate(
        bundle["bones"], sway.turn(pivot=[0.01, 0, 0]), np.empty((0, 2)), np.zeros(3), 0.05
    )
    assert sim["qa"]["initial_deg"] <= 1 and sim["qa"]["jumps"] == 0
    np.savez(tmp_path / "keys.npz", **{k: sim[k] for k in ("keys", "points", "motion")})
    baked = run(
        "sway",
        scene=tmp_path / "hair.blend",
        animation=tmp_path / "keys.npz",
        output=tmp_path / "sway.blend",
        fbx=tmp_path / "sway.fbx",
    )
    assert baked["ok"], baked
    assert baked["roundtrip_cm"] <= 0.1
    # Change the exporter in an isolated script directory and exercise the same importer QA.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("char_common.py", "char_sway.py"):
        source = (blender.SCRIPTS / name).read_text("utf8")
        (scripts / name).write_text(
            source.replace("add_leaf_bones=False", "add_leaf_bones=True"), "utf8"
        )
    monkeypatch.setattr(blender, "SCRIPTS", scripts)
    wrong = run(
        "sway",
        scene=tmp_path / "hair.blend",
        animation=tmp_path / "keys.npz",
        output=tmp_path / "leaf.blend",
        fbx=tmp_path / "leaf.fbx",
    )
    assert not wrong["ok"] and "FBX" in wrong["error"], wrong


def test_first_surface_and_scaled_decal(tmp_path, monkeypatch):
    from PIL import Image

    exe = os.environ.get("CHAR_BLENDER") or blender.find_blender()["exe"]
    if not exe or not Path(exe).is_file():
        pytest.skip("Workbench 실행 파일 없음")
    cube(tmp_path / "nose.gltf", [0, 0, 0], 0.05, shear=1.0)
    Image.new("RGBA", (8, 8), (60, 120, 80, 255)).save(tmp_path / "decal.png")

    def run(scale):
        points = np.array([[-0.04, -0.01], [-0.04, 0.01], [0.04, 0.01], [0.04, -0.01]]) * scale
        np.savez(
            tmp_path / "grid.npz", xz=points, faces=[[0, 1, 2, 3]], uv=[[0, 0], [0, 1], [1, 1], [1, 0]]
        )
        job = dict(
            head=str(tmp_path / "nose.gltf"),
            grids=[str(tmp_path / "grid.npz")],
            decal=str(tmp_path / "decal.png"),
            scale=scale,
            translation=[0, 0, 0],
            gap=0.001 * scale,
            clearance=0.001 * scale,
            target=[0, 0, 0],
            front=-scale,
            span=scale * 0.15,
            output=str(tmp_path / "head.blend"),
            preview=str(tmp_path / "head.png"),
            inspection=str(tmp_path / "objects.png"),
        )
        return blender.run_script("char_assemble.py", job, exe=exe)

    for scale in (1, 10):
        result = run(scale)
        assert result["ok"], result
        qa = result["decal_qa"][0]
        assert qa["behind_first_surface"] == 0
        np.testing.assert_allclose(qa["first_surface_gap_range"], 0.001 * scale, rtol=0.001)
        assert qa["depth_step_ratio"] == pytest.approx(1, abs=0.001)
    # Restore the failed single-depth construction in a temporary host; the near cheek is missed.
    scripts = tmp_path / "old_host"
    scripts.mkdir()
    for name in ("char_assemble.py", "char_common.py"):
        s = (blender.SCRIPTS / name).read_text("utf8")
        if name == "char_assemble.py":
            old = 't.ray_cast((x, job["front"], z), (0, 1, 0))[0]'
            assert old in s
            s = s.replace(old, "t.ray_cast((x, -0.055, z), (0, 1, 0))[0]", 1)
        (scripts / name).write_text(s, "utf8")
    monkeypatch.setattr(blender, "SCRIPTS", scripts)
    bad = run(1)
    assert not bad["ok"] and "첫 표면" in bad["error"], bad
