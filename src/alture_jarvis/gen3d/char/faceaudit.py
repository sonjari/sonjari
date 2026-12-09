# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0
"""Angular facial inspection in the registered head coordinate system."""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import facefinish
from . import faceparts as fp


def angles():
    full = [
        (a, e)
        for e, step in ((-25, 30), (0, 15), (25, 15))
        for a in range(0, 360, step)
    ]
    close = [(a, e) for e in (-25, 0, 25) for a in range(-90, 91, 15)]
    return full, close


def colour_candidates(rgb, bare, original, skin_domain, hair, white):
    """Distinguish a neutral print on chromatic skin from original pigment."""
    chroma = np.ptp(rgb, axis=-1)
    target = np.ptp(bare, axis=-1)
    bare_error = np.linalg.norm(rgb.astype(float) - bare, axis=-1)
    original_error = np.linalg.norm(rgb.astype(float) - original, axis=-1)
    return (
        skin_domain
        & ~hair
        & ~white
        & (chroma < np.minimum(26, 0.74 * target))
        & (target > 24)
        & (bare_error > 30)
        & (original_error > 23)
        & (rgb.mean(axis=-1) > 60)
    )


def relieve_depth(xyz, depth, verified, floor, outlier):
    """Trim excessive lift along the frontal ray while maintaining safe separation."""
    corrected = xyz.copy()
    move = verified & np.isfinite(depth) & (xyz[:, 2] - depth > outlier)
    corrected[move, 2] = depth[move] + floor
    return corrected


def components(mask, pixels=3):
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    return int((stats[1:, cv2.CC_STAT_AREA] >= pixels).sum())


def above_line(iris, upper):
    cols = upper.any(axis=0)
    top = upper.argmax(axis=0)
    rows = np.arange(len(iris))[:, None]
    return int((iris & cols & (rows < top)).sum())


@dataclass
class Layer:
    name: str
    prim: dict
    xyz: np.ndarray
    triangles: np.ndarray
    uv: np.ndarray
    texture: np.ndarray


class Model:
    def __init__(self, path):
        self.writer = fp._Output(path)
        self.head = []
        self.parts = {}
        for i, mesh in enumerate(self.writer.doc["meshes"]):
            for prim in mesh["primitives"]:
                name = self.writer.doc["materials"][prim["material"]].get(
                    "name", mesh.get("name", "")
                )
                if i != 0 and name not in fp.NAMES:
                    continue
                xyz, triangles, uv = facefinish._geometry(self.writer, prim)
                texture = facefinish._read_texture(self.writer, prim)
                layer = Layer(name, prim, xyz, triangles, uv, texture)
                if i == 0:
                    self.head.append(layer)
                else:
                    self.parts[name] = layer
        p = self.head[0].xyz
        self.height = float(np.ptp(p[:, 1]))
        self._head_ids = np.cumsum([0] + [len(layer.triangles) for layer in self.head])
        self.head_triangles = np.concatenate([layer.triangles for layer in self.head])

    def update_position(self, layer, xyz):
        layer.xyz = xyz
        layer.prim["attributes"]["POSITION"] = self.writer.accessor(
            xyz, "VEC3", "<f4", 5126
        )

    def update_texture(self, layer):
        doc = self.writer.doc
        image_name = facefinish._image(doc, layer.prim).get("name", layer.name)
        slot = doc["materials"][layer.prim["material"]]["pbrMetallicRoughness"][
            "baseColorTexture"
        ]
        doc["images"].append(
            dict(
                bufferView=self.writer.view(fp._png(layer.texture)),
                mimeType="image/png",
                name=image_name + "_skin16",
            )
        )
        sampler = doc["textures"][slot["index"]].get("sampler", self.writer.sampler)
        doc["textures"].append(dict(source=len(doc["images"]) - 1, sampler=sampler))
        slot["index"] = len(doc["textures"]) - 1


