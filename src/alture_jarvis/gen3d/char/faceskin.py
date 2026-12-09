# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Repair the receiving skin in the calibrated frontal camera. Distances are source pixels."""

import copy

import cv2
import numpy as np
from PIL import Image

from . import faceparts as fp


def expand(mask, radius):
    n = 2 * int(radius) + 1
    return (
        cv2.dilate(
            mask.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n))
        )
        > 0
    )


def aperture(white, disk, line):
    """Fill the single opening between the inner rims; a broken lid must not split the eyeball."""
    evidence = white | disk
    n, labels, stats, _ = cv2.connectedComponentsWithStats(
        expand(evidence, 1).astype(np.uint8)
    )
    result = np.zeros_like(white)
    if n < 2:
        return result
    group = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
    evidence = evidence & (labels == group)
    cols = np.flatnonzero(evidence.any(0))
    if not len(cols):
        return result
    lo = np.array([np.flatnonzero(evidence[:, c])[0] for c in cols])
    hi = np.array([np.flatnonzero(evidence[:, c])[-1] for c in cols])
    cs = np.arange(cols[0], cols[-1] + 1)
    top = np.interp(cs, cols, lo)
    bottom = np.interp(cs, cols, hi)
    for x, t, b in zip(cs, top, bottom):
        t, b = round(t), round(b)
        # The first traced ink coming from inside limits the white on either side.
        mid = (t + b) // 2
        up = np.flatnonzero(line[t:mid, x])
        down = np.flatnonzero(line[mid + 1 : b + 1, x])
        if up.size:
            t += int(up[-1]) + 1
        if down.size:
            b = mid + int(down[0])
        result[t : b + 1, x] = True
    return result


def lid_contour(opening, disk):
    """Fit continuous inner lid edges, retaining enough backing for the observed moving disk."""
    cols = np.flatnonzero(opening.any(0))
    if len(cols) < 4:
        raise ValueError("눈꺼풀 안쪽 곡선 근거 부족")
    lo = np.array([np.flatnonzero(opening[:, x])[0] for x in cols], float) - 0.5
    hi = np.array([np.flatnonzero(opening[:, x])[-1] for x in cols], float) + 0.5
    t = (cols - cols.mean()) / np.ptp(cols)
    kernel = max(1.0, len(cols) * 0.065)

    def filtered(raw):
        weights = np.ones(len(cols))
        for _ in range(4):
            guess = np.polyval(np.polyfit(t, raw, 3, w=weights), t)
            residual = raw - guess
            weights = 1 / np.maximum(
                1, abs(residual) / max(1.0, np.median(abs(residual)))
            )
        local = cv2.GaussianBlur(residual.clip(-3, 3)[None, :], (0, 0), kernel)[0]
        return guess + local

    top, bottom = filtered(lo), filtered(hi)
    # Spread the minimum adjustment over several columns; short label spikes cannot
    # introduce a one-texel stair at the edge of the moving iris.
    for col in np.flatnonzero(disk[:, cols].any(0)):
        y = np.flatnonzero(disk[:, cols[col]])
        influence = np.exp(-0.5 * ((cols - cols[col]) / kernel) ** 2)
        top -= max(0, top[col] - (y[0] - 0.5)) * influence
        bottom += max(0, y[-1] + 0.5 - bottom[col]) * influence
    mid = (top + bottom) * 0.5
    return (
        np.r_[cols[0] - 0.5, cols, cols[-1] + 0.5],
        np.r_[mid[0], top, mid[-1]],
        np.r_[mid[0], bottom, mid[-1]],
    )


def coverage(curves, crop, scale):
    x0, y0, x1, y1 = crop
    x = x0 + (np.arange((x1 - x0) * scale) + 0.5) / scale - 0.5
    y = y0 + (np.arange((y1 - y0) * scale) + 0.5) / scale - 0.5
    alpha = np.zeros((len(y), len(x)), np.float32)
    for cols, top, bottom in curves:
        ok = (x >= cols[0]) & (x <= cols[-1])
        t = np.interp(x[ok], cols, top)
        b = np.interp(x[ok], cols, bottom)
        alpha[:, ok] = np.maximum(
            alpha[:, ok],
            (
                np.minimum(y[:, None] + 0.5 / scale, b)
                - np.maximum(y[:, None] - 0.5 / scale, t)
            ).clip(0, 1 / scale)
            * scale,
        )
    return alpha


