# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Fit variable-width ink paths in the source camera plane. All points are pixel centres."""

import cv2
import numpy as np


def distance(mask):
    return cv2.distanceTransform(
        np.pad(mask, 1).astype("uint8"), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
    )[1:-1, 1:-1]


def skeleton(mask):
    # Two alternating topology-preserving thinning passes. Padding protects border strokes.
    a = np.pad(mask, 1).astype("uint8")
    while True:
        changed = False
        for phase in (0, 1):
            around = [
                np.roll(a, (-y, -x), axis=(0, 1))
                for y, x in (
                    (-1, 0),
                    (-1, 1),
                    (0, 1),
                    (1, 1),
                    (1, 0),
                    (1, -1),
                    (0, -1),
                    (-1, -1),
                )
            ]
            n, _, e, _, s, _, w, _ = around
            degree = sum(around)
            transitions = sum(
                (1 - p) * q for p, q in zip(around, around[1:] + around[:1])
            )
            block = (n * e * w | n * s * w) if phase else (n * e * s | e * s * w)
            remove = (
                (a == 1)
                & (degree >= 2)
                & (degree <= 6)
                & (transitions == 1)
                & (block == 0)
            )
            if remove.any():
                a[remove] = 0
                changed = True
        if not changed:
            return a[1:-1, 1:-1].astype(bool)


def paths(mask):
    y, x = np.where(skeleton(mask))
    pixels = set(zip(x.tolist(), y.tolist()))
    graph = {}
    for x, y in sorted(pixels):
        adjacent = []
        for dx, dy in (
            (-1, 0),
            (1, 0),
            (0, -1),
            (0, 1),
            (-1, -1),
            (-1, 1),
            (1, -1),
            (1, 1),
        ):
            dest = (x + dx, y + dy)
            if dest not in pixels:
                continue
            if dx and dy and ((x + dx, y) in pixels or (x, y + dy) in pixels):
                continue
            adjacent.append(dest)
        graph[x, y] = sorted(adjacent)
    seen = set()
    result = []
    # Traverse between junctions first; remaining unused edges belong to closed loops.
    starts = sorted(graph, key=lambda p: (len(graph[p]) == 2, p))
    for p in starts:
        for q in graph[p]:
            if (p, q) in seen:
                continue
            route = [p]
            u, v = p, q
            while (u, v) not in seen:
                seen.update(((u, v), (v, u)))
                route.append(v)
                if len(graph[v]) != 2:
                    break
                u, v = v, next(w for w in graph[v] if w != u)
            result.append(np.asarray(route))
    return result


def spline(path, radius, detail):
    if detail not in ("few", "many"):
        raise ValueError("unknown stroke detail")
    p = np.asarray(path, float)
    arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    spacing = 16 if detail == "few" else 8
    # Retain turns supported on both sides over several pixels, not pixel stair steps.
    corners = []
    window = 4
    if len(p) > 2 * window:
        left, right = (
            p[window:-window] - p[: -2 * window],
            p[2 * window :] - p[window:-window],
        )
        cosine = (left * right).sum(1) / np.maximum(
            1e-7, np.linalg.norm(left, axis=1) * np.linalg.norm(right, axis=1)
        )
        for i in np.argsort(cosine, kind="stable"):
            j = int(i) + window
            if cosine[i] < 0.59 and all(abs(j - k) > window for k in corners):
                corners.append(j)
    anchors = sorted({0, len(p) - 1, *corners})
    chosen = {0, len(p) - 1, *corners}
    for first, last in zip(anchors, anchors[1:]):
        n = max(1, int(np.ceil((arc[last] - arc[first]) / spacing)))
        chosen.update(
            np.searchsorted(arc, np.linspace(arc[first], arc[last], n + 1)).tolist()
        )
    idx = np.array(sorted(chosen))
    knots, s = p[idx], arc[idx]
    tangent = (
        np.gradient(knots, s, axis=0)
        if len(knots) > 2
        else np.tile((p[-1] - p[0]) / arc[-1], (2, 1))
    )
    curve, widths = [], []
    for i in range(len(s) - 1):
        h = s[i + 1] - s[i]
        u = np.linspace(0, 1, max(2, int(np.ceil(h * 3)) + 1))
        direction = (knots[i + 1] - knots[i]) / h
        a = direction if idx[i] in corners else tangent[i]
        b = direction if idx[i + 1] in corners else tangent[i + 1]
        t = u[:, None]
        c = (2 * t**3 - 3 * t * t + 1) * knots[i] + (t**3 - 2 * t * t + t) * h * a
        c += (-2 * t**3 + 3 * t * t) * knots[i + 1] + (t**3 - t * t) * h * b
        curve.extend(c if i == 0 else c[1:])
        widths.extend(np.interp(s[i] + (u if i == 0 else u[1:]) * h, arc, radius))
    return np.asarray(curve), np.asarray(widths), len(idx)