class Reference:
    def __init__(self, original, bare, evidence, model, fov):
        art, clean = (np.array(Image.open(p).convert("RGBA")) for p in (original, bare))
        self.art, self.bare = art[..., :3], clean[..., :3]
        self.cam = fp.Camera(len(art), fov)
        self.valid = (art[..., 3] > 127) & (clean[..., 3] > 127)
        self.hair, _ = fp._connected_hair(self.bare, self.valid)
        self.white = np.zeros_like(self.hair)
        if evidence is not None and Path(evidence).is_file():
            with np.load(evidence) as p:
                self.hair |= p["hair"]
                self.white = cv2.dilate(
                    p["opening"].astype(np.uint8), np.ones((9, 9), np.uint8)
                ).astype(bool)
        a = [layer.xyz for name, layer in model.parts.items() if name.endswith("_iris")]
        self.eyes = np.concatenate(a) if a else np.empty((0, 3))
        self.skin_z = (
            float(np.quantile(self.eyes[:, 2], 0.10) - 0.13 * model.height)
            if len(self.eyes)
            else -np.inf
        )
        self.full_half = np.ptp(model.head[0].xyz, axis=0) / 2
        head = model.head[0].xyz
        self.full_centre = (head.min(0) + head.max(0)) / 2
        if not len(self.eyes):
            self.face_centre = self.full_centre
            self.eye_width = 0.42 * self.cam.size
            self.eye_x, self.eye_y = 0.5 * self.cam.size, 0.5 * self.cam.size
            self.face_scale = max(self.full_half) * 2.1
            return
        self.face_centre = (self.eyes.min(0) + self.eyes.max(0)) / 2
        scale = max(0.22 * model.height, np.ptp(self.eyes[:, 0]))
        self.face_centre[1] -= scale * 0.23
        self.face_scale = scale * 1.74
        xy = self.cam.project(self.eyes)[:, :2]
        self.eye_x, self.eye_y = (xy.min(0) + xy.max(0)) * 0.5
        self.eye_width = max(12.0, np.ptp(xy[:, 0]))

    def sample(self, positions):
        xy = np.floor(self.cam.project(positions)[:, :2]).astype(int)
        x, y = xy.T
        r, c = y.clip(0, self.cam.size - 1), x.clip(0, self.cam.size - 1)
        in_frame = (x >= 0) & (x < self.cam.size) & (y >= 0) & (y < self.cam.size)
        # The two eyes anchor the forehead and temple region. Actual source
        # hair and repaired whites veto a proposal even within this rectangle.
        face = (abs(x - self.eye_x) < 0.69 * self.eye_width) & (
            y > self.eye_y - 0.56 * self.eye_width
        )
        face &= y < self.eye_y + 0.14 * self.eye_width
        face &= positions[:, 2] >= self.skin_z
        return dict(
            source=self.art[r, c],
            bare=self.bare[r, c],
            hair=self.hair[r, c],
            white=self.white[r, c],
            face=face & in_frame & self.valid[r, c],
            xy=xy,
        )

    def frame(self, zoom):
        if zoom == "face":
            return self.face_centre, self.face_scale, (352, 512)
        return self.full_centre, 2.22 * max(self.full_half), (360, 360)


def view_basis(yaw, pitch):
    a, b = np.radians([yaw, pitch])
    c, s = np.cos(a), np.sin(a)
    p, t = np.cos(b), np.sin(b)
    return np.array([[c, 0, -s], [-t * s, p, -t * c], [p * s, t, p * c]])


def project(xyz, centre, scale, shape, basis):
    h, w = shape
    return ((xyz - centre) @ basis.T) * [w / scale, -w / scale, 1] + [
        (w - 1) / 2,
        (h - 1) / 2,
        0,
    ]


def _pixels(texture, uv):
    h, w = texture.shape[:2]
    coords = uv * [w, h] - 0.5
    cell = np.floor(coords).astype(int)
    u, v = (coords - cell).T
    x, y = cell.T
    vals = sum(
        texture[(y + j).clip(0, h - 1), (x + i).clip(0, w - 1)] * weight[:, None]
        for i, j, weight in (
            (0, 0, (1 - u) * (1 - v)),
            (1, 0, u * (1 - v)),
            (0, 1, (1 - u) * v),
            (1, 1, u * v),
        )
    )
    return np.rint(vals).clip(0, 255).astype(np.uint8)