def eye_colour(rgb, white, opening):
    """Fit continuous shaded sclera to neutral lobe samples, including behind the iris."""
    donors = white & opening
    y, x = np.where(donors)
    if not len(x):
        raise ValueError("눈 안쪽에 흰자 표본 없음")
    c = rgb[y, x].astype(float)
    chroma = c - c.mean(1, keepdims=True)
    prototype = np.median(chroma[c.mean(1) >= np.median(c.mean(1))], axis=0)
    err = np.linalg.norm(chroma - prototype, axis=1)
    keep = err <= max(4.0, min(16.0, 2.5 * np.median(err) + 2))
    if not keep.any():
        raise ValueError("흰자 색을 눈동자 색과 분리할 수 없음")
    y, x, c = y[keep], x[keep], c[keep]
    ox, oy = x.mean(), y.mean()
    w, h = max(1, np.ptp(x)), max(1, np.ptp(y))

    def basis(x, y):
        u, v = (x - ox) / w, (y - oy) / h
        return np.column_stack((np.ones(len(x)), u, v, u * v, u * u, v * v))

    A = basis(x, y)
    weights = np.ones(len(x))
    for _ in range(4):
        model = np.linalg.lstsq(A * weights[:, None], c * weights[:, None], rcond=1e-6)[
            0
        ]
        resid = np.linalg.norm(A @ model - c, axis=1)
        weights = 1 / np.maximum(1, resid / max(4, np.median(resid) * 1.5))
    ty, tx = np.where(opening)
    out = rgb.copy()
    out[ty, tx] = np.rint(
        np.clip(basis(tx, ty) @ model, *np.percentile(c, [2, 98], axis=0))
    ).astype(np.uint8)
    return out


def contamination(render, skin, foreign, domain):
    """Closest of local material references, with a margin for indistinguishable pigments."""
    render = np.asarray(render, dtype=float)
    a = np.linalg.norm(render - skin, axis=2)
    b = np.linalg.norm(render - foreign, axis=2)
    return (
        domain
        & (b + 6 < a)
        & (b < 0.67 * np.linalg.norm(np.asarray(skin, float) - foreign, axis=2))
    )


def _lobe_tracks(a, b):
    """Find recurring rows where changed bright lobes enclose a contrasting disk."""
    rgb, bare = a[..., :3].astype(np.float32), b[..., :3].astype(np.float32)
    light = rgb.mean(axis=2)
    delta = np.max(abs(rgb - bare), axis=2)
    changed = (delta > 17) & (a[..., 3] > 127) & (b[..., 3] > 127)
    pale = (
        changed
        & (light > 108)
        & (np.ptp(rgb, axis=2) < np.minimum(53, 0.71 * np.ptp(bare, axis=2) + 4))
    )
    pale = cv2.morphologyEx(
        pale.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)
    )
    _, lobes = cv2.connectedComponents(pale)
    _, width = pale.shape
    votes = np.zeros_like(pale)
    spans = {}
    for y, row in enumerate(pale):
        edges = np.flatnonzero(np.diff(np.pad(row, (1, 1))))
        runs = edges.reshape(-1, 2)
        for (left, inner_left), (inner_right, right) in zip(runs[:-1], runs[1:]):
            gap = inner_right - inner_left
            if min(inner_left - left, right - inner_right) < 0.007 * width:
                continue
            if not (
                0.017 * width < gap < 0.086 * width
                and 0.05 * width < right - left < 0.18 * width
            ):
                continue
            core = np.s_[y, inner_left:inner_right]
            if np.count_nonzero(changed[core]) < 0.80 * gap:
                continue
            flank = min(
                np.median(light[y, left:inner_left]),
                np.median(light[y, inner_right:right]),
            )
            if np.quantile(light[core], 0.60) > flank - 27:
                continue
            x = (inner_left + inner_right) // 2
            votes[y, x] = 1
            spans[y, x] = (left, inner_left, inner_right, right)
    k = 2 * max(2, round(0.009 * width)) + 1
    n, groups = cv2.connectedComponents(cv2.dilate(votes, np.ones((k, k), np.uint8)))
    tracks = []
    for group in range(1, n):
        y, x = np.where((votes != 0) & (groups == group))
        if len(np.unique(y)) < 0.011 * width:
            continue
        edges = np.asarray([spans[h, w] for h, w in zip(y, x)])
        extent = np.median(edges[:, 3] - edges[:, 0])
        tracks.append((np.median(x), np.median(y), extent, y, edges))
    return tracks, lobes, changed, light


