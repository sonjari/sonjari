# SPDX-License-Identifier: GPL-3.0-or-later

"""Render fixed orthographic views, intersect boundary rays and apply world-space offsets."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy
import numpy as np
from mathutils import Vector
import char_common as host


def stage(job):
    objects = host.load_glb(job["input"])
    xyz = [host.world(o) for o in objects]
    offsets = np.r_[0, np.cumsum([len(v) for v in xyz])]
    ids_in_dump = np.arange(offsets[-1])
    if "baseline" in job:
        with np.load(job["baseline"]) as saved:
            old = saved["world"]
        fresh = np.concatenate(xyz)
        if not np.array_equal(old, fresh):
            # glTF may reorder UV-split vertices; resolve every seed in world space.
            unique, first = np.unique(old, axis=0, return_index=True)
            positions, inverse = np.unique(fresh, axis=0, return_inverse=True)
            if not np.array_equal(positions, unique):
                raise ValueError("다시 읽은 메쉬의 세계 위치가 달라졌다")
            ids_in_dump = first[inverse.ravel()]
    if "delta" in job:
        delta = np.load(job["delta"], allow_pickle=False)
        if (
            delta.ndim != 2
            or delta.shape[1] != 3
            or len(delta) <= ids_in_dump.max()
            or not np.isfinite(delta).all()
        ):
            raise ValueError("꼭짓점 이동 자료 오류")
        delta = delta[ids_in_dump]
        for i, obj in enumerate(objects):
            obj.data = obj.data.copy()
            local = delta[offsets[i] : offsets[i + 1]] @ np.linalg.inv(np.array(obj.matrix_world)[:3, :3]).T
            coords = np.empty(3 * len(obj.data.vertices), np.float32)
            obj.data.vertices.foreach_get("co", coords)
            obj.data.vertices.foreach_set("co", (coords.reshape(-1, 3) + local).astype("f").ravel())
            obj.data.update()
        bpy.context.view_layer.update()
        xyz = [host.world(o) for o in objects]
    if "dump" in job:
        edges = []
        faces = []
        for offset, obj in zip(offsets, objects):
            e = np.empty(len(obj.data.edges) * 2, np.int32)
            obj.data.edges.foreach_get("vertices", e)
            edges.append(offset + e.reshape(-1, 2))
            obj.data.calc_loop_triangles()
            triangles = np.empty(len(obj.data.loop_triangles) * 3, np.int32)
            obj.data.loop_triangles.foreach_get("vertices", triangles)
            faces.append(offset + triangles.reshape(-1, 3))
        np.savez_compressed(
            job["dump"],
            world=np.concatenate(xyz),
            edges=np.concatenate(edges),
            faces=np.concatenate(faces),
        )
    for view in job["views"]:
        if "render" in view:
            host.preview(view["render"], view["target"], view["span"], angle=view["angle"])
        if "rays" not in view:
            continue
        trees = [host.tree(o) for o in objects]
        theta = np.deg2rad(view["angle"])
        right = np.array([np.cos(theta), np.sin(theta), 0])
        outward = np.array([np.sin(theta), -np.cos(theta), 0])
        unit = view["span"] / 320
        vertices = []
        for x, y in view["rays"]:
            target = (
                np.asarray(view["target"]) + right * (x + 0.5 - 160) * unit + [0, 0, (159.5 - y) * unit]
            )
            origin = target + outward * 3 * view["span"]
            hits = []
            for i, tree in enumerate(trees):
                hit, _, poly, d = tree.ray_cast(Vector(origin), Vector(-outward))
                if hit is not None:
                    ids = np.array(objects[i].data.polygons[poly].vertices[:])
                    near = ids[np.argmin(np.linalg.norm(xyz[i][ids] - np.array(hit), axis=1))]
                    hits.append((d, int(ids_in_dump[offsets[i] + near])))
            vertices.append(min(hits)[1] if hits else -1)
        np.save(view["hits"], np.asarray(vertices, int))
    if "output" in job:
        bpy.ops.export_scene.gltf(
            filepath=job["output"], export_format="GLB", export_cameras=False, export_lights=False
        )
    return {"vertices": int(offsets[-1])}


host.run(stage)