def head_view(model, centre, scale, shape, basis, *, flat=False):
    cache = getattr(model, "_head_cache", None)
    key = (shape, scale, np.asarray(centre).tobytes(), basis.tobytes())
    if cache is not None and key in cache:
        visible, positions, depth, binding = cache[key]
        return (
            visible,
            positions,
            depth,
            [
                (
                    sel,
                    uv,
                    np.full((len(uv), 3), 164, np.uint8)
                    if flat
                    else _pixels(layer.texture, uv)[:, :3],
                )
                for layer, (sel, uv) in zip(model.head, binding)
            ],
        )
    p = model.head[0].xyz
    projected = project(p, centre, scale, shape, basis)
    owner, bary = fp.ts.raster(projected, model.head_triangles, shape)
    visible = owner >= 0
    triangles = model.head_triangles[owner[visible]]
    weights = bary[visible, :, None]
    positions = (p[triangles] * weights).sum(1)
    depth = np.full(shape, -np.inf)
    depth[visible] = (projected[triangles, 2] * bary[visible]).sum(1)
    samples = []
    for i, layer in enumerate(model.head):
        sel = (owner[visible] >= model._head_ids[i]) & (
            owner[visible] < model._head_ids[i + 1]
        )
        uv = (layer.uv[triangles[sel]] * weights[sel]).sum(1)
        colour = (
            _pixels(layer.texture, uv)[:, :3]
            if not flat
            else np.full((len(uv), 3), 164, np.uint8)
        )
        samples.append((sel, uv, colour))
    if cache is not None:
        cache[key] = (visible, positions, depth, [(sel, uv) for sel, uv, _ in samples])
    return visible, positions, depth, samples


def _plate_view(layer, centre, scale, shape, basis):
    p = project(layer.xyz, centre, scale, shape, basis)
    owner, weight = fp.ts.raster(p, layer.triangles, shape)
    hit = owner >= 0
    triangles = layer.triangles[owner[hit]]
    rgba = _pixels(layer.texture, (layer.uv[triangles] * weight[hit, :, None]).sum(1))
    shown = np.zeros(shape, bool)
    depth = np.full(shape, -np.inf)
    shown[hit] = rgba[:, 3] >= 128
    depth[hit] = (p[triangles, 2] * weight[hit]).sum(1)
    pos = (layer.xyz[triangles] * weight[hit, :, None]).sum(1)
    return hit, shown, depth, pos, rgba