def _eye_from_track(track, lobes, changed, light, art, bare):
    cx, cy, width, rows, edges = track
    yy, xx = np.ogrid[: light.shape[0], : light.shape[1]]
    # Ignore pale branches that contributed no supported flank to the gap.
    donors = np.r_[lobes[rows, edges[:, 1] - 1], lobes[rows, edges[:, 2]]]
    counts = np.bincount(donors)
    ids = np.flatnonzero(counts >= max(4, len(rows) * 0.14))
    white = np.isin(lobes, ids[ids != 0])
    white &= (abs(yy - cy) < 0.51 * width) & (abs(xx - cx) < 0.71 * width)
    if white.sum() < max(10, width * 0.5):
        return None
    wy, wx = np.where(white)
    if not (np.any(wx < cx - 0.12 * width) and np.any(wx > cx + 0.12 * width)):
        return None
    # Trace the two inner arcs. The observed pale lobes bound the pigment at
    # their common rows even for brown or bright saturated irises.
    xleft = np.quantile(edges[:, 1], 0.22)
    xright = np.quantile(edges[:, 2], 0.78)
    ry = (np.quantile(wy, 0.99) - np.quantile(wy, 0.01) + 2) * 0.58
    vertical = np.clip((yy - (np.quantile(wy, 0.56) - 0.10 * ry)) / max(1, ry), -2, 2)
    middle = (xleft + xright) * 0.5
    rx = (xright - xleft) * 0.53
    disk = (((xx - middle) / rx) ** 2 + vertical**2 < 1.06) & changed & ~white
    for y, (_, l, r, _) in zip(rows, edges):
        disk[y, l:r] |= changed[y, l:r] & ~white[y, l:r]
    domain = aperture(white, disk, np.zeros_like(disk))
    disk &= domain
    if disk.sum() < width:
        return None
    columns = np.flatnonzero(domain.any(axis=0))
    top = np.argmax(domain[:, columns], axis=0)
    bottom = light.shape[0] - 1 - np.argmax(domain[::-1, columns], axis=0)
    geom = dict(
        xs=columns, top=top, bottom=bottom, height=float(np.ptp(bottom - top) + 1)
    )
    glint = fp._glints(art[..., :3], geom, disk, changed)
    dark = bare[..., :3].mean(2) - light > 23
    liner = expand(domain, max(2, round(width * 0.073))) & changed & dark & ~domain
    # Retain a distinct brow above the opening, including light brows on dark skin.
    detached = changed & ~expand(domain, 2) & (abs(xx - cx) < 0.74 * width)
    detached &= (yy < wy.min() - 0.08 * width) & (yy > wy.min() - 0.82 * width)
    brows = []
    for y, x in fp.fx.clusters(detached):
        if np.ptp(x) > 0.48 * width and np.ptp(x) > 1.65 * max(1, np.ptp(y)):
            brows.append((y, x))
    brow = np.zeros_like(white)
    if brows:
        y, x = max(brows, key=lambda c: len(c[1]))
        brow[y, x] = True
    return dict(
        white=white & domain & ~glint,
        iris=disk & ~glint,
        highlight=glint,
        line=liner,
        brow=brow,
    )


def recover_pair(a, b):
    """Recover only independently observed eyes with a compatible bilateral layout."""
    tracks, lobes, changed, light = _lobe_tracks(a, b)
    pairs = []
    for i, left in enumerate(tracks):
        for j, right in enumerate(tracks):
            dx = right[0] - left[0]
            scale = (left[2] + right[2]) / 2
            if (
                1.35 * scale < dx < 3.6 * scale
                and abs(left[1] - right[1]) < 0.24 * scale
                and 0.69 < left[2] / right[2] < 1.46
            ):
                pairs.append((min(len(left[3]), len(right[3])), i, j))
    for _, i, j in sorted(pairs, reverse=True):
        eyes = [_eye_from_track(tracks[k], lobes, changed, light, a, b) for k in (i, j)]
        if all(eye is not None for eye in eyes):
            return {
                side + "_" + key: value
                for side, eye in zip(("left", "right"), eyes)
                for key, value in eye.items()
            }
    return None


