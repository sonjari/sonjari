# SPDX-License-Identifier: GPL-3.0-or-later
"""Serial CPU beauty views and exact point-to-receiving-skin distances."""

import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_common as host


def nearest(path):
    with np.load(path) as data:
        tree = BVHTree.FromPolygons(
            data["xyz"].tolist(), data["triangles"].tolist(), all_triangles=True
        )
        rows = {}
        for name in data.files:
            if name in ("xyz", "triangles"):
                continue
            gap = [tree.find_nearest(p)[3] for p in data[name]]
            valid = np.array([v for v in gap if v is not None]) * 1000
            rows[name] = dict(
                vertices=len(valid),
                min_p95_max_mm=np.quantile(valid, [0, 0.95, 1]).tolist()
                if len(valid)
                else None,
            )
        return rows


def soft_materials(objects, solid, hide_parts):
    """A fixed soft studio response, using mesh normals and the imported base colour."""
    palette = set()
    for obj in objects:
        is_head = obj.name.startswith("Mesh_0") or any(
            slot.material
            and slot.material.name.startswith(("Material_0", "Skin_eye_uv"))
            for slot in obj.material_slots
        )
        obj.hide_render = hide_parts and not is_head
        for slot in obj.material_slots:
            mat = slot.material
            if not mat or mat.name in palette or not mat.node_tree:
                continue
            palette.add(mat.name)
            nodes, links = mat.node_tree.nodes, mat.node_tree.links
            output = next(n for n in nodes if n.type == "OUTPUT_MATERIAL")
            tex = next((n for n in nodes if n.type == "TEX_IMAGE" and n.image), None)
            emit = nodes.new("ShaderNodeEmission")
            if solid or tex is None:
                emit.inputs["Color"].default_value = (0.43, 0.43, 0.43, 1)
                links.new(emit.outputs[0], output.inputs["Surface"])
                continue
            uv = nodes.new("ShaderNodeUVMap")
            uv.uv_map = obj.data.uv_layers[0].name
            links.new(uv.outputs["UV"], tex.inputs["Vector"])
            geom = nodes.new("ShaderNodeNewGeometry")
            scale = nodes.new("ShaderNodeVectorMath")
            scale.operation = "SCALE"
            links.new(tex.outputs["Color"], scale.inputs[0])
            gain = None
            for direction, weight, floor in (
                (Vector((-0.48, -0.7, 0.55)).normalized(), 0.19, 0.77),
                (Vector((0.75, -0.4, 0.22)).normalized(), 0.10, 0.0),
            ):
                dot = nodes.new("ShaderNodeVectorMath")
                dot.operation = "DOT_PRODUCT"
                links.new(geom.outputs["Normal"], dot.inputs[0])
                dot.inputs[1].default_value = direction
                clamp = nodes.new("ShaderNodeMath")
                clamp.operation = "MAXIMUM"
                links.new(dot.outputs["Value"], clamp.inputs[0])
                multiply = nodes.new("ShaderNodeMath")
                multiply.operation = "MULTIPLY_ADD"
                links.new(clamp.outputs[0], multiply.inputs[0])
                multiply.inputs[1].default_value = weight
                multiply.inputs[2].default_value = floor
                if gain is None:
                    gain = multiply.outputs[0]
                else:
                    total = nodes.new("ShaderNodeMath")
                    total.operation = "ADD"
                    links.new(gain, total.inputs[0])
                    links.new(multiply.outputs[0], total.inputs[1])
                    gain = total.outputs[0]
            links.new(gain, scale.inputs["Scale"])
            links.new(scale.outputs[0], emit.inputs["Color"])
            final = emit.outputs[0]
            if not is_head:
                blend = nodes.new("ShaderNodeMixShader")
                links.new(tex.outputs["Alpha"], blend.inputs[0])
                links.new(
                    nodes.new("ShaderNodeBsdfTransparent").outputs[0], blend.inputs[1]
                )
                links.new(final, blend.inputs[2])
                final = blend.outputs[0]
            links.new(final, output.inputs["Surface"])


def stage(job):
    answer = {}
    if job.get("contacts"):
        answer["closest_skin"] = nearest(job["contacts"])
    frames = job.get("frames", [])
    if not frames:
        return answer
    objects = host.load_glb(job["input"])
    soft_materials(objects, job.get("solid", False), job.get("hide_parts", False))
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 2
    sc.cycles.seed = 0
    sc.cycles.use_denoising = False
    sc.cycles.use_adaptive_sampling = False
    sc.render.threads_mode = "FIXED"
    sc.render.threads = 4
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0
    sc.view_settings.gamma = 1
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = True
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    camera = bpy.data.objects.new("angle_camera", bpy.data.cameras.new("angle_camera"))
    sc.collection.objects.link(camera)
    sc.camera = camera
    camera.data.type = "ORTHO"
    camera.data.clip_start = 0.001
    out = Path(job["output"])
    out.mkdir(parents=True, exist_ok=True)
    for frame in frames:
        azimuth, elevation = map(math.radians, (frame["azimuth"], frame["elevation"]))
        direction = Vector(
            (
                math.cos(elevation) * math.sin(azimuth),
                -math.cos(elevation) * math.cos(azimuth),
                math.sin(elevation),
            )
        )
        x, y, z = frame["centre"]
        camera.location = Vector((x, -z, y)) + 3 * direction
        camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
        camera.data.ortho_scale = frame["scale"]
        sc.render.resolution_y, sc.render.resolution_x = frame["shape"]
        sc.render.filepath = str(out / (frame["name"] + ".png"))
        bpy.ops.render.render(write_still=True)
    answer.update(
        backend="Cycles CPU / Standard / fixed soft studio normals", frames=len(frames)
    )
    return answer


host.run(stage)
