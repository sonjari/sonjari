# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import char_common as host
import bpy
import numpy as np

import bmesh
from mathutils import Matrix, Vector


def weld_world(obj, epsilon):
    matrix = obj.matrix_world.copy()
    obj.parent = None
    obj.data = obj.data.copy()
    obj.data.transform(matrix)
    obj.matrix_world = Matrix.Identity(4)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=epsilon)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def delete(obj, indices, jaw_cleanup=None):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    remove = {bm.verts[int(i)] for i in indices}
    boundary = {edge.other_vert(v) for v in remove for edge in v.link_edges} - remove
    bmesh.ops.delete(bm, geom=list(remove), context="VERTS")
    seen = set()
    pieces = []
    for vertex in bm.verts:
        if vertex in seen:
            continue
        group = {vertex}
        stack = [vertex]
        seen.add(vertex)
        while stack:
            tail = stack.pop()
            for edge in tail.link_edges:
                neighbor = edge.other_vert(tail)
                if neighbor not in seen:
                    group.add(neighbor)
                    stack.append(neighbor)
                    seen.add(neighbor)
        pieces.append(group)
    largest = max(map(len, pieces), default=0)
    def beneath_ear(group):
        if jaw_cleanup is None:
            return False
        center,radius,jaw=jaw_cleanup
        xyz=np.array([tuple(obj.matrix_world @ v.co) for v in group])
        return (np.ptp(xyz,axis=0).max()<.25*radius and
                (np.abs(xyz[:,2]-jaw)<.3*radius).all() and
                (np.linalg.norm(xyz[:,:2]-center[:2],axis=1)<1.9*radius).all())
    scraps = [
        v
        for group in pieces
        if len(group) < 0.01 * largest and (not group.isdisjoint(boundary) or beneath_ear(group))
        for v in group
    ]
    if scraps:
        bmesh.ops.delete(bm, geom=scraps, context="VERTS")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return len(scraps)


def decals(job, trees):
    qa = []
    for i, path in enumerate(job["grids"]):
        data = np.load(path)
        points = []
        for x, z in data["xz"]:
            hits = [t.ray_cast((x, job["front"], z), (0, 1, 0))[0] for t in trees]
            hit = min((p for p in hits if p is not None), key=lambda p: p.y, default=None)
            if hit is None:
                raise ValueError("보이는 데칼 정점이 머리 표면을 벗어났다")
            points.append((x, hit.y - job["gap"], z))
        obj = host.mesh("Face_" + str(i), points, data["faces"].tolist())
        placed = host.world(obj)
        gaps = []
        for x, y, z in placed:
            hits = [t.ray_cast((x, job["front"], z), (0, 1, 0))[0] for t in trees]
            gaps.append(min((p.y for p in hits if p is not None), default=float("inf")) - y)
        if min(gaps) < 0.5 * job["gap"] or max(gaps) > 1.5 * job["gap"]:
            raise ValueError("데칼이 첫 표면 거리 허용 범위를 벗어났다")
        faces = placed[data["faces"]]
        edges = faces - np.roll(faces, 1, axis=1)
        slope = np.abs(edges[..., 1]) / np.linalg.norm(edges[..., [0, 2]], axis=-1)
        qa.append(
            {
                "side": i,
                "depth_step_ratio": float(slope.max()),
                "gap": job["gap"],
                "vertices": len(points),
                "first_surface_gap_range": [float(min(gaps)), float(max(gaps))],
                "behind_first_surface": int(np.count_nonzero(np.array(gaps) < 0)),
            }
        )
        np.savez(
            Path(job["output"]).with_name(f"{Path(job['output']).stem}_surface_{i}.npz"),
            world=placed,
            uv=data["uv"],
            faces=data["faces"],
        )
        uv = obj.data.uv_layers.new()
        window = np.array(job.get("texture_window", [0, 0, 1, 1]))
        texture_uv = (data["uv"] - window[:2]) / window[2:]
        for loop in obj.data.loops:
            uv.data[loop.index].uv = texture_uv[loop.vertex_index]
        mat = bpy.data.materials.new(obj.name)
        mat.use_nodes = True
        node = mat.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = bpy.data.images.load(job["decal"], check_existing=True)
        node.image.pack()
        mat.node_tree.nodes.active = node
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        for src, dst in (("Color", "Base Color"), ("Alpha", "Alpha")):
            mat.node_tree.links.new(node.outputs[src], bsdf.inputs[dst])
        obj.data.materials.append(mat)
        obj.color = (1, 0.7, 0.05, 1)
    return qa


