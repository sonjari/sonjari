# SPDX-License-Identifier: GPL-3.0-or-later
"""Reimport the published GLB, render its colours and an independent ownership pass."""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_common as host


def linear(c):
    v = c / 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def stage(job):
    objects = host.load_glb(job["input"])
    out = Path(job["output"])
    colors = job["colors"]
    head = [o for o in objects if o.name not in colors]
    if not head:
        raise ValueError("피부 메쉬 없음")
    # Measure albedo without lighting; keep the original PBR material in the GLB.
    for mat in {
        slot.material for obj in head for slot in obj.material_slots if slot.material
    }:
        nt = mat.node_tree
        if not nt:
            continue
        pbr = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if pbr is None:
            continue
        base = pbr.inputs["Base Color"]
        emission = nt.nodes.new("ShaderNodeEmission")
        if base.is_linked:
            nt.links.new(base.links[0].from_socket, emission.inputs[0])
        else:
            emission.inputs[0].default_value = base.default_value
        output = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        nt.links.new(emission.outputs[0], output.inputs["Surface"])
    bounds = [o.matrix_world @ Vector(p) for o in head for p in o.bound_box]
    low = Vector(map(min, zip(*bounds)))
    high = Vector(map(max, zip(*bounds)))
    center = (low + high) / 2
    span = max(high - low)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 8
    sc.cycles.seed = 0
    sc.cycles.use_denoising = False
    sc.render.threads_mode = "FIXED"
    sc.render.threads = 4
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.exposure = 0
    sc.view_settings.gamma = 1
    sc.render.film_transparent = True
    sc.render.resolution_x = sc.render.resolution_y = job["size"]
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    cam = bpy.data.objects.new("pixal_camera", bpy.data.cameras.new("pixal_camera"))
    sc.collection.objects.link(cam)
    sc.camera = cam

    def perspective():
        theta = math.radians(job["reference_fov"])
        cam.data.type = "PERSP"
        cam.data.sensor_fit = "HORIZONTAL"
        cam.data.sensor_width = 32
        cam.data.lens = 16 / math.tan(theta / 2)
        cam.data.clip_start = 0.001
        cam.location = (0, -0.5 / math.tan(theta / 2), 0)
        cam.rotation_euler = (math.pi / 2, 0, 0)

    def render(name):
        sc.render.filepath = str(out / name)
        bpy.ops.render.render(write_still=True)

    if job.get("comparison_only"):
        for layer in job.get("layers", ["parts", "skin"]):
            for obj in objects:
                obj.hide_render = layer == "skin" and obj not in head
            perspective()
            render(layer + "_front.png")
            if job.get("front_only"):
                continue
            sc.camera.data.type = "ORTHO"
            cam.data.ortho_scale = span * 1.1
            for angle in (40, 320):
                r = math.radians(angle)
                cam.location = center + Vector(
                    (3 * span * math.sin(r), -3 * span * math.cos(r), 0)
                )
                cam.rotation_euler = (
                    (center - cam.location).to_track_quat("-Z", "Y").to_euler()
                )
                render(layer + "_%03d.png" % angle)
        return {"backend": "CYCLES_CPU", "size": job["size"]}

    perspective()
    render("pixal.png")
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = span * 1.1
    for angle in (0, 40, 320):
        r = math.radians(angle)
        cam.location = center + Vector(
            (3 * span * math.sin(r), -3 * span * math.cos(r), 0)
        )
        cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
        render("ortho_%03d.png" % angle)
    # Derive IDs from the imported objects and their actual alpha textures.
    # Sclera's diagnostic ID texture uses the very same UVs as the head.
    atlas = bpy.data.images.load(str(out / "skin_ids.png"))
    island_path=out / "skin_island_ids.png"
    island=bpy.data.images.load(str(island_path)) if island_path.exists() else None
    bindings = []
    for obj in objects:
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None:
                continue
            nt = mat.node_tree
            if nt is None:
                continue
            output = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
            ink = nt.nodes.new("ShaderNodeEmission")
            if obj.name in colors:
                ink.inputs[0].default_value = (
                    *[linear(c) for c in colors[obj.name]],
                    1,
                )
                tex = next(n for n in nt.nodes if n.type == "TEX_IMAGE" and n.image)
                mix = nt.nodes.new("ShaderNodeMixShader")
                nt.links.new(tex.outputs["Alpha"], mix.inputs[0])
                nt.links.new(
                    nt.nodes.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1]
                )
                nt.links.new(ink.outputs[0], mix.inputs[2])
                shader = mix.outputs[0]
            else:
                tex = nt.nodes.new("ShaderNodeTexImage")
                is_patch=island is not None and mat.name.split(".")[0]=="Skin_eye_uv"
                tex.image = island if is_patch else atlas
                if is_patch:
                    base=next(n for n in nt.nodes if n.type=="TEX_IMAGE" and n.image
                              and n.image.name.startswith("Skin_eye_colour"))
                    if base.inputs["Vector"].is_linked:
                        nt.links.new(base.inputs["Vector"].links[0].from_socket,tex.inputs["Vector"])
                tex.interpolation = "Closest"
                if island is None or is_patch:
                    nt.links.new(tex.outputs["Color"], ink.inputs[0])
                else:
                    ink.inputs[0].default_value=(0,0,0,1)
                shader = ink.outputs[0]
            nt.links.new(shader, output.inputs["Surface"])
            bindings.append((obj.name, ink, tex, mat.name.split(".")[0]=="Skin_eye_uv"))
    perspective()
    render("ownership.png")
    # One independent coverage channel per part. A mixture of two swatches at
    # an edge must never produce a third part, e.g. a mouth that has no mesh.
    keys = list(colors)
    for start in range(0, len(keys), 3):
        group = keys[start : start + 3]
        path = out / ("skin_coverage_%d.png" % start)
        grouped = bpy.data.images.load(str(path)) if path.is_file() else None
        patch_path=out/("skin_island_coverage_%d.png" % start)
        patch_group=bpy.data.images.load(str(patch_path)) if patch_path.exists() else None
        for name, ink, tex, is_patch in bindings:
            if name in colors:
                ink.inputs[0].default_value = (
                    *[float(j < len(group) and name == group[j]) for j in range(3)],
                    1,
                )
            elif grouped:
                tex.image = patch_group if is_patch and patch_group else grouped
            else:
                colour = ink.inputs[0]
                if colour.is_linked:
                    ink.id_data.links.remove(colour.links[0])
                colour.default_value = (0, 0, 0, 1)
        render("coverage_%d.png" % start)
    return {
        "angles": [0, 40, 320],
        "backend": "CYCLES_CPU",
        "parts": len(objects) - len(head),
    }


host.run(stage)
