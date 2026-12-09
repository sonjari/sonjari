# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless character job I/O, world-space geometry and small Workbench inspections."""

import json
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree


class PositionMask:
    def __init__(self, points, tolerance):
        self.points = np.unique(points, axis=0)
        self.covered = np.zeros(len(self.points), bool)
        self.tolerance = tolerance
        self.tree = KDTree(max(1, len(self.points)))
        for i, p in enumerate(self.points):
            self.tree.insert(p, i)
        self.tree.balance()

    def match(self, vertices):
        indices = []
        if len(self.points):
            for i, point in enumerate(vertices):
                hits = self.tree.find_range(point, self.tolerance)
                if hits:
                    indices.append(i)
                    for _, index, _ in hits:
                        self.covered[index] = True
        return indices

    def verify(self):
        if not self.covered.all():
            raise ValueError(f"위치 마스크 불일치 {np.count_nonzero(~self.covered)}점")


def run(stage):
    job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text("utf8"))
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        result = {"ok": True, **stage(job)}
    except Exception as exc:
        traceback.print_exc()
        result = {"ok": False, "error": str(exc)}
    Path(job["result"]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    if not result["ok"]:
        raise SystemExit(1)


def load_glb(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    meshes = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    if not meshes:
        raise ValueError("메쉬가 없는 GLB")
    return meshes


def world(obj):
    points = np.empty(3 * len(obj.data.vertices), np.float32)
    obj.data.vertices.foreach_get("co", points)
    matrix = np.array(obj.matrix_world)
    return points.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]


def tree(obj):
    return BVHTree.FromPolygons(world(obj).tolist(), [p.vertices[:] for p in obj.data.polygons])


def mesh(name, vertices, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    return obj


def save(path):
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


def camera(target, span, angle=0):
    from math import radians, sin, cos

    scene = bpy.context.scene
    if scene.camera is None:
        bpy.ops.object.camera_add()
        scene.camera = bpy.context.object
    cam = scene.camera
    offset = Vector((sin(radians(angle)), -cos(radians(angle)), 0)) * span * 3
    cam.location = Vector(target) + offset
    cam.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = span
    cam.data.clip_start = span * 0.001
    cam.data.clip_end = span * 10
    return cam


def preview(path, target, span, *, angle=0, mode="TEXTURE", light="FLAT", size=(320, 320)):
    scene = bpy.context.scene
    camera(target, span, angle)
    scene.render.engine = "BLENDER_WORKBENCH"
    shading = scene.display.shading
    shading.light, shading.color_type = light, mode
    shading.show_shadows = shading.show_cavity = shading.show_specular_highlight = False
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.exposure, scene.view_settings.gamma = 0, 1
    scene.render.film_transparent = True
    scene.render.resolution_x, scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def image_node(mat):
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    node = bsdf.inputs["Base Color"].links[0].from_node
    if node.type != "TEX_IMAGE" or not node.image:
        raise ValueError("색 텍스처 연결을 찾지 못했다")
    mat.node_tree.nodes.active = node
    return node
