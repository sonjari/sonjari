# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_common as host
import bpy
import numpy as np


def stage(job):
    if job.get("inventory"):
        bpy.ops.wm.open_mainfile(filepath=job["input"], load_ui=False, use_scripts=False)
        return {
            "vertices": {
                o.name: len(o.data.vertices) for o in bpy.context.scene.objects if o.type == "MESH"
            }
        }
    coords, colors, triangles = [], [], []
    uv_samples, vertex_ids = [], []
    offset = 0
    for obj in host.load_glb(job["input"]):
        me = obj.data
        points = host.world(obj)
        me.calc_loop_triangles()
        tri = np.empty(3 * len(me.loop_triangles), np.int32)
        me.loop_triangles.foreach_get("vertices", tri)
        triangles.append(tri.reshape(-1, 3) + offset)
        offset += len(points)
        coords.append(points)
        uv = np.empty(2 * len(me.loops), np.float32)
        me.uv_layers.active.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2) % 1
        lv = np.empty(len(me.loops), np.int32)
        me.loops.foreach_get("vertex_index", lv)
        if job.get("samples"):
            uv_samples.append(uv)
            vertex_ids.append(lv + offset - len(points))
        sums = np.zeros((len(points), 3), np.float32)
        for i, slot in enumerate(obj.material_slots):
            image = host.image_node(slot.material).image
            if job.get("texture"):
                image = bpy.data.images.load(job["texture"], check_existing=True)
            w, h = image.size
            pixels = np.empty(w * h * 4, np.float32)
            image.pixels.foreach_get(pixels)
            ids = np.array(
                [j for p in me.polygons if p.material_index == i for j in p.loop_indices], int
            )
            x, y = (uv[ids] * [w - 1, h - 1]).astype(int).T
            np.add.at(sums, lv[ids], pixels.reshape(h, w, 4)[y, x, :3])
        colors.append(sums / np.maximum(1, np.bincount(lv, minlength=len(points)))[:, None])
    samples = {"uv": np.concatenate(uv_samples), "lv": np.concatenate(vertex_ids)} if uv_samples else {}
    np.savez_compressed(
        job["output"],
        co=np.concatenate(coords),
        col=np.concatenate(colors),
        tri=np.concatenate(triangles),
        **samples,
    )
    return {"vertices": offset}


host.run(stage)
