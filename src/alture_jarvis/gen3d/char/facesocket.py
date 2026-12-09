# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0
"""Ray-preserving edits on a front-baked head, in the calibrated cutout frame."""

import numpy as np
from PIL import Image
from . import carve, color, faceparts as fp, parts


def blur(field, sigma):
    radius = max(1, int(np.ceil(3 * sigma)))
    k = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    k /= k.sum()

    def horizontal(row):
        return np.convolve(np.pad(row, radius, mode="edge"), k, mode="valid")

    result = np.apply_along_axis(horizontal, 1, field)
    return np.apply_along_axis(horizontal, 0, result)


def smoothstep(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def socket_weight(opening):
    """Taper across the observed rim, with a full-depth floor inside the aperture."""
    if not opening.any():
        return np.zeros(opening.shape)
    width = np.ptp(np.where(opening)[1]) + 1
    return smoothstep(blur(opening.astype(float), max(1.8, width * 0.065)))


def toon_gain(normals, skin, light=(-0.46, 0.67, 0.58)):
    direction = np.asarray(light, float)
    direction /= np.linalg.norm(direction)
    t = smoothstep((np.asarray(normals) @ direction + 0.15) / 0.30)
    # Warm cool-channel attenuation, expressed as a linear-light multiplier.
    shadow = np.array([0.84, 0.77, 0.72])
    return 1 - np.asarray(skin)[..., None] * (1 - t[..., None]) * (1 - shadow)


def filtered_depth(z, skin, sigma):
    w = blur(skin.astype(float), sigma)
    return blur(np.where(skin, z, 0), sigma) / np.maximum(w, 1.0e-8)


def section_curvature(u, v, height):
    """Signed curvature of a metric plane section, in inverse head heights."""
    du, dv = np.gradient(u, axis=0), np.gradient(v, axis=0)
    ddu, ddv = np.gradient(du, axis=0), np.gradient(dv, axis=0)
    return (
        height * (du * ddv - dv * ddu) / np.maximum((du * du + dv * dv) ** 1.5, 1.0e-18)
    )


def tracks(z, skin, line, opening, height, cam=None):
    """Pairs (source row, groove row, column, positive transverse curvature × H).

    Trace the ink run adjoining each upper/lower aperture edge. Look for a
    concave local maximum along the transverse section, independently of ink.
    """
    if not line.any():
        return np.empty((0, 4))
    y, x = np.where(line)
    span = int(np.ptp(x) + 1)
    band = max(4, round(0.09 * span))
    pad = band + 14
    x0, x1 = max(0, x.min() - pad), min(z.shape[1], x.max() + pad + 1)
    y0, y1 = max(0, y.min() - pad), min(z.shape[0], y.max() + pad + 1)
    local = np.s_[y0:y1, x0:x1]
    valid = skin[local]
    zz = filtered_depth(z[local], valid, max(1, span * 0.014))
    if cam is None:
        cam = fp.Camera(len(z))
    row, col = np.ogrid[y0:y1, x0:x1]
    focal = cam.size * cam.dist
    # A column of camera rays lies in a plane. Use orthonormal coordinates
    # in that plane so grazing depths cannot masquerade as high curvature.
    u = (row + 0.5 - cam.size / 2) * (cam.dist - zz) / focal
    v = zz * np.sqrt(1 + ((col + 0.5 - cam.size / 2) / focal) ** 2)
    curve = section_curvature(u, v, height)
    support = valid.copy()
    for shift in (-2, -1, 1, 2):
        support &= np.roll(valid, shift, axis=0)
    rows = []
    for col in np.unique(x):
        ink = np.flatnonzero(line[:, col] & skin[:, col])
        if not len(ink):
            continue
        groups = np.split(ink, np.flatnonzero(np.diff(ink) > 1) + 1)
        op = np.flatnonzero(opening[:, col])
        if len(op):
            groups = list(
                {
                    (int(g[0]), int(g[-1])): g
                    for g in [
                        min(groups, key=lambda g: np.min(abs(g - b)))
                        for b in (op[0], op[-1])
                    ]
                }.values()
            )
        for g in groups:
            center = int(np.rint(np.median(g)))
            cx = col - x0
            indices = np.arange(
                max(1, center - y0 - band), min(len(zz) - 1, center - y0 + band + 1)
            )
            a = curve[:, cx]
            peaks = indices[
                (a[indices] > 0.5)
                & (a[indices] >= a[indices - 1])
                & (a[indices] > a[indices + 1])
                & support[indices, cx]
            ]
            if len(peaks):
                peak = peaks[np.argmax(a[peaks])]
                rows.append((center, int(peak + y0), col, a[peak]))
    return np.asarray(rows, float).reshape(-1, 4)


def shift_field(trace, shape, span):
    """Limit travel and blend neighbouring correspondences before moving a plate."""
    votes = np.zeros(shape)
    counts = np.zeros(shape)
    for y, gy, x, _ in trace:
        y, x = int(y), int(x)
        rad = max(3, round(span * 0.035))
        lo, hi = max(0, y - rad), min(shape[0], y + rad + 1)
        w = 1 - abs(np.arange(lo, hi) - y) / (rad + 1)
        votes[lo:hi, x] += w * np.clip(gy - y, -span * 0.026, span * 0.026)
        counts[lo:hi, x] += w
    den = blur(counts, 1.4)
    num = blur(votes, 1.4)
    # Limit how far a stroke can leave its source texels. A wider move is
    # closer to the groove but loses substantial frontal line coverage.
    return np.clip(num / np.maximum(0.4, den), -0.006 * span, 0.006 * span)


def bend_plate(cam, surface, key, cy, cx, points, normals):
    shift = surface.get("groove_shift", {}).get(key)
    if shift is None:
        return points, normals
    ys = np.minimum(cy, cam.size - 1)
    xs = np.minimum(cx, cam.size - 1)
    target = np.clip(cy + shift[ys, xs], 0, cam.size)
    lo = np.floor(target).astype(int)
    hi = np.minimum(lo + 1, cam.size)
    t = target - lo
    skin = surface["valid"] & surface["connected"] & ~surface["hair"]
    valid = (
        skin[np.minimum(lo, cam.size - 1), xs] & skin[np.minimum(hi, cam.size - 1), xs]
    )
    valid &= surface["corner_skin"][lo, cx] & surface["corner_skin"][hi, cx]
    zz = (1 - t) * surface["points"][lo, cx, 2] + t * surface["points"][hi, cx, 2]
    valid &= abs(zz - points[:, 2]) < surface["height"] * 0.009
    n = carve._unit_vectors(
        (1 - t[:, None]) * surface["normals"][lo, cx]
        + t[:, None] * surface["normals"][hi, cx]
    )
    bent = cam.at_depth(np.column_stack((cx, target)), zz)
    ray = carve._unit_vectors(np.array([0, 0, cam.dist]) - bent)
    valid &= (ray * n).sum(1) > 0.25
    return np.where(valid[:, None], bent, points), np.where(valid[:, None], n, normals)


def eyes(masks):
    for side in ("left", "right"):
        opening = np.logical_or.reduce(
            [masks[side + "_" + k] for k in ("white", "iris", "highlight")]
        )
        yield side + "_line", opening, masks[side + "_line"]


def geometry(mesh, cam, surface, masks, route, depth):
    p = mesh.positions
    height = surface["height"]
    z = surface["depth"]
    visible = surface["valid"] & surface["connected"] & ~surface["hair"]
    delta = np.zeros(z.shape)
    for _, opening, line in eyes(masks):
        area = opening | line
        if not area.any():
            continue
        x0, y0, x1, y1 = fp.bounds(area)
        span = x1 - x0
        pad = max(14, round(span * 0.23))
        loc = np.s_[
            max(0, y0 - pad) : min(len(z), y1 + pad),
            max(0, x0 - pad) : min(len(z), x1 + pad),
        ]
        field = -depth * height * socket_weight(opening[loc])
        if route == "fill":
            # Inpaint only local depressions. The broad socket and convex lid remain.
            smooth = filtered_depth(z[loc], visible[loc], max(2, span * 0.04))
            near = blur(line[loc].astype(float), max(1, span * 0.027))
            field += np.clip(smooth - z[loc], 0, 0.005 * height) * smoothstep(
                near / 0.34
            )
        delta[loc] += field * visible[loc]
    screen = cam.project(p)[:, :2]
    x, y = np.floor(screen).astype(int).T
    x = x.clip(0, cam.size - 1)
    y = y.clip(0, cam.size - 1)
    # A visible triangle vote prevents edits leaking onto a second overlapping sheet.
    allowed = np.zeros(len(p), bool)
    ids = np.unique(surface["owner"][visible & (abs(delta) > 1.0e-9)])
    if len(ids):
        allowed[mesh.faces[ids].ravel()] = True
    # Merge exactly coincident seam duplicates before moving geometry.
    _, inv = np.unique(p, axis=0, return_inverse=True)
    inv = inv.ravel()
    allowed = np.bincount(inv, weights=allowed)[inv] > 0
    displacement = np.where(
        allowed & (abs(z[y, x] - p[:, 2]) < 0.006 * height), delta[y, x], 0
    )
    changed = p.copy()
    use = abs(displacement) > 1.0e-9
    changed[use] = cam.at_depth(screen[use], p[use, 2] + displacement[use])
    return changed


def normals_at(p, faces):
    _, inv = np.unique(p, axis=0, return_inverse=True)
    inv = inv.ravel()
    n = np.zeros((inv.max() + 1, 3))
    fn = np.cross(p[faces[:, 1]] - p[faces[:, 0]], p[faces[:, 2]] - p[faces[:, 0]])
    for col in faces.T:
        np.add.at(n, inv[col], fn)
    return carve._unit_vectors(n)[inv]


def prepare(head, original, bare, cam, out, route, depth, lighting):
    if (
        route not in ("keep", "align", "fill")
        or depth not in (0, 0.01, 0.02)
        or lighting not in ("unlit", "toon")
    ):
        raise ValueError("unknown socket variant")
    a = np.asarray(Image.open(original).convert("RGBA"))
    b = np.asarray(Image.open(bare).convert("RGBA"))
    masks, _, _ = fp.separate(a, b, whole=True)
    mat = fp.ts.Material(head)
    mesh = mat.mesh
    surf = fp._surface(mat, cam, masks, b, whole=True)
    p = geometry(mesh, cam, surf, masks, route, depth)
    doc = fp._Output(head)
    if (
        len(doc.doc["meshes"]) != 1
        or len(doc.doc["meshes"][0]["primitives"]) != 1
        or any(
            not np.allclose(fp.glb._node_matrix(n), np.eye(4)) for n in doc.doc["nodes"]
        )
    ):
        raise ValueError("socket needs a single mesh in the Pixal grid")
    prim = doc.doc["meshes"][0]["primitives"][0]
    normal = normals_at(p, mesh.faces)
    if not np.array_equal(p, mesh.positions):
        prim["attributes"]["POSITION"] = doc.accessor(p, "VEC3", "<f4", 5126)
        prim["attributes"]["NORMAL"] = doc.accessor(normal, "VEC3", "<f4", 5126)
    material = doc.doc["materials"][prim["material"]]
    material.setdefault("extensions", {})["KHR_materials_unlit"] = {}
    sample = (
        parts.masks(Image.fromarray(a))["skin"]
        & surf["valid"]
        & ~np.logical_or.reduce(list(masks.values()))
    )
    Image.fromarray(sample).save(out / "skin_sample.png")
    if lighting == "toon":
        doc.save(out / "socket_unlit.glb")
        # Bake the two-band ramp into UV albedo so ordinary GLB viewers and the
        # Blender CPU reimport display the same fixed character-space light.
        tex = mat.base.copy()
        h, w = tex.shape[:2]
        owner, bary = fp.ts.raster(
            np.column_stack((mesh.uv * [w, h] - 0.5, np.zeros(len(p)))),
            mesh.faces,
            (h, w),
        )
        y, x = np.where(owner >= 0)
        ids = mesh.faces[owner[y, x]]
        weights = bary[y, x, :, None]
        pos = (p[ids] * weights).sum(1)
        xy = cam.project(pos)[:, :2].astype(int).clip(0, cam.size - 1)
        sx, sy = xy.T
        skin = sample[sy, sx] & (
            abs(surf["depth"][sy, sx] - pos[:, 2]) < 0.018 * surf["height"]
        )
        n = carve._unit_vectors((normal[ids] * weights).sum(1))
        gain = toon_gain(n, skin)
        tex[y, x] = np.rint(
            255 * color.srgb(color.linear(tex[y, x] / 255) * gain)
        ).astype(np.uint8)
        doc.replace_skin_colour(mat, tex)
    path = out / "socket_head.glb"
    doc.save(path)
    return path, dict(
        route=route,
        depth=depth,
        lighting=lighting,
        moved=int(np.any(p != mesh.positions, axis=1).sum()),
        max_move_pct=float(
            100 * np.linalg.norm(p - mesh.positions, axis=1).max() / surf["height"]
        ),
    )


def measure(out, original, head, cam):
    """Compare the actual exported line centres to independently traced skin curvature."""
    mesh = fp.glb.read_glb(head)
    p = mesh.positions
    owner, bary = fp.hits(cam, p, mesh.faces)
    valid = owner >= 0
    depth = (p[mesh.faces[owner.clip(0)], 2] * bary).sum(2)
    labels = np.unpackbits(
        np.frombuffer((out / "skin_faces.bin").read_bytes(), np.uint8)
    )
    skin = valid & labels[owner.clip(0)].astype(bool)
    ids = np.asarray(Image.open(out / "source_ids.png"))
    table = {}
    samples = []
    height = np.ptp(p[:, 1])
    doc, blob = fp.glb._chunks((out / "faceparts.glb").read_bytes())
    for key, opening, line in eyes({k: ids == i for i, k in enumerate(fp.NAMES, 1)}):
        trace = tracks(depth, skin, line, opening, height, cam)
        item = next((n for n in doc["nodes"] if n.get("name") == key), None)
        if item is None or not len(trace):
            continue
        prim = doc["meshes"][item["mesh"]]["primitives"][0]
        pos = fp.glb._accessor(doc, blob, prim["attributes"]["POSITION"])
        uv = np.rint(
            fp.glb._accessor(doc, blob, prim["attributes"]["TEXCOORD_0"]) * cam.size
        ).astype(int)
        # Only compare a source pixel if its quad actually survived first-hit rejection.
        indices = fp.glb._accessor(doc, blob, prim["indices"]).ravel().reshape(-1, 3)
        first = indices[: len(indices) // 2]
        loc = uv[first[:, 0]]
        lookup = {int(y) * cam.size + int(x): idx for idx, (x, y) in enumerate(loc)}
        for y, gy, x, strength in trace:
            y, gy, x = map(int, (y, gy, x))
            idx = lookup.get(y * cam.size + x)
            if idx is None:
                continue
            # The shared diagonal runs from top right to bottom left.
            centre = (pos[first[idx, 1]].astype(float) + pos[first[idx, 2]]) / 2
            groove = cam.at_depth(
                np.array([[x + 0.5, gy + 0.5]]), np.array([depth[gy, x]])
            )[0]
            samples.append((centre, groove, strength))
    lo, hi = mesh.bbox
    ctr = (lo + hi) / 2
    scale = cam.size / (max(hi - lo) * 1.1)
    for angle in (0, 40, 320):
        r = np.deg2rad(angle)

        def project(pts):
            x, y, z = (pts - ctr).T
            return np.column_stack(
                (
                    (x * np.cos(r) - z * np.sin(r)) * scale + cam.size / 2,
                    -y * scale + cam.size / 2,
                    x * np.sin(r) + z * np.cos(r),
                )
            )

        distances = []
        strengths = []
        if samples:
            a, b, strength = zip(*samples)
            view = project(p)
            view[:, :2] -= 0.5
            hit, weight = fp.ts.raster(view, mesh.faces, (cam.size, cam.size))
            z = (view[mesh.faces[hit.clip(0)], 2] * weight).sum(2)
            pa, pb = project(np.array(a)), project(np.array(b))
            ok = np.ones(len(pa), bool)
            for points in (pa, pb):
                x, y = np.floor(points[:, :2]).astype(int).T
                ok &= (hit[y, x] >= 0) & (z[y, x] - points[:, 2] <= 0.003 * height)
            distances = np.linalg.norm(pa[ok, :2] - pb[ok, :2], axis=1)
            strengths = np.asarray(strength)[ok]
        table[str(angle)] = dict(
            n=len(distances),
            mean_px=float(np.mean(distances)) if len(distances) else None,
            p90_px=float(np.percentile(distances, 90)) if len(distances) else None,
            mean_curvature=float(np.mean(strengths)) if len(distances) else None,
        )
    ref = np.asarray(Image.open(original).convert("RGB"), float) / 255
    pic = np.asarray(Image.open(out / "pixal.png").convert("RGBA"))
    skin = np.asarray(Image.open(out / "skin_sample.png"), bool) & (pic[..., 3] > 127)
    luma = np.array([0.2126, 0.7152, 0.0722])
    original_y = (ref @ luma)[skin]
    y = (pic[..., :3] / 255 @ luma)[skin]
    diff = y - original_y
    dark = original_y <= np.percentile(original_y, 25)
    return dict(
        groove=table,
        skin_pixels=len(diff),
        brightness_delta=float(diff.mean()),
        brightness_mae=float(abs(diff).mean()),
        shadow_delta=float(diff[dark].mean()),
    )