def validate_eyes(masks, a, b):
    """Require bilateral original-minus-bare evidence before reusing the existing eye locations."""
    diff = np.max(abs(a[..., :3].astype(int) - b[..., :3]), axis=2)
    changed = (diff > 45) & (a[..., 3] > 127) & (b[..., 3] > 127)
    _, lab, st, ct = cv2.connectedComponentsWithStats(changed.astype(np.uint8))
    cand = [
        i
        for i, (_, _, w, h, n) in enumerate(st)
        if i and w > 1.1 * h and w < 4 * h and n > 0.20 * w * h
    ]
    pairs = [
        (min(st[i, 4], st[j, 4]), i, j)
        for i in cand
        for j in cand
        if ct[i, 0] < ct[j, 0]
        and abs(ct[i, 1] - ct[j, 1]) < 0.35 * max(st[i, 3], st[j, 3])
        and 0.65 < st[i, 2] / st[j, 2] < 1.55
        and st[i, 2] < ct[j, 0] - ct[i, 0] < 4 * st[i, 2]
    ]
    if not pairs:
        raise ValueError("좌우에서 지워진 눈 한 쌍을 확인할 수 없음")
    _, i, j = max(pairs)
    changed_anchor = False
    for side, idx in zip(("left", "right"), (i, j)):
        region = lab == idx
        white = masks[side + "_white"]
        if (white & expand(region, 4)).sum() > 0.60 * max(1, white.sum()) and masks[
            side + "_line"
        ].any():
            continue
        x, y, w, h, _ = st[idx]
        zone = np.zeros_like(region)
        zone[y : y + h, x : x + w] = True
        rgb = a[..., :3].astype(float)
        bare = b[..., :3].astype(float)
        # Sclera and iris lose the warm skin chroma. The original-minus-bare component
        # establishes where to look so pale bangs cannot seed an eye.
        cool = (rgb[..., 2] - rgb[..., 0]) - (bare[..., 2] - bare[..., 0])
        light = rgb.mean(2)
        neutral = (np.ptp(rgb, axis=2) < 35) & (light > 95)
        pigment = (np.ptp(rgb, axis=2) > 35) & (rgb[..., 2] > rgb[..., 1] + 10)
        white = zone & (cool > 18) & neutral
        disk = zone & (cool > 18) & pigment
        if min(white.sum(), disk.sum()) < 10:
            raise ValueError("눈 복원에 필요한 흰자·홍채 증거 부족")
        domain = aperture(white, disk, np.zeros_like(region))
        disk = domain & ~white
        white &= domain
        # Enclosed neutral islands inside the iris belong to its moving highlight.
        glint = np.zeros_like(region)
        for yy, xx in fp.fx.clusters(white):
            if len(xx) < 0.20 * disk.sum() and np.mean(expand(disk, 2)[yy, xx]) > 0.83:
                glint[yy, xx] = True
        result = {
            "white": white & ~glint,
            "iris": disk,
            "highlight": glint,
            "line": region & ~domain & (light < 115),
        }
        brow = np.zeros_like(region)
        for k, (bx, by, bw, bh, _) in enumerate(st):
            if (
                k
                and y - h < by < y
                and by + bh < y + 2
                and 0.45 * w < bw < 1.5 * w
                and bw > 1.5 * bh
                and abs(bx + bw / 2 - x - w / 2) < w * 0.3
            ):
                brow |= lab == k
        result["brow"] = brow
        for key, v in result.items():
            masks[side + "_" + key] = v
        changed_anchor = True
    return changed_anchor