def audit_view(
    model, ref, zoom, yaw, pitch, *, flat=False, hide_parts=False, prepared=None
):
    centre, scale, shape = ref.frame(zoom)
    basis = view_basis(yaw, pitch)
    hit, positions, depth, samples = (
        prepared
        if prepared is not None
        else head_view(model, centre, scale, shape, basis, flat=flat)
    )
    source = ref.sample(positions)
    rgb = np.empty((len(positions), 3), np.uint8)
    for sel, _, colour in samples:
        rgb[sel] = colour
    bad = np.zeros(shape, bool)
    if flat:
        rgb = source["bare"].copy()
    bad[hit] = colour_candidates(
        rgb,
        source["bare"],
        source["source"],
        source["face"],
        source["hair"],
        source["white"],
    )
    world_parts = {}
    composition = depth.copy()
    head_silhouette = hit
    layers = [] if hide_parts else list(model.parts.items())
    ties = {}
    red_samples = {}
    for name, layer in layers:
        phit, ink, z, pos, rgba = _plate_view(layer, centre, scale, shape, basis)
        upper = np.zeros(shape, bool)
        xy = ref.cam.project(pos)[:, :2]
        relevant = ref.cam.project(layer.xyz)[:, :2]
        upper[phit] = xy[:, 1] < np.median(relevant[:, 1])
        if name.endswith("_line") and name.replace("_line", "_iris") in model.parts:
            disk = ref.cam.project(model.parts[name.replace("_line", "_iris")].xyz)[
                :, :2
            ]
            upper[phit] = xy[:, 1] <= (disk[:, 1].max() + disk[:, 1].min()) * 0.5
        valid = ink & (z > depth + 1.0e-5)
        overlap = ink & head_silhouette
        ties[name] = int(
            (abs(z[overlap] - depth[overlap]) < 0.00035 * model.height).sum()
        )
        composition[valid] = np.maximum(composition[valid], z[valid])
        world_parts[name] = (valid, ink, z, upper)
        if name.endswith(("_line", "_brow", "_iris")):
            ink_rgb = rgba[:, :3].astype(float)
            red = (ink_rgb[:, 0] - ink_rgb[:, 1] > 43) & (
                ink_rgb[:, 0] - ink_rgb[:, 2] > 35
            )
            part_source = ref.sample(pos)["source"].astype(float)
            match = (part_source[:, 0] - part_source[:, 1] > 35) & (
                part_source[:, 0] - part_source[:, 2] > 30
            )
            red_samples[name] = (phit, red, match)
    sides = {}
    for side in ("left", "right"):
        line = world_parts.get(side + "_line")
        iris = world_parts.get(side + "_iris")
        if line is None:
            sides[side] = {
                "fragments": 0,
                "excess_fragments": 0,
                "iris_above": 0,
                "upper_columns": 0,
            }
            continue
        shown = line[0] & (line[2] >= composition)
        upper = line[0] & line[3]
        # Intentional upper/lower ink and connected branches are independent.
        pieces = components(shown)
        unoccluded = components(line[1])
        above = (
            0 if iris is None else above_line(iris[0] & (iris[2] >= composition), upper)
        )
        sides[side] = {
            "fragments": pieces,
            "excess_fragments": max(0, pieces - unoccluded),
            "iris_above": above,
            "upper_columns": int(upper.any(0).sum()),
        }
    red_supported = 0
    red_unexplained = 0
    for name, (valid, red, match) in red_samples.items():
        layer = world_parts[name]
        visible = (layer[0] & (layer[2] >= composition))[valid]
        red_supported += int((visible & red & match).sum())
        red_unexplained += int((visible & red & ~match).sum())
    outside = {
        name: int((thing[0] & ~head_silhouette).sum())
        for name, thing in world_parts.items()
    }
    warm = rgb.astype(float)
    palette = (warm[:, 0] - warm[:, 1] > 45) & (warm[:, 0] - warm[:, 2] > 45)
    art = source["source"].astype(float)
    red_drawing = (art[:, 0] - art[:, 1] > 38) & (art[:, 0] - art[:, 2] > 38)
    domain = source["face"] & ~source["hair"] & ~source["white"]
    comparable = palette & domain
    unexplained = comparable & ~red_drawing & (np.linalg.norm(warm - art, axis=1) > 40)
    return {
        "view": zoom,
        "azimuth": yaw,
        "elevation": pitch,
        "gray_pixels": int(bad.sum()),
        "gray_islands": components(bad, 4),
        "part_outside": outside,
        "depth_tie_pixels": ties,
        "eyes": sides,
        "warm_supported": int((comparable & red_drawing).sum()),
        "warm_unexplained": int(unexplained.sum()),
        "red_parts_supported": red_supported,
        "red_parts_unexplained": red_unexplained,
        "flat_control": flat,
        "parts_hidden": hide_parts,
    }


def _triangle_distance_squared(points, patch):
    a, b, c = np.moveaxis(patch, -2, 0)
    base = points - a
    ab, ac = b - a, c - a
    normal = np.cross(ab, ac)
    area = (normal**2).sum(-1)
    dot = (base * normal).sum(-1)
    u = np.sum(np.cross(base, ac) * normal, axis=-1) / np.maximum(area, 1.0e-18)
    v = np.sum(np.cross(ab, base) * normal, axis=-1) / np.maximum(area, 1.0e-18)
    in_face = (u >= 0) & (v >= 0) & (u + v <= 1) & (area > 1.0e-18)
    distances = np.where(in_face, dot**2 / np.maximum(area, 1.0e-18), np.inf)
    for start, end in ((a, b), (a, c), (b, c)):
        edge = end - start
        d = points - start
        weight = np.clip(
            (d * edge).sum(-1) / np.maximum((edge * edge).sum(-1), 1.0e-18), 0, 1
        )
        distances = np.minimum(distances, ((d - edge * weight[..., None]) ** 2).sum(-1))
    return distances


def _near_triangles(points, mesh, tri, owner, x, y):
    """Use the neighbouring projected surface triangles to estimate true distance."""
    offsets = (
        (0, 0),
        (2, 0),
        (-2, 0),
        (0, 2),
        (0, -2),
        (4, 4),
        (-4, 4),
        (4, -4),
        (-4, -4),
    )
    h, w = owner.shape
    ids = np.column_stack(
        [owner[(y + dy).clip(0, h - 1), (x + dx).clip(0, w - 1)] for dx, dy in offsets]
    )
    patch = mesh[tri[ids.clip(0)]]
    distances = _triangle_distance_squared(points[:, None], patch)
    return np.sqrt(np.where(ids >= 0, distances, np.inf).min(1))


