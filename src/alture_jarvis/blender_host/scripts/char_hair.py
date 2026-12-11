# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_common as host
import bpy
import numpy as np

import bmesh
from mathutils import Vector, Quaternion
from mathutils.bvhtree import BVHTree


def stage(job):
    bpy.ops.wm.open_mainfile(filepath=job["scene"], load_ui=False, use_scripts=False)
    data = np.load(job["geometry"])
    heads = [o for o in bpy.context.scene.objects if o.type == "MESH" and o.name.startswith("Head_")]
    if not heads:
        raise ValueError("맞붙인 머리 덮개가 없다")
    if any(o.type == "ARMATURE" for o in bpy.context.scene.objects):
        raise ValueError("이 조립 단계의 입력은 리깅 전 캐릭터다. 기존 뼈대가 있다")
    bones = data["bones"]
    axis = data["axis"]
    ring = data["ring"]
    caps = []
    mask = host.PositionMask(data["knot"], float(data["r"]) / 5400)
    for obj in heads:
        # Remove only the old knot within the ring footprint; never use glTF vertex IDs.
        kill = mask.match(host.world(obj))
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.verts[int(i)] for i in kill], context="VERTS")
        bm.to_mesh(obj.data)
        bm.free()
        caps.append(host.tree(obj))
    mask.verify()
    for candidate,ring in enumerate(np.load(job["candidates"]) if "candidates" in job else [ring]):
        ring_tree = BVHTree.FromPolygons(ring.tolist(), data["ring_faces"].tolist())
        if any(cap.overlap(ring_tree) for cap in caps):
            continue
        buried = False
        for cap in caps:
            for p in ring:
                near,normal,_,_ = cap.find_nearest(p)
                if near is not None and (Vector(p)-near).dot(normal)<0:
                    buried=True
                    break
            if buried:
                break
        if not buried:
            break
    else:
        raise ValueError("묶음 끈의 모든 자리에서 실제 덮개와 교차하거나 안에 묻혔다")
    rigdata = bpy.data.armatures.new("Hair")
    rig = bpy.data.objects.new("HairRig", rigdata)
    bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    parent = rigdata.edit_bones.new("Head")
    parent.head = bones[0] - axis * (float(data["r"]) * 0.37)
    parent.tail = bones[0]
    for i, (a, b) in enumerate(zip(bones, bones[1:])):
        bone = rigdata.edit_bones.new(f"pony_{i:02}")
        bone.head, bone.tail = a, b
        bone.parent, bone.use_connect = parent, i > 0
        bone.align_roll(Vector(data["roll"][i]))
        parent = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    obj = host.mesh("Strands", data["points"].tolist(), [f[f >= 0].tolist() for f in data["faces"]])
    attr = obj.data.color_attributes.new(name="Hair", type="FLOAT_COLOR", domain="POINT")
    attr.data.foreach_set(
        "color", np.c_[data["colors"], np.ones(len(data["colors"]))].astype("f").ravel()
    )
    mat = bpy.data.materials.new("Hair")
    mat.diffuse_color = (*np.mean(data["colors"],axis=0),1)
    mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeVertexColor")
    node.layer_name = "Hair"
    mat.node_tree.links.new(
        node.outputs["Color"], mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"]
    )
    obj.data.materials.append(mat)
    obj.parent = rig
    modifier = obj.modifiers.new("Hair", "ARMATURE")
    modifier.object = rig
    for i, col in enumerate(data["weights"].T):
        group = obj.vertex_groups.new(name=f"pony_{i:02}")
        for idx in np.flatnonzero(col):
            group.add([int(idx)], float(col[idx]), "REPLACE")
    tie = host.mesh("Tie", ring.tolist(), data["ring_faces"].tolist())
    material = bpy.data.materials.new("Tie")
    material.diffuse_color = (*data["tie_color"], 1)
    tie.data.materials.append(material)
    for child in list(bpy.context.scene.objects):
        if child.type == "MESH" and child != obj:
            matrix = child.matrix_world.copy()
            child.parent = rig
            if child.name.startswith("Body_"):
                child.parent_type = "OBJECT"
            else:
                child.parent_type = "BONE"
                child.parent_bone = "Head"
            child.matrix_world = matrix
    rings = data["pose_rings"]

    def areas():
        bpy.context.view_layer.update()
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        ring = host.world(evaluated)[rings]
        delta = ring - ring.mean(axis=1, keepdims=True)
        return np.linalg.norm(np.cross(delta, np.roll(delta, 1, axis=1)).sum(1), axis=1)

    neutral = areas()
    if np.any(neutral <= 1e-12):
        raise ValueError("묶음 자세의 단면 넓이가 0")
    ratios = []
    for i in range(8):
        pose = rig.pose.bones[f"pony_{i:02}"]
        pose.rotation_mode = "QUATERNION"
        for direction in ((1, 0, 0), (0, 0, 1)):
            pose.rotation_quaternion = Quaternion(direction, np.deg2rad(30))
            ratios.append(float((areas() / neutral).min()))
        pose.rotation_quaternion = Quaternion()
    bpy.context.view_layer.update()
    if min(ratios) < 0.7:
        raise ValueError(f"30도 꺾기 단면 면적비 {min(ratios):.3f} < 0.7")
    center = (data["points"].max(0) + data["points"].min(0)) / 2
    host.preview(
        job["preview"],
        center,
        float(np.ptp(data["points"], axis=0).max()) * 1.15,
        angle=140,
        mode="TEXTURE",
        light="STUDIO",
    )
    host.save(job["output"])
    return {"faces": len(obj.data.polygons), "ring_intersections": 0, "ring_candidate":int(candidate), "min_bend_area_ratio": min(ratios)}


host.run(stage)
