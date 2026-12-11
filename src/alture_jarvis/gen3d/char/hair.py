# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Image-derived hair colors and world-space ponytail geometry."""

import heapq
from itertools import product

import numpy as np


def unit(v):
    v = np.asarray(v, float)
    norm = np.linalg.norm(v, axis=-1, keepdims=True)
    if np.any(norm < 1e-12):
        raise ValueError("방향을 정할 수 없는 점")
    return v / norm


def color_model(image):
    rgba = np.asarray(image.convert("RGBA")) / 255.0
    fg = rgba[..., 3] > 0.9
    y = np.nonzero(fg)[0]
    if not len(y):
        raise ValueError("빈 머리 컷아웃")
    crown = rgba[fg & (np.arange(len(fg))[:, None] < y.min() + 0.24 * np.ptp(y)), :3]
    value = crown.max(1)
    chroma = crown / np.maximum(value[:, None], 1e-6)
    center = np.median(chroma, axis=0)
    distance = np.linalg.norm(chroma - center, axis=1)
    return {
        "center": center,
        "mesh_floor": np.quantile(value, 0.4),
        "mesh_radius": np.quantile(distance, 0.975),
        "image_floor": np.quantile(value, 0.12),
        "image_radius": np.quantile(distance, 0.95),
    }


def colors(rgb, model, source="mesh"):
    rgb = np.asarray(rgb)
    value = rgb.max(-1)
    diff = np.linalg.norm(rgb / np.maximum(value[..., None], 1e-6) - model["center"], axis=-1)
    return (value >= model[source + "_floor"]) & (diff <= model[source + "_radius"] + 1e-7)


def palette(image, model):
    a = np.asarray(image.convert("RGBA")) / 255.0
    px = a[colors(a[..., :3], model, "image") & (a[..., 3] > 0.9), :3]
    lum = px @ [0.2126, 0.7152, 0.0722]
    return np.array([px[np.abs(lum - np.percentile(lum, p)) < 0.02].mean(0) for p in (10, 50, 80, 97)])


def centerline(points, candidate, anchor, voxel=0.006):
    points = np.asarray(points)
    ids = np.flatnonzero(candidate)
    if len(ids) < 2 or voxel <= 0:
        raise ValueError("꼬리 후보 또는 칸 크기 오류")
    keys, inverse, counts = np.unique(
        np.floor(points[ids] / voxel).astype(int), axis=0, return_inverse=True, return_counts=True
    )
    centers = np.stack([np.bincount(inverse, points[ids, k]) / counts for k in range(3)], axis=1)
    index = {tuple(p): i for i, p in enumerate(keys)}
    parent = list(range(len(keys)))

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    graph = [[] for _ in keys]
    offsets = [p for p in product((-1, 0, 1), repeat=3) if p > (0, 0, 0)]
    for i, (x, y, z) in enumerate(keys):
        for dx, dy, dz in offsets:
            j = index.get((x + dx, y + dy, z + dz))
            if j is not None:
                parent[root(j)] = root(i)
                cost = np.linalg.norm(centers[i] - centers[j])
                graph[i].append((j, cost))
                graph[j].append((i, cost))
    labels = np.array([root(i) for i in range(len(keys))])
    chosen = labels == np.bincount(labels, weights=counts).argmax()
    selected = np.flatnonzero(chosen)
    start = selected[np.linalg.norm(centers[selected] - anchor, axis=1).argmin()]
    distance = np.full(len(keys), np.inf)
    distance[start] = 0
    queue = [(0.0, start)]
    while queue:
        d, i = heapq.heappop(queue)
        if d > distance[i]:
            continue
        for j, cost in graph[i]:
            if d + cost < distance[j]:
                distance[j] = d + cost
                heapq.heappush(queue, (d + cost, j))
    length = float(distance[chosen].max())
    curve, radii, slices = [], [], []
    for i in range(24):
        section = (distance >= length * i / 24) & (distance < length * (i + 1) / 24)
        if section.sum() < 3:
            continue
        sample = points[ids[section[inverse]]]
        c = sample.mean(0)
        curve.append(c)
        slices.append(sample - c)
        radii.append(np.percentile(np.linalg.norm(sample - c, axis=1), 80))
    if len(curve) < 3:
        raise ValueError("꼬리 단면 부족")
    mask = np.zeros(len(points), bool)
    mask[ids[chosen[inverse]]] = True
    tangents, normals, side = frames(np.array(curve))
    sections = []
    previous = None
    for q, n, b in zip(slices, normals, side):
        basis = np.stack((n, b))
        uv = q @ basis.T
        _, axes = np.linalg.eigh(uv.T @ uv)
        axis = axes[:, -1] @ basis
        if previous is not None and axis @ previous < 0:
            axis = -axis
        previous = axis
        radii90 = np.percentile(abs(uv @ axes[:, ::-1]), 90, axis=0)
        sections.append(np.r_[axis, radii90])
    return {
        "curve": np.array(curve),
        "radius": np.array(radii),
        "sections": np.array(sections),
        "length": length,
        "mask": mask,
    }