def _surface_distance(points, triangles):
    """Use triangle box lower bounds to find the exact closest skin for edited points."""
    if not len(triangles):
        return np.full(len(points), np.inf)
    lo = triangles.min(axis=1)
    hi = triangles.max(axis=1)
    result = np.empty(len(points))
    for index, point in enumerate(points):
        gaps = np.maximum(np.maximum(lo - point, point - hi), 0)
        bound = np.sum(gaps**2, axis=1)
        seed = int(bound.argmin())
        ceiling = _triangle_distance_squared(point, triangles[seed : seed + 1])[0]
        relevant = bound <= ceiling + 1.0e-16
        result[index] = _triangle_distance_squared(point, triangles[relevant]).min()
    return np.sqrt(result)


def _eligible_contacts(model, ref, *, outliers=False):
    cam = ref.cam
    head = model.head[0].xyz
    # Reuse the actual first-hit head, including the cut into the lids. Four
    # nearby samples must support a continuous depth before moving a vertex.
    owner, bary = fp.hits(cam, head, model.head_triangles)
    hit = owner >= 0
    tri = model.head_triangles[owner[hit]]
    old = np.full(owner.shape, np.nan)
    old[hit] = (head[tri, 2] * bary[hit]).sum(1)
    contacts = {}
    for name, layer in model.parts.items():
        xy = cam.project(layer.xyz)[:, :2]
        cell = np.floor(xy - 0.5).astype(int)
        x, y = cell.T
        inside = (x >= 0) & (x < cam.size - 1) & (y >= 0) & (y < cam.size - 1)
        px, py = x.clip(0, cam.size - 2), y.clip(0, cam.size - 2)
        corners = np.column_stack(
            [old[py + j, px + i] for i, j in ((0, 0), (1, 0), (0, 1), (1, 1))]
        )
        u, v = (xy - 0.5 - cell).T
        weights = np.column_stack(((1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v))
        depth = (corners * weights).sum(1)
        source = ref.sample(layer.xyz)
        verified = (
            inside
            & np.isfinite(depth)
            & (np.ptp(corners, axis=1) < 0.011 * model.height)
            & ~source["hair"]
        )
        if outliers:
            suspect = verified & (layer.xyz[:, 2] - depth > 0.006 * model.height)
            nearest = _near_triangles(
                layer.xyz[suspect],
                head,
                model.head_triangles,
                owner,
                px[suspect],
                py[suspect],
            )
            verified[suspect] &= nearest > 0.0038 * model.height
        contacts[name] = (depth, verified)
    return contacts


def measure_depth(model, ref):
    data = {}
    for name, (depth, valid) in _eligible_contacts(model, ref).items():
        values = model.parts[name].xyz[valid, 2] - depth[valid]
        data[name] = {
            "vertices": int(valid.sum()),
            "min_p95_max_mm": (np.quantile(values, [0, 0.95, 1]) * 1000).tolist()
            if len(values)
            else None,
            "behind_skin": int((values < 0).sum()),
        }
    return data


def _contact_mesh(model, ref):
    """Use eligible receiving triangles from true source-skin first hits."""
    head = model.head[0].xyz
    tri = model.head_triangles
    owner, weights = fp.hits(ref.cam, head, tri)
    visible = owner >= 0
    positions = (head[tri[owner[visible]]] * weights[visible, :, None]).sum(1)
    source = ref.sample(positions)
    rows = owner[visible]
    truth = (~source["hair"]) & (
        (np.ptp(source["bare"], axis=1) > 18) | source["white"]
    )
    count = np.bincount(rows, minlength=len(tri))
    votes = np.bincount(rows[truth], minlength=len(tri))
    subset = (votes > 0) & (votes >= 0.65 * count)
    return head, tri[subset]


def _receiving_triangles(model, ref):
    head, triangles = _contact_mesh(model, ref)
    return head[triangles]


def contact_file(model, ref, out):
    head, triangles = _contact_mesh(model, ref)
    np.savez(
        out,
        xyz=head,
        triangles=triangles,
        **{name: p.xyz for name, p in model.parts.items()},
    )
    return out


def frame_manifest(ref, selections=None):
    full, close = angles()
    grid = (
        selections
        if selections is not None
        else [("head", a, z) for a, z in full] + [("face", a, z) for a, z in close]
    )
    rows = []
    for kind, yaw, pitch in grid:
        centre, scale, shape = ref.frame(kind)
        rows.append(
            dict(
                name=frame_name(kind, yaw, pitch),
                azimuth=yaw,
                elevation=pitch,
                centre=centre.tolist(),
                scale=float(scale),
                shape=shape,
            )
        )
    return rows


def frame_name(kind, yaw, pitch):
    return f"{kind}_{yaw % 360:03d}_{pitch:+03d}"


def _all_views():
    head, face = angles()
    return [("head", a, z) for a, z in head] + [("face", a, z) for a, z in face]


def _uv_footprint(texture, uv):
    h, w = texture.shape[:2]
    x, y = np.floor(uv * [w, h] - 0.5).astype(int).T
    return np.column_stack(
        [
            ((y + j).clip(0, h - 1) * w + (x + i).clip(0, w - 1))
            for i, j in ((0, 0), (1, 0), (0, 1), (1, 1))
        ]
    )


def _colour_guards(model, ref, originals):
    """Cache only the observed skin domain, where a texture change can count."""
    for kind, yaw, pitch in _all_views():
        centre, scale, shape = ref.frame(kind)
        hit, positions, _, samples = head_view(
            model, centre, scale, shape, view_basis(yaw, pitch)
        )
        art = ref.sample(positions)
        eligible = art["face"] & ~art["hair"] & ~art["white"]
        if not eligible.any():
            continue
        addresses = np.flatnonzero(hit)[eligible]
        old = np.empty((len(addresses), 3), np.uint8)
        maps = []
        for j, (owner, uv, current) in enumerate(samples):
            member = eligible[owner]
            coords = uv[member]
            if not len(coords):
                continue
            takes = owner[eligible]
            if j in originals:
                old[takes] = _pixels(originals[j], coords)[:, :3]
                maps.append(
                    (j, takes, coords, _uv_footprint(model.head[j].texture, coords))
                )
            else:
                old[takes] = current[member]
        draw = art["source"][eligible]
        bare = art["bare"][eligible]
        count = np.ones(len(addresses), bool)
        omit = ~count
        base = colour_candidates(old, bare, draw, count, omit, omit)
        if not maps:
            continue

        def envelope(rgb, src=draw.astype(float)):
            pic = rgb.astype(float)
            return (
                (pic[:, 0] - pic[:, 1] > 45)
                & (pic[:, 0] - pic[:, 2] > 45)
                & ~((src[:, 0] - src[:, 1] > 38) & (src[:, 0] - src[:, 2] > 38))
                & (np.linalg.norm(pic - src, axis=1) > 40)
            )

        yield shape, addresses, old, maps, draw, bare, count, omit, base, envelope


def _guard_texture(model, ref, originals):
    if not originals:
        return
    guards = list(_colour_guards(model, ref, originals))
    for iteration in range(3):
        failures = set()
        for (
            shape,
            addresses,
            old,
            maps,
            draw,
            bare,
            count,
            omit,
            base,
            envelope,
        ) in guards:
            now = old.copy()
            for j, take, uv, _ in maps:
                now[take] = _pixels(model.head[j].texture, uv)[:, :3]
            gray = colour_candidates(now, bare, draw, count, omit, omit)
            pre = np.zeros(np.prod(shape), bool)
            pre[addresses] = base
            post = pre.copy()
            post[addresses] = gray
            split = components(post.reshape(shape), 4) > components(
                pre.reshape(shape), 4
            )
            conflict = (gray & ~base) | (envelope(now) & ~envelope(old))
            if split:
                _, prelabels, _, _ = cv2.connectedComponentsWithStats(
                    pre.reshape(shape).astype(np.uint8)
                )
                _, postlabels, stats, _ = cv2.connectedComponentsWithStats(
                    post.reshape(shape).astype(np.uint8)
                )
                source_labels = prelabels.ravel()[addresses]
                new_labels = postlabels.ravel()[addresses]
                for label in np.unique(source_labels[base]):
                    children = np.unique(new_labels[(source_labels == label) & gray])
                    if (stats[children, 4] >= 4).sum() > 1:
                        conflict |= (source_labels == label) & base & ~gray
            if not conflict.any():
                continue
            for j, take, _, texels in maps:
                blocked = np.unique(texels[conflict[take]])
                final = model.head[j].texture.reshape(-1, 4)
                original = originals[j].reshape(-1, 4)
                used = blocked[np.any(final[blocked] != original[blocked], axis=1)]
                if not len(used):
                    continue
                final[used] = original[used]
                failures.add(j)
        if not failures:
            return
    # Do not publish a texture with an unresolved view-dependent failure.
    for j in failures:
        model.head[j].texture[:] = originals[j]


def _part_regressions(first, second):
    result = set()
    for key in ("part_outside", "depth_tie_pixels"):
        for name, c in second[key].items():
            if c > first[key][name]:
                result.add(name)
    for side in ("left", "right"):
        a, b = first["eyes"][side], second["eyes"][side]
        if any(b[key] > a[key] for key in ("iris_above", "excess_fragments")):
            result.update((side + "_line", side + "_brow"))
    if second["red_parts_unexplained"] > first["red_parts_unexplained"]:
        result.update(
            name for name in second["part_outside"] if name.endswith(("_line", "_brow"))
        )
    return result


def _guard_parts(model, ref, old, changed):
    if not changed:
        return {}
    saved = {key: model.parts[key].xyz for key in changed}
    active = set(changed)
    rejected = {}
    # Screen-angle order starts with below and oblique views, where float is
    # most evident. Each candidate must also survive the remaining angles.
    grid = _all_views()
    grid.sort(key=lambda v: (v[2] != -25, v[0] != "face", abs(v[1]) % 90 == 0))
    originals = {}
    index = 0
    while active and index < len(grid):
        kind, yaw, pitch = key = grid[index]
        centre, scale, shape = ref.frame(kind)
        prepared = head_view(model, centre, scale, shape, view_basis(yaw, pitch))
        if key not in originals:
            for name in active:
                model.parts[name].xyz = old[name][0]
            originals[key] = audit_view(model, ref, kind, yaw, pitch, prepared=prepared)
            for name in active:
                model.parts[name].xyz = saved[name]
        second = audit_view(model, ref, kind, yaw, pitch, prepared=prepared)
        reject = _part_regressions(originals[key], second) & active
        for name in sorted(reject):
            xyz, index = old[name]
            model.parts[name].xyz = xyz
            model.parts[name].prim["attributes"]["POSITION"] = index
            rejected[name] = [kind, yaw, pitch]
            changed.pop(name)
        active -= reject
        # Restoring a plate can reveal a previously occluded defect in another.
        index = 0 if reject else index + 1
    return rejected


def repair_head(model, ref):
    """Correct visible gray bleed with source colour while vetoing any shared hair texels."""
    centre, scale, shape = ref.frame("face")
    votes = [[] for _ in model.head]
    denied = [[] for _ in model.head]
    for yaw, pitch in (
        (0, 0),
        (-45, 0),
        (45, 0),
        (0, -25),
        (-45, -25),
        (45, -25),
        (-45, 25),
        (45, 25),
    ):
        _, positions, _, samples = head_view(
            model, centre, scale, shape, view_basis(yaw, pitch)
        )
        source = ref.sample(positions)
        for i, (sel, uv, rgb) in enumerate(samples):
            refdata = {k: v[sel] for k, v in source.items()}
            chosen = colour_candidates(
                rgb,
                refdata["bare"],
                refdata["source"],
                refdata["face"],
                refdata["hair"],
                refdata["white"],
            )
            if model.head[i].name == "Skin_eye_uv":
                # Adjacent texels reconstruct intended sclera or its anti-aliasing.
                forbidden = refdata["white"] | refdata["hair"]
            else:
                forbidden = refdata["white"] | refdata["hair"] | ~refdata["face"]
            h, w = model.head[i].texture.shape[:2]
            coord = np.floor(uv * [w, h] - 0.5).astype(int)
            x, y = coord.T
            footprint = np.column_stack(
                [
                    ((y + j).clip(0, h - 1) * w + (x + k).clip(0, w - 1))
                    for k, j in ((0, 0), (1, 0), (0, 1), (1, 1))
                ]
            )
            denied[i].append(footprint[forbidden].ravel())
            if chosen.any():
                votes[i].append(
                    (
                        footprint[chosen].ravel(),
                        np.repeat(refdata["source"][chosen], 4, axis=0),
                    )
                )
    originals = {}
    for index, (layer, proof, blocked) in enumerate(zip(model.head, votes, denied)):
        if not proof:
            continue
        texels, pigment = map(np.concatenate, zip(*proof))
        proof_ok = ~np.isin(texels, np.unique(np.concatenate(blocked)))
        available, inv = np.unique(texels[proof_ok], return_inverse=True)
        if not len(available):
            continue
        weights = np.bincount(inv)
        desired = np.column_stack(
            [np.bincount(inv, weights=pigment[proof_ok, k]) / weights for k in range(3)]
        )
        rgba = layer.texture.reshape(-1, 4)
        original = rgba[available, :3].astype(float)
        # Mixed bilinear neighbours may still be genuine warm skin.
        change = (np.ptp(original, axis=1) < 27) & (
            np.linalg.norm(original - desired, axis=1) > 24
        )
        if change.any():
            originals[index] = layer.texture.copy()
            rgba[available[change], :3] = np.rint(desired[change]).astype(np.uint8)
    _guard_texture(model, ref, originals)
    edits = {}
    for index, prior in originals.items():
        layer = model.head[index]
        edited = int(np.any(layer.texture != prior, axis=2).sum())
        if edited:
            model.update_texture(layer)
            edits[layer.name] = edited
    return edits


def repair_plates(model, ref):
    edits = {}
    skin = None
    for name, (depth, verified) in _eligible_contacts(
        model, ref, outliers=True
    ).items():
        if not name.endswith(("_line", "_brow")):
            continue
        layer = model.parts[name]
        floor = 0.0021 * model.height
        threshold = 0.0060 * model.height
        revised = relieve_depth(layer.xyz, depth, verified, floor, threshold)
        change = np.flatnonzero(revised[:, 2] != layer.xyz[:, 2])
        if not len(change):
            continue
        if skin is None:
            skin = _receiving_triangles(model, ref)
        old = layer.xyz[change]
        xy = ref.cam.project(old)[:, :2]
        target = 0.36 * revised[change, 2] + 0.64 * old[:, 2]
        proposed = ref.cam.at_depth(xy, target)
        old_gap = _surface_distance(old, skin)
        new_gap = _surface_distance(proposed, skin)
        closer = (new_gap < old_gap) & (new_gap >= 0.00035 * model.height)
        if closer.any():
            result = layer.xyz.copy()
            result[change[closer]] = proposed[closer]
            model.update_position(layer, result)
            edits[name] = int(closer.sum())
    return edits


def inspect(model, ref):
    full, close = angles()
    return [
        audit_view(model, ref, zoom, yaw, pitch)
        for zoom, grid in (("head", full), ("face", close))
        for yaw, pitch in grid
    ]


def worst(rows):
    """A top three per metric avoids comparing different defects in one scale."""

    def values(row):
        return dict(
            gray=row["gray_pixels"],
            outside=sum(row["part_outside"].values()),
            iris_above=sum(eye["iris_above"] for eye in row["eyes"].values()),
            fragments=sum(eye["excess_fragments"] for eye in row["eyes"].values()),
            ties=sum(row["depth_tie_pixels"].values()),
            warm=row["warm_unexplained"],
        )

    keys = list(values(rows[0]))
    return {
        key: [
            {
                "view": r["view"],
                "azimuth": r["azimuth"],
                "elevation": r["elevation"],
                "value": values(r)[key],
            }
            for r in sorted(rows, key=lambda x: values(x)[key], reverse=True)[:3]
        ]
        for key in keys
    }


def process(path, original, bare, evidence, fov, *, repair=True, all_angles=True):
    model = Model(path)
    model._head_cache = {}
    ref = Reference(original, bare, evidence, model, fov)
    proof = measure_depth(model, ref)
    edit = {}
    if repair:
        old = {
            key: (layer.xyz, layer.prim["attributes"]["POSITION"])
            for key, layer in model.parts.items()
        }
        edit = dict(texture=repair_head(model, ref), parts=repair_plates(model, ref))
        rejected = _guard_parts(model, ref, old, edit["parts"])
        if any(edit.values()):
            model.writer.save(path)
        edit["rejected_parts"] = rejected
    rows = inspect(model, ref) if all_angles else []
    return dict(
        repair=edit,
        ray_clearance_before=proof,
        ray_clearance_after=measure_depth(model, ref),
        angles=rows,
        worst=worst(rows) if rows else {},
    )