def boundaries(bare, depth, valid, boxes, H, drawing_hair=None):
    """Follow a protruding first-surface edge, then register a drawing edge to that contour."""
    h, w = valid.shape
    source = np.zeros(w, int)
    mesh = np.zeros(w, int)
    trusted = np.zeros(w, bool)
    span = np.median([r - l for l, t, r, b in boxes])
    step = max(2, round(span * 0.035))
    xx = np.arange(
        max(0, round(min(b[0] for b in boxes) - 0.07 * span)),
        min(w, round(max(b[2] for b in boxes) + 0.07 * span)),
    )
    eye_y = np.interp(
        xx, [(l + r) / 2 for l, t, r, b in boxes], [(t + b) / 2 for l, t, r, b in boxes]
    )
    z = cv2.GaussianBlur(depth.astype(np.float32), (0, 0), max(1.0, step * 0.4))
    # Hair in front of the forehead is nearer above the edge. Nose and eye folds
    # outside the forehead corridor cannot take ownership of this boundary.
    for x, cy in zip(xx, eye_y):
        yy = np.arange(
            max(step, round(cy - 1.7 * span)), min(h - step, round(cy - 0.23 * span))
        )
        if not len(yy):
            continue
        dz = z[yy - step, x] - z[yy + step, x]
        ok = valid[yy - step, x] & valid[yy + step, x]
        if drawing_hair is not None:
            reach = max(5, round(span * 0.11))
            # A luminance edge alone may be the eye socket or its shadow. Only
            # search near a transition *out of* the crown-connected drawing mask.
            exits = np.flatnonzero(drawing_hair[:-1, x] & ~drawing_hair[1:, x]) + 1
            if not len(exits):
                continue
            ok &= np.min(abs(yy[:, None] - exits), axis=1) <= reach
        score = np.where(ok, dz, -np.inf)
        k = np.argmax(score)
        if score[k] < 0.008 * H:
            continue
        mesh[x] = yy[k]
        trusted[x] = True
    # Refuse isolated discontinuities and multi-strand jumps between adjacent columns.
    sm = cv2.medianBlur(mesh.astype(np.float32)[None, :], 5)[0]
    trusted &= abs(mesh - sm) < max(3, span * 0.055)
    rgb = cv2.GaussianBlur(bare[..., :3].astype(np.float32), (0, 0), 0.85)
    for x in np.flatnonzero(trusted):
        m = mesh[x]
        reach = max(5, round(span * 0.11))
        yy = np.arange(max(2, m - reach), min(h - 2, m + reach + 1))
        strength = np.linalg.norm(rgb[yy + 2, x] - rgb[yy - 2, x], axis=1)
        if drawing_hair is not None:
            radius = max(3, step)
            supported = (
                drawing_hair[(yy - radius).clip(0, h - 1), x]
                & ~drawing_hair[(yy + radius).clip(0, h - 1), x]
            )
            strength[~supported] = 0
        k = np.argmax(strength / (1 + abs(yy - m) / (reach * 1.4)))
        if strength[k] < 10 or abs(yy[k] - m) == reach:
            trusted[x] = False
        else:
            source[x] = yy[k]
    return source, mesh, trusted


def fringe_band(source, mesh, trusted, shape):
    y = np.arange(shape[0])[:, None]
    # Registration error in each column plus the one-pixel bilinear footprint.
    return trusted & (y >= mesh) & (y <= np.maximum(source + 1, mesh + 1))


def fringe_colour(bare, band, source, mesh):
    result = bare.copy()
    for x in np.flatnonzero(band.any(0)):
        y = min(len(bare) - 1, max(source[x], mesh[x]) + 3)
        lo = max(0, x - 1)
        hi = min(bare.shape[1], x + 2)
        result[band[:, x], x] = np.median(bare[y : y + 3, lo:hi], axis=(0, 1))
    return result


def island_scale(source_px_per_texel):
    return max(2, min(4, int(np.ceil(2 / max(0.01, source_px_per_texel)))))


def plan(a, b, masks, surface):
    """Freeze source apertures, local colour references and geometry ownership for both passes."""
    shape = a.shape[:2]
    opening = np.zeros(shape, bool)
    peri = opening.copy()
    rgb = b[..., :3].copy()
    reference = b[..., :3].copy()
    boxes = []
    gaze = {}
    curves = []
    for side in ("left", "right"):
        white = masks[side + "_white"]
        disk = masks[side + "_iris"] | masks[side + "_highlight"]
        inner = aperture(white, disk, masks[side + "_line"])
        curve = lid_contour(inner, disk)
        curves.append(curve)
        inner = coverage([curve], (0, 0, shape[1], shape[0]), 1) >= 0.5
        box = fp.bounds(inner)
        if not box:
            raise ValueError("두 눈의 안쪽 경계가 필요하다")
        boxes.append(box)
        width = box[2] - box[0]
        neighborhood = expand(inner, max(4, round(width * 0.15)))
        fill = eye_colour(a[..., :3], white, inner)
        rgb[inner] = fill[inner]
        # Nearest valid sclera pixel supplies the reference in the outer ring.
        ref = nearest(fill, inner)
        reference[neighborhood] = ref[neighborhood]
        opening |= inner
        peri |= neighborhood
        gaze[side] = {
            "open_pixels": int(inner.sum()),
            "iris_covered": int((inner & disk).sum()),
            "iris_source": int(disk.sum()),
        }
    drawing_hair, _ = fp._connected_hair(b[..., :3], b[..., 3] > 127)
    source, mesh, trusted = boundaries(
        b, surface["depth"], surface["valid"], boxes, surface["height"], drawing_hair
    )
    band = fringe_band(source, mesh, trusted, shape)
    fixed = fringe_colour(b[..., :3], band, source, mesh)
    rgb[band] = fixed[band]
    yy = np.arange(shape[0])[:, None]
    hair = trusted & (yy < mesh)
    hair_ref = b[..., :3].copy()
    for x in np.flatnonzero(trusted):
        y = max(0, min(mesh[x], source[x]) - 4)
        hair_ref[:, x] = np.median(
            b[max(0, y - 2) : y + 1, max(0, x - 1) : x + 2, :3], axis=(0, 1)
        )
    return {
        "opening": opening,
        "peri": peri,
        "band": band,
        "hair": hair,
        "source": source,
        "mesh": mesh,
        "trusted": trusted,
        "clean": fixed,
        "colour": rgb,
        "white_ref": reference,
        "hair_ref": hair_ref,
        "boxes": boxes,
        "gaze": gaze,
        "curves": curves,
    }