def stage(job):
    heads = host.load_glb(job["head"])
    transform = Matrix.Translation(job["translation"]) @ Matrix.Scale(job["scale"], 4)
    for i, o in enumerate(heads):
        o.matrix_world = transform @ o.matrix_world
        o.name = "Head_" + str(i)
        o.color = (0.1, 0.75, 0.45, 1)
    bpy.context.view_layer.update()
    for obj in heads:
        weld_world(obj, job["clearance"] * 0.001)
    trees = [host.tree(o) for o in heads]
    decal_qa = decals(job, trees)
    removed = inside = first = 0
    views = {angle: 0 for angle in (0, 45, 90)}
    passes = []
    neck = None
    if job.get("body"):
        coords = np.load(job["remove"])
        mask = host.PositionMask(coords, job["clearance"] * 0.01)
        bodies = host.load_glb(job["body"])
        body_scale = job.get("body_scale", 1.0)
        for obj in bodies:
            obj.matrix_world = Matrix.Scale(body_scale, 4) @ obj.matrix_world
        bpy.context.view_layer.update()

        def close(point):
            for tree in trees:
                near, n, _, d = tree.find_nearest(point)
                if near is not None and (d <= job["clearance"] or (Vector(point) - near).dot(n) < 0):
                    return True
            return False

        lo, hi = np.array(job["head_bounds"])
        for i, o in enumerate(bodies):
            o.name = "Body_" + str(i)
            o.color = (1, 0.15, 0.1, 1)
            pts = host.world(o)
            region = ((pts >= lo - job["clearance"]) & (pts <= hi + job["clearance"])).all(1)
            kill = set(mask.match(pts))
            kill.update(i for i in np.flatnonzero(region) if close(pts[i]))
            removed += len(kill) + delete(o, kill)
            weld_world(o, job["clearance"] * 0.001)
            if job.get("jaw_cleanup"):
                removed += delete(o, [], job["jaw_cleanup"])
        mask.verify()
        for o in bodies:
            pts = host.world(o)
            region = ((pts >= lo - job["clearance"]) & (pts <= hi + job["clearance"])).all(1)
            inside += sum(close(p) for p in pts[region])
        body_trees = [host.tree(o) for o in bodies]
        head_points = np.concatenate([host.world(o) for o in heads])
        neck_band = head_points[head_points[:, 2] <= lo[2] + 0.06 * (hi[2] - lo[2])]
        neck_center = np.median(neck_band[:, :2], axis=0)
        neck_radius = np.percentile(np.linalg.norm(neck_band[:, :2] - neck_center, axis=1), 80)
        probes = []
        for x, y in neck_band[:: max(1, len(neck_band) // 32), :2]:
            hits = [
                tree.ray_cast((x, y, hi[2] + job["clearance"]), (0, 0, -1))[0] for tree in body_trees
            ]
            if any(h is not None for h in hits):
                probes.append(max(h.z for h in hits if h is not None) - lo[2])
        neck = float(np.median(probes) / neck_radius) if probes and neck_radius > 0 else 0
        xmin, xmax, zmin, zmax = job["face_bounds"]

        def depth(surfaces, origin, direction):
            hits = [t.ray_cast(origin, direction)[3] for t in surfaces]
            return min((d for d in hits if d is not None), default=float("inf"))

        distance = 3 * np.linalg.norm(hi - lo)
        directions = {
            angle: np.array([-np.sin(np.deg2rad(angle)), np.cos(np.deg2rad(angle)), 0])
            for angle in views
        }
        rays = []
        for x in np.linspace(xmin, xmax, 60):
            for z in np.linspace(zmin, zmax, 62):
                front = depth(trees, (x, job["front"], z), (0, 1, 0))
                if np.isfinite(front):
                    target = np.array([x, job["front"] + front, z])
                    for angle, direction in directions.items():
                        origin = target - distance * direction
                        near = depth(trees, origin, direction)
                        if np.isfinite(near):
                            rays.append((angle, origin, direction, near))
        passes = []
        for iteration in range(6):
            views = dict.fromkeys(views, 0)
            offending = [set() for _ in bodies]
            for angle, origin, direction, near in rays:
                for i, tree in enumerate(body_trees):
                    _, _, polygon, dist = tree.ray_cast(origin, direction)
                    if dist is not None and dist < near:
                        views[angle] += 1
                        if near - dist <= 120 * job["clearance"]:
                            offending[i].update(bodies[i].data.polygons[polygon].vertices[:])
            passes.append(views.copy())
            if iteration == 5 or not any(offending):
                break
            for obj, indices in zip(bodies, offending):
                if indices:
                    removed += len(indices) + delete(obj, indices)
            body_trees = [host.tree(o) for o in bodies]
        first = views[0]
    for mode, name in (("TEXTURE", "preview"), ("OBJECT", "inspection")):
        host.preview(job[name], job["target"], job["span"], mode=mode)
    if job.get("body"):
        for angle in (45, 90, 180):
            path = Path(job["inspection"])
            host.preview(
                path.with_stem(path.stem + f"_{angle}"),
                job["target"],
                job["span"],
                angle=angle,
                mode="OBJECT",
            )
    if inside or any(views.values()):
        raise ValueError(f"몸통 관통 {inside}점, 방향별 옛 얼굴 우선 광선 {views}")
    if neck is not None and neck < 0.20:
        raise ValueError(f"목 겹침 깊이/목 반경 {neck:.3f} < 0.20")
    if any(q["depth_step_ratio"] > 3 for q in decal_qa):
        raise ValueError(f"데칼 이웃 깊이 계단 초과: {decal_qa}")
    host.save(job["output"])
    bpy.ops.export_scene.gltf(
        filepath=str(Path(job["output"]).with_suffix(".glb")),
        export_format="GLB",
        export_cameras=False,
        export_lights=False,
    )
    return {
        "removed": removed,
        "inside": inside,
        "front_hits": first,
        "old_face_first_by_angle": views,
        "ray_passes": passes,
        "decal_qa": decal_qa,
        "neck_depth_ratio": neck,
    }


host.run(stage)
