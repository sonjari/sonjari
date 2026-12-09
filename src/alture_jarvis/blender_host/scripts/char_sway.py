# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_common as host
import bpy
import numpy as np

from mathutils import Matrix, Quaternion


def endpoints(rig, frame):
    bpy.context.scene.frame_set(frame)
    return np.array([tuple(rig.matrix_world @ rig.pose.bones[f"pony_{i:02}"].tail) for i in range(8)])


def stage(job):
    bpy.ops.wm.open_mainfile(filepath=job["scene"], load_ui=False, use_scripts=False)
    rig = bpy.data.objects["HairRig"]
    scene = bpy.context.scene
    data = np.load(job["animation"])
    scene.frame_start, scene.frame_end = 1, len(data["keys"])
    scene.render.fps = 30
    for obj in scene.objects:
        obj.animation_data_clear()
    previous_root = None
    for idx, (qrow, m) in enumerate(zip(data["keys"], data["motion"]), 1):
        rig.matrix_world = Matrix(m)
        rig.rotation_mode = "QUATERNION"
        root_key = Matrix(m).to_quaternion()
        if previous_root is not None and previous_root.dot(root_key) < 0:
            root_key.negate()
        rig.rotation_quaternion = root_key
        previous_root = root_key
        for prop in ("location", "rotation_quaternion"):
            rig.keyframe_insert(data_path=prop, frame=idx)
        for j, q in enumerate(qrow):
            p = rig.pose.bones[f"pony_{j:02}"]
            basis = p.bone.matrix_local.to_quaternion()
            p.rotation_mode = "QUATERNION"
            p.rotation_quaternion = basis.inverted() @ Quaternion(q) @ basis
            p.keyframe_insert(data_path="rotation_quaternion", frame=idx)
    expected = np.array([endpoints(rig, f) for f in range(1, scene.frame_end + 1)])
    rig.animation_data.action.name = "Character_Sway"
    rig.animation_data.action.use_fake_user = True
    if np.linalg.norm(expected - data["points"][:, 1:], axis=-1).max() > 0.001:
        raise ValueError("적분 끝점과 실제 리그 끝점이 1mm 넘게 다르다")
    scene.frame_set(1)
    host.save(job["output"])
    bpy.ops.export_scene.fbx(
        filepath=job["fbx"],
        object_types={"MESH", "ARMATURE"},
        path_mode="COPY",
        embed_textures=True,
        add_leaf_bones=False,
        bake_anim_use_all_actions=False,
        bake_anim_use_nla_strips=False,
        bake_anim_simplify_factor=0,
        apply_scale_options="FBX_SCALE_ALL",
    )
    if job.get("video"):
        scene.render.engine = "BLENDER_WORKBENCH"
        scene.render.image_settings.media_type = "VIDEO"
        scene.render.image_settings.file_format = "FFMPEG"
        scene.render.ffmpeg.format = "MPEG4"
        scene.render.ffmpeg.codec = "H264"
        scene.render.filepath = job["video"]
        bpy.ops.render.render(animation=True)
        if Path(job["video"]).stat().st_size == 0:
            raise ValueError("빈 영상")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=job["fbx"], anim_offset=0)
    rigs = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    if len(rigs) != 1:
        raise ValueError("FBX 뼈대 수 오류")
    rig = rigs[0]
    action = rig.animation_data.action
    if (
        len(rig.data.bones) != 9
        or len(bpy.data.actions) != 1
        or not np.allclose(rig.scale, [1, 1, 1], atol=1e-5)
    ):
        raise ValueError("FBX 뼈·액션 수 또는 배율 오류")
    start = int(round(action.frame_range[0]))
    if int(round(action.frame_range[1])) - start + 1 != len(expected):
        raise ValueError("FBX 동작 프레임 범위 오류")
    observed = np.array([endpoints(rig, start + i) for i in range(len(expected))])
    error = float(np.linalg.norm(observed - expected, axis=-1).max())
    if error > 0.001:
        raise ValueError(f"FBX 왕복 끝점 {error * 100:.3f}cm, 뼈별 cm {np.round(np.linalg.norm(observed-expected,axis=-1).max(0)*100,4).tolist()}")
    return {"roundtrip_cm": error * 100, "fbx_first_frame": start, "action": action.name}


host.run(stage)