def frames(curve):
    tangents = unit(np.gradient(curve, axis=0))
    normal = np.empty_like(tangents)
    axis = np.eye(3)[np.argmin(abs(tangents[0]))]
    normal[0] = unit(np.cross(tangents[0], axis))
    for i, t in enumerate(tangents[1:], 1):
        # Minimal rotation taking the previous tangent onto the next.
        prev = tangents[i - 1]
        v = np.cross(prev, t)
        n = normal[i - 1]
        if prev @ t < -0.999999:
            raise ValueError("곡선 접선이 뒤집혔다")
        normal[i] = unit(n + np.cross(v, n) + np.cross(v, np.cross(v, n)) / (1 + prev @ t))
    return tangents, normal, np.cross(tangents, normal)


def separate_rings(points, rings):
    """Separate elliptic strands along their measured support in each normal plane."""
    minimum = float("inf")
    displacement = 0.0
    for ring in rings:
        if len(ring) < 2:
            continue
        ids = np.array(ring)
        verts = points[ids]
        start = verts.mean(1)
        shapes = verts - start[:, None]
        centers = start.copy()
        for _ in range(160):
            delta = centers[:, None] - centers[None, :]
            distance = np.linalg.norm(delta, axis=-1)
            direction = delta / np.maximum(distance[..., None], 1e-12)
            support = np.einsum("isc,ijc->ijs", shapes, direction).max(-1)
            diameter = support + support.T
            distinct = (diameter > 1e-10) & ~np.eye(len(ids), dtype=bool)
            if not distinct.any():
                break
            ratio = (distance[distinct] / diameter[distinct]).min()
            if ratio >= 0.6:
                minimum = min(minimum, float(ratio))
                break
            overlap = np.where(distinct, np.maximum(0.602 * diameter - distance, 0), 0)
            centers += (overlap[..., None] * direction).sum(1) * 0.5
        else:
            raise ValueError("다발 단면 최소 간격 0.6에 도달하지 못했다")
        offsets = centers - start
        points[ids] = verts + offsets[:, None]
        displacement = max(displacement, float(np.linalg.norm(offsets, axis=1).max()))
    return minimum, displacement