def nearest(rgb, mask):
    if not mask.any():
        raise ValueError("색 표본 없음")
    _, lab = cv2.distanceTransformWithLabels(
        (~mask).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )
    lookup = np.zeros((lab.max() + 1, 3), np.uint8)
    lookup[lab[mask]] = rgb[mask]
    return lookup[lab]


def oblique_hair(material, size):
    """Identify original strand faces from the crown in both side views."""
    p, tri = material.mesh.positions, material.mesh.faces
    low, high = material.mesh.bbox
    x, y, z = (p - (low + high) / 2).T
    scale = size / (max(high - low) * 1.1)
    protected = np.zeros(len(tri), bool)
    for angle in (40, 320):
        theta = np.radians(angle)
        screen = np.column_stack(
            (
                (x * np.cos(theta) - z * np.sin(theta)) * scale + size / 2,
                -y * scale + size / 2,
                x * np.sin(theta) + z * np.cos(theta),
            )
        )
        owner, weight = fp.ts.raster(screen - [0.5, 0.5, 0], tri, (size, size))
        hit = owner >= 0
        uv = (material.mesh.uv[tri[owner[hit]]] * weight[hit, :, None]).sum(1)
        rgb = np.zeros((size, size, 3), np.uint8)
        rgb[hit] = fp._pixels(material.base, uv)
        crown, _ = fp._connected_hair(rgb, hit)
        # Require interior evidence, excluding mixed skin/strand texels at the rim.
        interior = cv2.erode(crown.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        protected[owner[hit & interior]] = True
    return protected


def eye_patch(prim, material, *, indices, uv):
    """Bind local colour to UV0 on this primitive, preserving shared accessors."""
    mat = copy.deepcopy(material)
    mat["pbrMetallicRoughness"]["baseColorTexture"] = {}

    def uses_texture(node):
        return isinstance(node, dict) and any(
            key != "extras"
            and (
                (
                    key.endswith("Texture")
                    and isinstance(value, dict)
                    and "index" in value
                )
                or uses_texture(value)
            )
            for key, value in node.items()
        )

    if uses_texture(mat):
        raise ValueError("눈 조각의 추가 텍스처를 전용 UV로 먼저 옮겨야 한다")
    mat["name"] = "Skin_eye_uv"
    patch = copy.deepcopy(prim)
    patch["indices"] = indices
    patch["attributes"] = {
        key: value
        for key, value in prim["attributes"].items()
        if not key.startswith("TEXCOORD_") or key == "TEXCOORD_0"
    }
    patch["attributes"]["TEXCOORD_0"] = uv
    return patch, mat


def install(doc, material, cam, surface, masks, a, b, out):
    """Reuse original triangles. Only the receiving faces acquire a local albedo UV set."""
    job = plan(a, b, masks, surface)
    p, tri = material.mesh.positions, material.mesh.faces
    xy = cam.project(p)[:, :2]
    centre = p[tri].mean(1)
    sx, sy = np.floor(cam.project(centre)[:, :2]).astype(int).T
    size = cam.size
    pm = (
        (np.abs(a[..., :3].astype(float) - b[..., :3]).max(2) > 25) & (b[..., 3] > 128)
    ).astype(np.uint8)
    pm = cv2.morphologyEx(pm, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    pm = expand(pm.astype(bool), (max(3, int(size * 0.02)) | 1) // 2)
    guard = expand(pm, max(3, round(size / 256)))
    owners = surface["owner"]
    valid = owners >= 0
    _, weights = fp.hits(cam, p, tri)
    # Use the actual input albedo to decide whether the part zone already
    # meets the bare-face luminance gate. Good native texels need no second bake.
    probe = pm & valid
    uv = (material.mesh.uv[tri[owners[probe]]] * weights[probe, :, None]).sum(1)
    native = fp._pixels(material.base, uv)

    def luma(rgb):
        return (
            cv2.cvtColor(rgb.reshape(-1, 1, 3), cv2.COLOR_RGB2LAB)[:, 0, 0].astype(
                float
            )
            * 100
            / 255
        )

    failure_fraction = (
        float(np.mean(abs(luma(native) - luma(b[probe, :3])) > 12))
        if len(native)
        else 0.0
    )
    restore = pm if failure_fraction >= 0.01 else np.zeros_like(pm)
    sx = sx.clip(0, size - 1)
    sy = sy.clip(0, size - 1)
    # Structural fringe ownership takes precedence over pigment on the contaminated skin.
    # When the drawing fringe ends above the geometric fringe, the mismatch
    # alone does not justify changing the lower skin. Check its native texel.
    fringe = job["band"] & valid & ~guard
    yi, xi = np.where(fringe)
    coord = (material.mesh.uv[tri[owners[fringe]]] * weights[fringe, :, None]).sum(1)
    pigment = np.zeros_like(fringe)
    if len(yi):
        native_fringe = fp._pixels(material.base, coord)
        pigment[fringe] = contamination(
            native_fringe[:, None, :],
            job["clean"][yi, xi, None, :],
            job["hair_ref"][yi, xi, None, :],
            np.ones((len(yi), 1), bool),
        )[:, 0]
    forehead = fringe & ((job["source"][None, :] + 1 >= job["mesh"][None, :]) | pigment)
    eye = job["peri"] & ~job["hair"]
    patch_area = eye | restore
    front = surface["valid"][sy, sx] & (
        abs(centre[:, 2] - surface["depth"][sy, sx]) < 0.08 * surface["height"]
    )
    take = front & patch_area[sy, sx] & (surface["labels"] == 1)
    # Include subpixel triangles at the contour, but veto every triangle seen on hair.
    take[owners[valid & forehead]] = True
    take[owners[valid & patch_area & surface["connected"] & ~surface["hair"]]] = True
    if not restore.any():
        take[owners[valid & guard & ~expand(eye, max(3, round(size / 160)))]] = False
    protected = job["hair"] | (~job["trusted"] & surface["hair"])
    take[owners[valid & protected]] = False
    # An oblique first hit can see a strand wall hidden in the frontal camera.
    guard_hair = oblique_hair(material, cam.size)
    # The native eye baked into the mesh can share pigments with the crown.
    # The closed original aperture and the depth-supported strip below the
    # fringe are independent skin evidence in the calibrated front.
    supported_skin = (eye & ~surface["hair"]) | (forehead & pigment)
    guard_hair &= ~supported_skin[sy, sx]
    take[guard_hair] = False
    if not take.any():
        raise ValueError("눈 둘레의 독립된 피부 면 없음")
    indices = tri[take]
    uvpoints = xy[np.unique(indices)]
    x0, y0 = np.maximum(0, np.floor(uvpoints.min(0)).astype(int) - 3)
    x1, y1 = np.minimum(size, np.ceil(uvpoints.max(0)).astype(int) + 3)
    crop = np.s_[y0:y1, x0:x1]
    # Source-pixel / native-texel ratio from the actual visible UV footprint.
    seen = job["opening"] & valid
    ids = tri[owners[seen]]
    coords = (material.mesh.uv[ids] * weights[seen, :, None]).sum(1)
    keys = np.floor(coords * np.array(material.base.shape[1::-1])).astype(int)
    unique = len(np.unique(keys, axis=0))
    ratio = np.sqrt(seen.sum() / max(1, unique))
    scale = island_scale(ratio)
    # Outside the repair region match the underlying native surface, rather than
    # copying a projected white hair pixel into surrounding skin.
    owner = owners[crop]
    w = weights[crop]
    uv = (material.mesh.uv[tri[owner.clip(0)]] * w[..., None]).sum(2)
    sampled = fp._pixels(material.base, uv.reshape(-1, 2)).reshape(*owner.shape, 3)
    bare = sampled.copy()
    active = patch_area[crop] | forehead[crop]
    bare[active] = b[crop][active, :3]
    bare[forehead[crop]] = job["clean"][crop][forehead[crop]]
    # Pad skin into fringe-side UV filter footprints without changing the protected faces.
    if active.any():
        fringe_pad = expand(forehead[crop], 2) & ~active
        if forehead[crop].any():
            bare[fringe_pad] = nearest(bare, forehead[crop])[fringe_pad]
    wh = (bare.shape[1] * scale, bare.shape[0] * scale)
    bare_hi = cv2.resize(bare, wh, interpolation=cv2.INTER_LINEAR)
    # The cropped atlas uses bilinear filtering. Inset by half a local texel so
    # a white filter footprint stays on the inside of the traced lid.
    edges = [(xs, lo + 0.5 / scale, hi - 0.5 / scale) for xs, lo, hi in job["curves"]]
    alpha = coverage(edges, (x0, y0, x1, y1), scale)
    rgb = cv2.resize(
        nearest(job["colour"][crop], job["opening"][crop]),
        wh,
        interpolation=cv2.INTER_LINEAR,
    )
    full = np.rint(bare_hi * (1 - alpha[..., None]) + rgb * alpha[..., None]).astype(
        np.uint8
    )
    prim = doc.doc["meshes"][0]["primitives"][0]
    if (
        prim["attributes"].get("TEXCOORD_0") is None
        or len(doc.doc["meshes"][0]["primitives"]) != 1
    ):
        raise ValueError("원본 정지 머리 한 재질이 필요하다")
    source_indices = (
        fp.glb._accessor(doc.doc, doc.binary, prim["indices"]).reshape(-1, 3).copy()
    )
    if not np.array_equal(source_indices, tri):
        raise ValueError("머리 면 순서 불일치")
    prim["indices"] = doc.accessor(tri[~take].ravel(), "SCALAR", "<u4", 5125)
    patch, mat = eye_patch(
        prim,
        doc.doc["materials"][prim["material"]],
        indices=doc.accessor(indices.ravel(), "SCALAR", "<u4", 5125),
        uv=doc.accessor((xy - [x0, y0]) / [x1 - x0, y1 - y0], "VEC2", "<f4", 5126),
    )
    patch["material"] = len(doc.doc["materials"])
    doc.doc["materials"].append(mat)
    doc.doc["meshes"][0]["primitives"].append(patch)

    def texture(pixels, name):
        doc.doc["images"].append(
            {
                "bufferView": doc.view(fp._png(pixels)),
                "mimeType": "image/png",
                "name": name,
            }
        )
        doc.doc["textures"].append(
            {"source": len(doc.doc["images"]) - 1, "sampler": doc.sampler}
        )
        mat["pbrMetallicRoughness"]["baseColorTexture"]["index"] = (
            len(doc.doc["textures"]) - 1
        )

    texture(bare_hi, "Skin_eye_bare")
    doc.save(out / "bare_repaired.glb")
    texture(full, "Skin_eye_colour")
    ids = np.zeros((*alpha.shape, 3), np.uint8)
    for side, curve in zip(("left", "right"), edges):
        mask = coverage([curve], (x0, y0, x1, y1), scale) >= 0.5
        ids[mask] = fp.COLORS[side + "_white"]
    Image.fromarray(ids).save(out / "skin_island_ids.png")
    np.savez_compressed(out / "skin_island_uv.npz", faces=take, rect=[x0, y0, x1, y1])
    for i, k in enumerate(fp.NAMES):
        if k.endswith("_white"):
            diag = np.zeros_like(ids)
            diag[..., i % 3] = np.all(ids == fp.COLORS[k], axis=2) * 255
            Image.fromarray(diag).save(out / f"skin_island_coverage_{i - i % 3}.png")
    # The production UV and the evidence masks share the same calibrated camera.
    np.savez_compressed(
        out / "skin_regions.npz",
        opening=job["opening"],
        peri=job["peri"],
        band=job["band"],
        hair=job["hair"],
        skin=job["clean"],
        white=job["white_ref"],
        pigment=job["hair_ref"],
        mesh=job["mesh"],
        source=job["source"],
        trusted=job["trusted"],
    )
    widths = job["band"].sum(0)[job["trusted"]]
    return {
        "skin_faces": int(take.sum()),
        "protected_faces_changed": int(take[owners[valid & protected]].sum()),
        "protected_side_faces_changed": int((take & guard_hair).sum()),
        "local_texture": list(wh),
        "scale": scale,
        "source_pixels_per_native_texel": float(ratio),
        "source_bare_error_fraction": failure_fraction,
        "restore_part_zone": bool(restore.any()),
        "gate_guarded_fringe_pixels": int((job["band"] & guard).sum()),
        "opening": job["gaze"],
        "fringe_columns": len(widths),
        "band_width_median": float(np.median(widths)) if len(widths) else None,
        "band_width_max": int(widths.max()) if len(widths) else None,
    }