def raster(shape, xy, radii):
    # Draw the swept disks at 4x, average coverage, and never sample an RGB texel for the rim.
    scale = 4
    canvas = np.zeros((shape[0] * scale, shape[1] * scale), np.uint8)
    centres = np.rint(((xy + 0.5) * scale - 0.5) * 16).astype(int)
    for centre, r in zip(centres, radii):
        cv2.circle(
            canvas, tuple(centre), max(1, round(r * scale * 16)), 255, -1, cv2.LINE_8, 4
        )
    return cv2.resize(canvas, (shape[1], shape[0]), interpolation=cv2.INTER_AREA)


def metrics(a, b):
    # Crop jointly; preserve relative coordinates even when strokes are disjoint.
    yy, xx = np.where(a | b)
    if not len(xx) or not (a.any() and b.any()):
        return dict(axis_px=None, width_delta_px=None)
    crop = np.s_[yy.min() : yy.max() + 1, xx.min() : xx.max() + 1]
    a, b = a[crop], b[crop]
    sa, sb = skeleton(a), skeleton(b)
    if not sa.any() or not sb.any():
        return dict(axis_px=None, width_delta_px=None)

    def nearest(s):
        return cv2.distanceTransform(
            (~s).astype("uint8"), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        )

    d = (nearest(sa)[sb].mean() + nearest(sb)[sa].mean()) / 2
    width = 2 * (distance(b)[sb].mean() - distance(a)[sa].mean())
    return dict(axis_px=float(d), width_delta_px=float(width))