def strands(curve, radius, count, swatches, *, sections=None, rest_project=None):
    from .color import linear

    if count not in (12, 24, 40):
        raise ValueError("다발 수는 12·24·40")
    profile = np.column_stack((curve, radius)).astype(float)
    for _ in range(3):
        profile[1:-1] = (profile[:-2] + 2 * profile[1:-1] + profile[2:]) / 4
    dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(profile[:, :3], axis=0), axis=1))]
    sample = np.linspace(0, dist[-1], 64)
    x, y, z, r = [np.interp(sample, dist, p) for p in profile.T]
    r = np.maximum(r, r.max() * 0.12)
    r[-6:] *= np.linspace(1, 0.35, 6)
    c = np.column_stack((x, y, z))
    if rest_project is not None:
        root = c[0].copy()
        c = rest_project(c)
        c[0] = root
    t, n, b = frames(c)
    if sections is None:
        major, minor, r1, r2 = n, b, r, r
    else:
        raw = np.array(sections, copy=True)
        if raw.shape != (len(curve), 5) or np.any(raw[:, 3:] <= 0):
            raise ValueError("머리 다발 타원 단면 오류")
        for _ in range(3):
            raw[1:-1, 3:] = (raw[:-2, 3:] + 2 * raw[1:-1, 3:] + raw[2:, 3:]) / 4
        expanded = np.stack([np.interp(sample, dist, row) for row in raw.T], axis=1)
        major = expanded[:, :3]
        major = unit(major - t * (t * major).sum(1)[:, None])
        minor = np.cross(t, major)
        r1, r2 = expanded[:, 3], expanded[:, 4]
    rng = np.random.default_rng(1204 + count)
    points, faces, colors_, weights, roots = [], [], [], [], []
    rings = [[] for _ in range(len(c))]
    for k in range(count):
        length = 1 if k < max(3, count // 6) else rng.uniform(0.85, 1)
        twist, wig, bright = rng.uniform(0.6, 1.2), rng.uniform(0, 0.25), rng.uniform(-0.07, 0.07)
        end = int(64 * length)
        base = len(points)
        for i in range(end):
            u = i / (end - 1)
            angle = k * np.pi * (3 - np.sqrt(5)) + 2 * twist * u + wig * np.sin(9 * u + k)
            axis = n[i] * np.cos(angle) + b[i] * np.sin(angle)
            across = np.cross(t[i], axis)
            offset = major[i] * r1[i] * np.cos(angle) + minor[i] * r2[i] * np.sin(angle)
            center = c[i] + offset * np.sqrt((k + 0.5) / count) * 0.92 * (1 - 0.75 * u)
            thickness = np.sqrt(r1[i] * r2[i]) * 2 / np.sqrt(count) * (1 - 0.9 * u**1.6)
            # The last ring is a single vertex. Its eight faces are triangles.
            sides = 1 if i == end - 1 else 8
            ring_start = len(points)
            rings[i].append(list(range(ring_start, ring_start + 8)) if sides == 8 else [ring_start] * 8)
            for j in range(sides):
                phi = j * np.pi / 4
                p = (
                    center
                    if sides == 1
                    else center + thickness * (0.55 * np.cos(phi) * axis + np.sin(phi) * across)
                )
                points.append(p)
                roots.append(i == 0)
                wroot, wtip = 0.5 * max(0, 1 - 4 * u), 0.5 * max(0, (u - 0.6) / 0.4)
                srgb = swatches[1] * (1 - wroot - wtip) + swatches[0] * wroot + swatches[2] * wtip
                colors_.append(linear(np.clip(srgb + bright * 0.6 + 0.04 * max(0, np.cos(phi)), 0, 1)))
                pos = np.clip(i / 63 * 8 - 0.5, 0, 7)
                weight = np.maximum(0, 1 - abs(np.arange(8) - pos))
                weights.append(weight)
            if i:
                lo = base + (i - 1) * 8
                for j in range(8):
                    a, d = lo + j, lo + (j + 1) % 8
                    faces.append((a, d, lo + 8, -1) if sides == 1 else (a, d, d + 8, a + 8))
    indices = np.round(np.linspace(0, 63, 9)).astype(int)
    points = np.array(points)
    gap, spread = separate_rings(points, rings)
    pose_rings = np.array([rings[i][0] for i in indices[:-1]])
    weights = np.array(weights)
    bones = c[indices].copy()
    # With leaf nodes disabled FBX imports the last segment at its parent's length.
    # Project the shared joint onto the bisector, keeping both endpoints and bend.
    chord = unit(bones[-1]-bones[-3])
    bones[-2] -= chord * ((bones[-2]-(bones[-1]+bones[-3])/2) @ chord)
    axes = unit(np.diff(bones, axis=0))
    # Blend across a third link at tight bends.
    sharp = np.flatnonzero(np.sum(axes[1:] * axes[:-1], axis=1) < np.cos(np.pi / 6)) + 1
    for joint in sharp:
        if joint < 7:
            w = weights[:, joint] * 0.16
            weights[:, joint] -= 2 * w
            weights[:, joint - 1] += w
            weights[:, joint + 1] += w
    weights[weights < 0.01] = 0
    discard=np.argsort(weights,axis=1)[:,:-4]
    np.put_along_axis(weights,discard,0,axis=1)
    weights /= weights.sum(1, keepdims=True)
    return {
        "points": points,
        "faces": np.array(faces),
        "colors": np.array(colors_),
        "weights": weights,
        "root": np.array(roots),
        "bones": bones,
        "roll": n[indices[:-1]],
        "axis": t[0],
        "normal": n[0],
        "extent": float(np.linalg.norm(points[roots] - c[0], axis=1).max()),
        "min_strand_gap_ratio": gap,
        "max_strand_displacement": spread,
        "pose_rings": pose_rings,
        "curve": c,
    }


def tie(mesh, diameter, clearance, turns=2, offset=0.):
    if diameter <= 0 or clearance <= 0 or turns not in (2, 3):
        raise ValueError("끈 치수 오류")
    t, n = mesh["axis"], mesh["normal"]
    b = np.cross(t, n)
    origin = mesh["bones"][0]
    # Enclose the strand surfaces throughout the width of the band.
    delta = mesh["points"] - origin
    along = delta @ t
    pitch = 1.2 * diameter
    band = (along >= -diameter) & (along <= offset + turns * pitch + diameter)
    extent = np.linalg.norm(delta[band] - along[band, None] * t, axis=1).max()
    inner = extent + clearance + diameter / 2
    major = inner + diameter / 2
    angles = np.linspace(0, turns * 2 * np.pi, turns * 48 + 1)
    radial = np.cos(angles[:, None]) * n + np.sin(angles[:, None]) * b
    middle = origin + offset * t + major * radial + angles[:, None] / (2 * np.pi) * pitch * t
    phase = np.arange(8) * np.pi / 4
    points = middle[:, None, :] + diameter / 2 * (
        np.cos(phase)[None, :, None] * radial[:, None, :] + np.sin(phase)[None, :, None] * t
    )
    faces = [
        (8 * i + j, 8 * i + (j + 1) % 8, 8 * (i + 1) + (j + 1) % 8, 8 * (i + 1) + j)
        for i in range(len(angles) - 1)
        for j in range(8)
    ]
    return {
        "points": points.reshape(-1, 3),
        "faces": np.array(faces),
        "axis": t,
        "inner": inner,
        "outer": inner + diameter,
        "kill_radius": inner,
        "pitch": pitch,
    }


def knot_mask(points, hair_mask, skull, radius, mesh, tie, turns):
    delta = points - mesh["bones"][0]
    along = delta @ tie["axis"]
    radial = np.linalg.norm(delta - along[:, None] * tie["axis"], axis=1)
    width = tie["outer"] - tie["inner"]
    return (
        hair_mask
        & (np.linalg.norm(points - skull, axis=1) > radius)
        & (radial <= tie["kill_radius"])
        & (along >= -width / 2)
        & (along <= turns * tie["pitch"] + width / 2)
    )


def band_sample(image, endpoints, world_per_pixel):
    from .color import linear

    a, b = np.asarray(endpoints, float)
    pixels = np.rint(np.linspace(a, b, max(2, int(np.linalg.norm(a - b)) + 1))).astype(int)
    rgb = np.asarray(image.convert("RGB"))
    x, y = pixels.T
    if not ((x >= 0) & (x < image.width) & (y >= 0) & (y < image.height)).all() or np.array_equal(a, b):
        raise ValueError("그림 끈 띠의 두 경계를 지정해야 한다")
    return float(np.linalg.norm(a - b) * world_per_pixel), linear(np.median(rgb[y, x], axis=0) / 255)


def check_surface(points, faces, tolerance):
    """Test coplanar polygon interiors using unit normals, plane offsets and planar SAT."""
    from collections import defaultdict

    planes = defaultdict(list)
    count = 0
    for row in faces:
        ids = row[row >= 0]
        vertices = points[ids]
        edges = np.roll(vertices, -1, axis=0) - vertices
        if np.linalg.norm(edges, axis=1).min() <= tolerance:
            raise ValueError("길이 0 모서리")
        n = unit(np.cross(edges[0], edges[1]))
        if n[np.argmax(abs(n))] < 0:
            n = -n
        d = vertices @ n
        if np.ptp(d) > tolerance:
            continue
        key = tuple(np.rint(np.r_[n / 1e-6, d.mean() / tolerance]).astype(int))
        lo, hi = vertices.min(0), vertices.max(0)
        for other, low, high in planes[key]:
            if np.any(hi < low) or np.any(lo > high):
                continue
            sep = np.cross(np.concatenate((edges, np.roll(other, -1, axis=0) - other)), n)
            sep /= np.linalg.norm(sep, axis=1)[:, None]
            a, b = vertices @ sep.T, other @ sep.T
            if np.all(np.minimum(a.max(0), b.max(0)) - np.maximum(a.min(0), b.min(0)) > tolerance):
                count += 1
        planes[key].append((vertices, lo, hi))
    if count:
        raise ValueError(f"같은 평면의 면 겹침 {count}쌍")
    return {"coplanar_overlaps": count, "zero_edges": 0}
