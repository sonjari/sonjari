# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_common as host
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform


def visible_uv(objs, target, span, size, boxes=None, supersample=1):
    """Map first-hit front pixels to base color UVs at the same camera sample centers."""
    geometries = []
    for o in objs:
        xyz = host.world(o)
        me = o.data
        me.calc_loop_triangles()
        tri = np.array([p.vertices[:] for p in me.loop_triangles])
        loops = np.array([p.loops[:] for p in me.loop_triangles])
        uv = np.array([u.uv[:] for u in me.uv_layers.active.data])
        geometries.append(
            (
                BVHTree.FromPolygons(xyz.tolist(), tri.tolist(), all_triangles=True),
                xyz[tri],
                uv[loops],
            )
        )
    dense = boxes is None
    result = np.full((size, size, 2), np.nan, np.float32) if dense else []
    samples = (
        (x, y)
        for x0, y0, x1, y1 in (boxes or [[0, 0, size, size]])
        for y in range(
            max(0, int(np.floor(y0 * supersample))),
            min(size * supersample, int(np.ceil(y1 * supersample))),
        )
        for x in range(
            max(0, int(np.floor(x0 * supersample))),
            min(size * supersample, int(np.ceil(x1 * supersample))),
        )
    )
    for col, row in samples:
        py, px = (row + 0.5) / supersample, (col + 0.5) / supersample
        z = target[2] + span * (0.5 - py / size)
        x = target[0] + span * (px / size - 0.5)
        origin = (x, target[1] - 3 * span, z)
        distance = float("inf")
        for tree, xyz, uv in geometries:
            loc, _, i, d = tree.ray_cast(origin, (0, 1, 0))
            if loc is None or d >= distance:
                continue
            distance = d
            corners = [Vector((u, v, 0)) for u, v in uv[i]]
            hit_uv = barycentric_transform(loc, *map(Vector, xyz[i]), *corners)[:2]
        if distance < float("inf"):
            if dense:
                result[row, col] = hit_uv
            else:
                result.append([px, py, *hit_uv])
    return np.asarray(result, dtype=np.float32)


def raster_lid(objs, job):
    """Transfer AA stroke and erased skin at first hits, on both sides of a UV seam."""
    with np.load(job["lid_raster"], allow_pickle=False) as data:
        atlas = data["atlas"]
        desired = data["desired"]
        mask = data["mask"]
        locked = data["locked"]
    hits = visible_uv(
        objs, job["target"], job["span"], len(mask), job["boxes"], supersample=3
    )
    if not len(hits):
        raise ValueError("눈꺼풀 메쉬 광선 표본 없음")
    x, y, u, v = hits.T
    x = x - 0.5
    y = y - 0.5
    cx = np.rint(x).astype(int).clip(0, mask.shape[1] - 1)
    cy = np.rint(y).astype(int).clip(0, len(mask) - 1)
    h, w = atlas.shape[:2]
    tex = (np.floor((1 - v) * h).astype(int) % h) * w + np.floor(u * w).astype(int) % w
    keep = mask[cy, cx] & ~locked[tex]
    tex, x, y = tex[keep], x[keep], y[keep]
    ix = np.floor(x).astype(int)
    iy = np.floor(y).astype(int)
    dx = x - ix
    dy = y - iy
    color = np.zeros((len(x), 3))
    for sx, wx in ((0, 1 - dx), (1, dx)):
        for sy, wy in ((0, 1 - dy), (1, dy)):
            color += (
                desired[
                    (iy + sy).clip(0, len(mask) - 1),
                    (ix + sx).clip(0, mask.shape[1] - 1),
                ]
                * (wx * wy)[:, None]
            )
    ids, inverse, n = np.unique(tex, return_inverse=True, return_counts=True)
    avg = np.stack(
        [np.bincount(inverse.ravel(), weights=channel) / n for channel in color.T],
        axis=1,
    )
    np.savez(
        job["result_texels"], ids=ids, rgb=np.rint(avg).clip(0, 255).astype(np.uint8)
    )
    return {"first_hits": len(hits), "stroke_texels": len(ids)}


def stage(job):
    objs = host.load_glb(job["input"])
    nodes = [host.image_node(s.material) for o in objs for s in o.material_slots]
    if len({n.image.name for n in nodes}) != 1:
        raise ValueError("한 색 아틀라스가 필요하다")
    if job.get("lid_raster"):
        return raster_lid(objs,job)
    if job.get("iris_uv"):
        samples = visible_uv(
            objs, job["target"], job["span"], 320, job["boxes"], supersample=8
        )
        np.save(job["iris_uv"], samples)
        return {"samples": len(samples)}
    if job.get("uv"):
        np.save(job["uv"], visible_uv(objs, job["target"], job["span"], 320))
    if job.get("texture"):
        im = bpy.data.images.load(job["texture"])
        im.colorspace_settings.name = nodes[0].image.colorspace_settings.name
        im.alpha_mode = nodes[0].image.alpha_mode
        im.pack()
        for n in nodes:
            n.image = im
    else:
        packed = nodes[0].image.packed_file
        if not packed:
            raise ValueError("포함된 색 아틀라스가 없다")
        Path(job["atlas"]).write_bytes(packed.data)
    host.preview(
        job["render"], job["target"], job["span"], light=job.get("light", "FLAT")
    )
    if job.get("output"):
        bpy.ops.export_scene.gltf(
            filepath=job["output"],
            export_format="GLB",
            export_cameras=False,
            export_lights=False,
        )
    if job.get("blend"):
        host.save(job["blend"])
    return {"render": job["render"]}


host.run(stage)