def brow_support(rgb, mask, visible):
    """Extend a supported strand only into matching neighbouring pigment on visible skin."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype("uint8"))
    if n < 2:
        return mask
    core = labels == (1 + np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    y, x = np.where(core)
    if np.ptp(x) < 6:
        return mask
    # Use the original chroma locally; a brightness ramp along the brow is legitimate.
    delta = rgb.astype(float) - np.median(rgb[core], axis=0)
    support = (np.ptp(delta, axis=2) < 13) & (abs(delta.mean(2)) < 38)
    slope, intercept = np.polyfit(x, y, 1)
    yy, xx = np.ogrid[: mask.shape[0], : mask.shape[1]]
    residual = np.percentile(abs(y - slope * x - intercept), 95)
    corridor = (abs(yy - slope * xx - intercept) < max(3, 2 * residual)) & (
        abs(xx - (x.min() + x.max()) / 2) < 0.82 * (np.ptp(x) + 1)
    )
    chroma = rgb[..., 0].astype(float) - rgb[..., 2]
    step = max(3, int(np.ceil(residual)) + 2)
    neighbours = np.maximum(
        np.roll(chroma, step, axis=0), np.roll(chroma, -step, axis=0)
    )
    evidence = support & (neighbours - chroma > 7)
    # A second, separately visible section is its own seed. Never join sections
    # across a fringe just because they belong to the same eyebrow.
    seeds = core.copy()
    for i, (sx, sy, w, h, area) in enumerate(stats[1:], 1):
        if w < max(5, 2*h) or area < 8:
            continue
        region = np.s_[sy:sy+h, sx:sx+w]
        piece = (labels[region] == i) & visible[region] & evidence[region]
        if piece.sum() >= area/2:
            seeds[region] |= piece
    candidate = ((evidence & corridor) | seeds) & visible
    _, joined = cv2.connectedComponents(candidate.astype("uint8"))
    return candidate & np.isin(joined, np.unique(joined[seeds & candidate]))


def lid_support(rgb, mask):
    """Separate warm ink from skin shadow and cool iris pigment in the same initial slot."""
    if mask.sum() < 12:
        return mask
    pix = rgb[mask].astype(float)
    centre = np.median(pix[pix.mean(1) <= np.median(pix.mean(1))], axis=0)
    delta = rgb.astype(float) - centre
    # Tight chroma tolerance on the upper band prevents dark green iris from becoming a lash.
    d = abs(delta.mean(2)) * 0.70 + np.ptp(delta, axis=2)
    limit = np.clip(np.percentile(d[mask], 52) * 1.50, 15, 40)
    nearby = cv2.dilate(mask.astype("uint8"), np.ones((3, 3), np.uint8)) > 0
    band = nearby & (d < limit)
    ys, xs = np.where(band)
    if len(xs) < 12 or np.ptp(xs) < 12:
        return band
    columns = np.unique(xs)
    if len(columns) < 4:
        return band
    top, bottom = [], []
    for x in columns:
        rows = ys[xs == x]
        groups = np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1)
        longest = max(groups, key=len)
        top.append(longest[0])
        bottom.append(longest[-1])
    phase = (columns - columns.mean()) / max(1, np.ptp(columns))
    span_columns = np.arange(columns[0], columns[-1] + 1)
    span_phase = (span_columns - columns.mean()) / max(1, np.ptp(columns))
    margin = max(1.2, np.median(np.subtract(bottom, top)) * 0.20)
    limits = []
    for contour in (top, bottom):
        weights = np.ones(len(phase))
        for _ in range(5):
            fit = np.polyfit(phase, contour, 3, w=weights)
            prediction = np.polyval(fit, phase)
            weights = 1 / np.maximum(1, abs(contour - prediction) / margin)
        limits.append(np.polyval(fit, span_phase))
    # In the middle of an eye a dark pupil can touch the lid, but it cannot widen
    # the lid past both neighbouring sections. Keep tips free to fork in the drawing.
    interior = (span_phase > np.quantile(phase, 0.12)) & (
        span_phase < np.quantile(phase, 0.88)
    )
    row = np.arange(mask.shape[0])[:, None]
    active = span_columns[interior]
    band[:, active] &= (row >= limits[0][interior] - margin) & (
        row <= limits[1][interior] + margin
    )
    # The pupil can match the ink so closely that the first colour pass cuts
    # through the lid. Rejoin the central ribbon only where the drawing itself
    # is dark and lies between the independently fitted skin and eye borders.
    evidence = (d[:, active] < limit * 1.6) | (
        rgb[:, active].astype(float).mean(2) < pix.mean(1).mean() - 8
    )
    centre = (row >= limits[0][interior] + 0.35) & (row <= limits[1][interior] - 0.35)
    band[:, active] |= centre & nearby[:, active] & evidence
    # Detached brown lash filaments may be lighter than the core ink. A real lash
    # supplies a narrow dark ridge with brighter source pixels on *both* sides.
    light = rgb.astype(float).mean(axis=2)
    ridge = np.zeros_like(light)
    for step in (1, 2, 3):
        ridge = np.maximum(
            ridge,
            np.minimum(np.roll(light, step, axis=0), np.roll(light, -step, axis=0))
            - light,
        )
    ends = span_columns[~interior]
    band[:, ends] |= (
        nearby[:, ends] & (ridge[:, ends] > 13) & (d[:, ends] < limit * 2.5)
    )
    return band


def redraw(rgb, mask, visible, detail, width, shift=None):
    if width not in (1, 0.85) or detail not in ("few", "many"):
        raise ValueError("unknown stroke preset")
    out = np.zeros((*mask.shape, 4), np.uint8)
    y, x = np.where(mask)
    if not len(x):
        return out, []
    crop = np.s_[max(0, y.min() - 5) : y.max() + 6, max(0, x.min() - 5) : x.max() + 6]
    source = mask[crop] & visible[crop]
    art, allowed = rgb[crop], visible[crop]
    field = distance(source)
    trace = paths(source)
    if not trace:
        return out, []
    rows = []
    rims = []
    layer = out[crop]
    ends = {}
    for branch in trace:
        for tip in (branch[0], branch[-1]):
            ends[tuple(tip)] = ends.get(tuple(tip), 0) + 1
    for path in trace:
        x, y = path.T
        r = np.maximum(0.5, field[y, x] - 0.5)
        length = np.linalg.norm(np.diff(path, axis=0), axis=1).sum()
        if length < max(2.5, np.median(r) * 1.1):
            continue
        smooth = max(1, round(float(np.median(r))))
        profile = np.convolve(
            np.pad(r, smooth, mode="edge"),
            np.ones(2 * smooth + 1) / (2 * smooth + 1),
            "valid",
        )
        curve, rad, count = spline(path, profile, detail)
        travel = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(curve, axis=0), axis=1))]
        for tip, arc in ((path[0], travel), (path[-1], travel[-1] - travel)):
            if ends[tuple(tip)] == 1:
                rad = np.minimum(rad, 0.50 + arc * 0.85)
        offset = 0.0 if shift is None else float(np.median(shift[crop][y, x]))
        curve[:, 1] += offset
        alpha = raster(source.shape, curve, rad * width)
        alpha[~allowed] = 0
        ref = (raster(source.shape, path, r) >= 128) & source
        if not ref.any():
            continue
        core = ref & (field >= max(1, np.percentile(r, 50)))
        ink = np.rint(np.median(art[core if core.any() else ref], axis=0)).astype(
            np.uint8
        )
        # Strongest coverage owns the overlap of branches. Hidden texels have no alpha.
        write = alpha > layer[..., 3]
        layer[write, :3] = ink
        layer[write, 3] = alpha[write]
        edge = ref & (field <= 1.5)
        before = (
            float(np.abs(art[edge].astype(float) - ink).mean()) if edge.any() else None
        )
        output_mask = alpha >= 128
        fitted_axis = skeleton(output_mask)
        original_axis = np.zeros_like(source)
        original_axis[y, x] = True
        measured = dict(axis_px=None, width_delta_px=None)
        if fitted_axis.any():

            def to_axis(axis):
                return cv2.distanceTransform(
                    (~axis).astype("uint8"), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
                )

            measured["axis_px"] = float(
                (
                    to_axis(original_axis)[fitted_axis].mean()
                    + to_axis(fitted_axis)[original_axis].mean()
                )
                / 2
            )
            measured["width_delta_px"] = float(
                2 * (distance(output_mask)[fitted_axis].mean() - field[y, x].mean())
            )
        rims.append((alpha > 0) & (alpha < 250))
        rows.append(
            dict(
                id=len(rows) + 1,
                controls=count,
                length_px=float(length),
                rgb=ink.tolist(),
                shift_px=offset,
                edge_before=before,
                xy=[int(crop[1].start + x.mean()), int(crop[0].start + y.mean())],
                **measured,
            )
        )
    # RGB padding of transparent texels prevents bilinear sampling of black at the rim.
    if layer[..., 3].any():
        clear = layer[..., 3] == 0
        _, labels = cv2.distanceTransformWithLabels(
            clear.astype("uint8"), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        palette = np.zeros((int(labels.max()) + 1, 3), np.uint8)
        palette[labels[~clear]] = layer[~clear, :3]
        layer[clear, :3] = palette[labels[clear]]
    for row, rim in zip(rows, rims):
        row["edge_after"] = (
            float(abs(layer[rim, :3].astype(float) - row["rgb"]).mean())
            if rim.any()
            else None
        )
    return out, rows


def projected_plate(cam, surface, keep):
    """Place the continuous alpha field on visible first-hit skin in camera space."""
    y, x = np.where(keep)
    stride = cam.size + 1
    cell = y * stride + x
    flat, inv = np.unique(
        cell[:, None] + [0, 1, stride, stride + 1], return_inverse=True
    )
    cy, cx = np.divmod(flat, stride)
    # A shared corner must clear its adjacent skin samples, including in a shallow fold.
    highest = np.full(len(flat), -np.inf)
    idx = inv.reshape(-1, 4)
    for col in idx.T:
        np.maximum.at(highest, col, surface["depth"][y, x])
    z = surface["points"][cy, cx, 2]
    H = surface["height"]
    z = np.maximum(highest, np.minimum(z, highest + 0.005 * H)) + 0.0015 * H
    pts = cam.at_depth(np.column_stack((cx, cy)), z)
    return (
        pts,
        np.vstack((idx[:, [0, 2, 1]], idx[:, [1, 2, 3]])),
        np.column_stack((cx, cy)) / cam.size,
    )


def draw_part(name, rgb, support, visible, opening, options, shift):
    detail, width = options["detail"], options["width"]
    if name.endswith("_brow") or not opening.any():
        groups = [("brow" if name.endswith("_brow") else "lid", support)]
    else:
        columns = np.flatnonzero(opening.any(axis=0))
        centre = [np.median(np.where(opening[:, x])[0]) for x in columns]
        upper = np.arange(support.shape[0])[:, None] <= np.interp(
            np.arange(support.shape[1]), columns, centre
        )
        groups = [("upper", support & upper), ("lower", support & ~upper)]
    tex = np.zeros((*support.shape, 4), np.uint8)
    rows = []
    for label, mask in groups:
        if label == "upper":
            mask = lid_support(rgb, mask)
        layer, branches = redraw(rgb, mask, visible, detail, width, shift)
        take = (layer[..., 3] > tex[..., 3]) | (
            (tex[..., 3] == 0) & (layer[..., :3].any(2))
        )
        tex[take] = layer[take]
        for row in branches:
            row["section"] = label
            row["id"] = len(rows) + 1
            rows.append(row)
    return tex, rows

def stroke_field(mask, visible):
    """Signed distance to the observed ink, in pixels, positive on its inside."""
    if not mask.any():
        return np.full(mask.shape, -1.0, np.float32)
    inside = mask & visible
    signed = np.where(inside, distance(inside) - 0.5, 0.5 - distance(~inside))
    filtered = cv2.GaussianBlur(signed.astype(np.float32), (0, 0), 0.92)
    # Preserve the tips of thin source strokes. Filtering both sides of a wide
    # single-pixel diagonal as background would otherwise erase the stroke.
    field = np.where(inside, np.maximum(filtered, 0.16 * signed), filtered)
    return np.where(visible, field, np.minimum(field, -0.5)).astype(np.float32)


def brow_seed(rgb, bare, seed, opening):
    """Use a detached drawing-minus-bare eyebrow above the eye when observable."""
    y, x = np.where(opening)
    if len(x) < 4:
        return seed
    span = np.ptp(x) + 1
    top = max(0, int(y.min() - 1.35 * span))
    bottom = max(0, int(y.min() - 0.08 * span))
    left = max(0, int(x.min() - 0.65 * span))
    right = min(seed.shape[1], int(x.max() + 0.65 * span + 1))
    if bottom <= top:
        return seed
    roi = np.s_[top:bottom, left:right]
    delta = bare[roi].astype(float).mean(2) - rgb[roi].astype(float).mean(2)
    n, labels, stats, centres = cv2.connectedComponentsWithStats(
        (delta > 30).astype("uint8")
    )
    candidates = []
    for i in range(1, n):
        cx, cy, w, h, area = stats[i]
        if cy == 0 or cy + h >= bottom - top or cx == 0 or cx + w >= right - left:
            continue
        if not (0.50 * span < w < 2.05 * span and w > 2 * h and area > 0.23 * w * h):
            continue
        offset = abs(centres[i, 0] + left - 0.5 * (x.min() + x.max()))
        if offset < 0.4 * span:
            candidates.append((area / (1 + offset / span), i))
    if not candidates:
        return seed
    principal = max(candidates)[1]
    pigment = labels == principal
    # A fringe can divide a real brow. Keep separate source-labelled tips in
    # the same band without filling the interval between them.
    bx, by, bw, bh, _ = stats[principal]
    for label in np.unique(labels[seed[roi]]):
        if not label or label == principal:
            continue
        tx, ty, tw, th, _ = stats[label]
        gap = max(bx - (tx + tw), tx - (bx + bw), 0)
        disjoint = tx + tw <= bx or tx >= bx + bw
        if (
            disjoint
            and gap < 0.4 * span
            and by - bh <= centres[label, 1] <= by + 2 * bh
        ):
            pigment |= (labels == label) & seed[roi]
    result = np.zeros_like(seed)
    result[roi] = pigment
    return result


def brow_profile(rgb, bare, seed, visible, detail="many"):
    """Locate both half-contrast edges against the original skin on each side."""
    contrast = np.linalg.norm(rgb.astype(float) - bare, axis=2)
    marks = seed & visible & (contrast > 8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(marks.astype("uint8"))
    field = np.full(seed.shape, -4.0, np.float32)
    colours = np.zeros_like(rgb)
    yy = np.arange(seed.shape[0])
    for component in range(1, n):
        x0, y0, width, height, area = stats[component]
        if width < 3 or area < 5:
            continue
        cols = np.arange(x0, x0 + width)
        samples = [np.flatnonzero(labels[:, x] == component) for x in cols]
        # Follow a fading tip only while a dark ridge is independently visible
        # between two lighter source flanks at the predicted position.
        stations = dict(zip(cols, samples))
        half = max(2.0, np.median([len(r) for r in samples]) / 2)
        light = rgb.astype(float).mean(2)
        for sign in (-1, 1):
            end = cols[0] if sign == -1 else cols[-1]
            knot = cols[: min(12, width)] if sign == -1 else cols[-min(12, width) :]
            slope = np.polyfit(knot, [np.median(stations[x]) for x in knot], 1)[0]
            cy = np.median(stations[end])
            for step in range(1, max(3, round(width * 0.28))):
                x = end + sign * step
                if not 0 <= x < seed.shape[1]:
                    break
                predicted = cy + sign * slope
                test = np.arange(
                    max(1, round(predicted) - 2), min(len(yy) - 1, round(predicted) + 3)
                )
                if not len(test):
                    break
                gap = round(half) + 3
                ridge = (
                    np.minimum(
                        light[(test - gap).clip(0, len(yy) - 1), x],
                        light[(test + gap).clip(0, len(yy) - 1), x],
                    )
                    - light[test, x]
                )
                score = np.where(
                    visible[test, x] & (contrast[test, x] > 8),
                    ridge - abs(test - predicted),
                    -np.inf,
                )
                best = np.argmax(score)
                if score[best] < 7 or labels[test[best], x] not in (0, component):
                    break
                cy = test[best]
                stations[x] = np.array([cy])
        cols = np.array(sorted(stations))
        samples = [stations[x] for x in cols]
        centre = np.array([np.median(rows) for rows in samples])
        sigma = max(0.8, width * (0.024 if detail == "many" else 0.045))
        centre = cv2.GaussianBlur(centre[None, :], (0, 0), sigma)[0]
        pad = max(4, round(width * 0.09))
        top = []
        bottom = []
        colour = []
        for x, mid, rows in zip(cols, centre, samples):
            mid = int(rows[np.argmin(abs(rows - mid))])
            # Edge references come from the actual original drawing; a broad
            # bare-face illumination change is not additional eyebrow pigment.
            col = rgb[:, x].astype(float)
            core = np.median(
                col[max(rows[0], mid - 1) : min(rows[-1], mid + 1) + 1], axis=0
            )
            colour.append(core)
            ends = []
            for sign, start in ((-1, rows[0]), (1, rows[-1])):
                lim = int(np.clip(start + sign * pad, 0, len(yy) - 1))
                flank = np.median(col[max(0, lim - 1) : min(len(col), lim + 2)], axis=0)
                vec = core - flank
                idx = np.arange(mid, lim + sign, sign)
                alpha = ((col[idx] - flank) @ vec) / max(1.0, vec @ vec)
                stop = np.flatnonzero((alpha < 0.5) | ~visible[idx, x])
                if np.linalg.norm(vec) < 8 or not len(stop):
                    ends.append(start + sign * 0.5)
                else:
                    k = stop[0]
                    if not k or not visible[idx[k], x]:
                        ends.append(idx[k] - sign * 0.5)
                    else:
                        frac = np.clip(
                            (alpha[k - 1] - 0.5) / max(1.0e-6, alpha[k - 1] - alpha[k]),
                            0,
                            1,
                        )
                        ends.append(idx[k - 1] + sign * frac)
            top.append(ends[0])
            bottom.append(ends[1])

        def smooth(values):
            arr = np.array(values, float)[None, :]
            return cv2.GaussianBlur(arr, (0, 0), sigma)[0]

        hi, lo = smooth(top), smooth(bottom)
        # Near an observed end, preserve the two source boundaries. The end
        # can be rounded, tapered or abruptly hidden behind the fringe.
        end_distance = np.minimum(cols - cols[0], cols[-1] - cols)
        blend = np.exp(-0.5 * (end_distance / max(1.0, 1.5 * sigma)) ** 2)
        hi += blend * (np.asarray(top) - hi)
        lo += blend * (np.asarray(bottom) - lo)
        local = np.minimum(yy[:, None] - hi, lo - yy[:, None])
        # Terminate the ribbon at each supported component, including a blunt
        # outer end when the drawing disappears directly behind a fringe.
        local = np.minimum(
            local, np.minimum(cols - cols[0] + 0.5, cols[-1] - cols + 0.5)
        )
        local = np.where(visible[:, cols], local, -4)
        take = local > field[:, cols]
        tint = np.rint(smooth(colour)).astype(np.uint8)
        colours[:, cols] = np.where(take[..., None], tint, colours[:, cols])
        field[:, cols] = np.maximum(field[:, cols], local)
    # Pad colour into edge filtering footprints, using only visible ink donors.
    valid = field > 0
    if valid.any():
        _, labels = cv2.distanceTransformWithLabels(
            (~valid).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        palette = np.zeros((labels.max() + 1, 3), np.uint8)
        palette[labels[valid]] = colours[valid]
        colours = palette[labels]
    return field, colours


def cut_stroke(cam, surface, field, colour, origin):
    """Clip a subpixel triangular grid to the zero contour; UV0 addresses a local image."""
    h, w = field.shape
    y, x = np.mgrid[: 2 * h + 1, : 2 * w + 1].astype(np.float32) * 0.5
    value = cv2.remap(
        field,
        x - 0.5,
        y - 0.5,
        cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=-2,
    )
    grid = np.column_stack((x.ravel(), y.ravel()))
    cell = (np.arange(2 * h)[:, None] * (2 * w + 1) + np.arange(2 * w)).ravel()
    triangles = np.concatenate(
        (cell[:, None] + [0, 2 * w + 1, 1], cell[:, None] + [1, 2 * w + 1, 2 * w + 2])
    )
    v = value.ravel()[triangles]
    count = (v > 0).sum(1)
    pieces = [grid[triangles[count == 3]]]
    # Rotate each boundary triangle to the one vertex differing in sign.
    for n in (1, 2):
        ids = triangles[count == n]
        vals = v[count == n]
        if not len(ids):
            continue
        i = np.argmax(vals > 0 if n == 1 else vals <= 0, axis=1)
        ids = np.take_along_axis(ids, (i[:, None] + [0, 1, 2]) % 3, axis=1)
        a, b, c = grid[ids].transpose(1, 0, 2)
        va, vb, vc = value.ravel()[ids].T
        ab = a + (b - a) * (va / (va - vb))[:, None]
        ac = a + (c - a) * (va / (va - vc))[:, None]
        if n == 1:
            pieces.append(np.stack((a, ab, ac), axis=1))
        else:
            pieces.extend((np.stack((ab, b, c), axis=1), np.stack((ab, c, ac), axis=1)))
    faces = np.round(np.concatenate(pieces), 5)
    dx, dy = (faces[:, 1] - faces[:, 0]).T
    ex, ey = (faces[:, 2] - faces[:, 0]).T
    faces = faces[abs(dx * ey - dy * ex) > 1e-8]
    xy, idx = np.unique(faces.reshape(-1, 2), axis=0, return_inverse=True)
    screen = xy + origin
    # Sample the receiving skin beside the clipped boundary. Exclude adjacent
    # foreground strands from the depth interpolation.
    ox, oy = origin
    dep = surface["depth"][oy : oy + h, ox : ox + w].astype(np.float32)
    safe = cv2.dilate(np.where(field >= 0, dep, -1e5), np.ones((3, 3), np.uint8))
    col, row = (xy - 0.5).T
    ix = np.floor(col).astype(int)
    iy = np.floor(row).astype(int)
    u, v = col - ix, row - iy
    safe = np.where(safe > -1e4, safe, dep)
    z = sum(
        safe[(iy + j).clip(0, h - 1), (ix + i).clip(0, w - 1)] * weight
        for i, j, weight in (
            (0, 0, (1 - u) * (1 - v)),
            (1, 0, u * (1 - v)),
            (0, 1, (1 - u) * v),
            (1, 1, u * v),
        )
    )
    pos = cam.at_depth(screen, z + 0.0015 * surface["height"])
    tex = np.dstack((colour, np.full((h, w), 255, np.uint8)))
    return (pos, idx.reshape(-1, 3), xy / [w, h]), tex


def contour_part(cam, surface, key, art, bare, support, visible, opening, tex, options):
    """Derive the visible silhouette before laying the stroke down on the head."""
    yy, xx = np.where(support | (tex[..., 3] > 0))
    if not len(xx):
        return None
    pad = max(6, round((np.ptp(xx) + 1) * 0.09))
    x0 = max(0, xx.min() - pad)
    y0 = max(0, yy.min() - pad)
    crop = np.s_[y0 : yy.max() + pad + 1, x0 : xx.max() + pad + 1]
    allowed = visible[crop]
    src = support[crop] & allowed
    if key.endswith("_brow"):
        field, colour = brow_profile(
            art[crop], bare[crop], src, allowed, options["detail"]
        )
    else:
        prior = tex[crop]
        ys, xs = np.where(opening)
        cols = np.unique(xs)
        middle = (
            np.interp(
                np.arange(src.shape[1]) + x0,
                cols,
                [np.median(ys[xs == c]) for c in cols],
            )
            if len(cols)
            else np.zeros(src.shape[1]) + y0
        )
        upper = np.arange(src.shape[0])[:, None] + y0 <= middle
        guide = lid_support(art[crop], src & upper) | (src & ~upper)
        # Retain small source marks and use colour evidence on the observed lid.
        outside_eye = ~cv2.dilate(
            opening[crop].astype("uint8"), np.ones((3, 3), np.uint8)
        ).astype(bool)
        contrast = bare[crop].astype(float).mean(2) - art[crop].astype(float).mean(2)
        # Exterior source ink remains valid even when it is lighter than the
        # darkest part of the lid. The opening protects the touching pupil.
        difference = art[crop].astype(float) - prior[..., :3].astype(float)
        matches_ink = (abs(difference.mean(2)) + 0.9 * np.ptp(difference, axis=2)) < 35
        shape = (
            guide
            | (src & outside_eye & matches_ink & (contrast > 18))
            | (prior[..., 3] >= 128)
        ) & allowed
        field = stroke_field(shape, allowed)
        colour = prior[..., :3].copy()
        # The transparent padding can carry a nearby accent's colour. It is
        # not pigment evidence for a newly recovered area of the lid.
        recovered = shape & (prior[..., 3] < 64)
        colour[recovered] = art[crop][recovered]
        if shape.any():
            _, labels = cv2.distanceTransformWithLabels(
                (~shape).astype(np.uint8),
                cv2.DIST_L2,
                5,
                labelType=cv2.DIST_LABEL_PIXEL,
            )
            palette = np.zeros((labels.max() + 1, 3), np.uint8)
            palette[labels[shape]] = colour[shape]
            colour = palette[labels]
    if options["width"] < 1:
        local_radius = cv2.dilate(field, np.ones((7, 7), np.uint8))
        field = field - (1 - options["width"]) * np.maximum(0.5, local_radius)
    if not (field > 0).any():
        return None
    geometry, texture = cut_stroke(cam, surface, field, colour, (x0, y0))
    return (geometry, texture) if len(geometry[1]) else None
