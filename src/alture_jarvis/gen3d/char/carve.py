# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)

"""Orthographic boundary constraints on a welded surface graph. Distances are world units."""

import heapq
import numpy as np

BACKGROUND, SKIN, HAIR, OTHER = -1, 0, 1, 2


def boundaries(render, reference, rows):
    a, b = np.asarray(render), np.asarray(reference)
    if a.ndim != 2 or a.shape != b.shape:
        raise ValueError("부위 그림 크기 불일치")
    src, dst, missed = [], [], []
    for y in rows:
        ends = []
        for labels in (a, b):
            skin = np.flatnonzero(labels[y] == SKIN)
            if len(skin) < 2:
                break
            l, r = int(skin[0]), int(skin[-1])
            if l == 0 or r == labels.shape[1] - 1 or (labels[y, l : r + 1] == HAIR).any():
                break
            ends.append((l, r, labels[y, l - 1], labels[y, r + 1]))
        if len(ends) != 2 or ends[0][2:] != ends[1][2:] or HAIR in ends[0][2:]:
            missed.append(int(y))
            continue
        src.extend((x, y) for x in ends[0][:2])
        dst.extend((x, y) for x in ends[1][:2])
    return np.array(src, int).reshape(-1, 2), np.array(dst, int).reshape(-1, 2), missed


def chin_boundaries(render, reference, rows, lateral):
    """Match the underside only in columns bracketed by visible cheek rows."""
    if not len(lateral) or not len(rows):
        return np.empty((0, 2), int), np.empty((0, 2), int)
    src, dst = [], []
    for x in range(int(lateral[:, 0].min()), int(lateral[:, 0].max()) + 1):
        ends = []
        for mask in (render, reference):
            ys = np.flatnonzero(mask[rows.start : rows.stop, x] == SKIN) + rows.start
            if not len(ys) or ys[-1] + 1 >= len(mask):
                break
            y = int(ys[-1])
            below = mask[y + 1, x]
            if below in (SKIN, HAIR) or (mask[ys[0] : y + 1, x] == HAIR).any():
                break
            ends.append((y, below))
        if len(ends) == 2 and ends[0][1] == ends[1][1]:
            src.append((x, ends[0][0]))
            dst.append((x, ends[1][0]))
    return np.array(src, int).reshape(-1, 2), np.array(dst, int).reshape(-1, 2)


def plane(delta, angle, unit):
    x, y = np.asarray(delta, float).T * unit
    theta = np.deg2rad(angle)
    return np.column_stack((x * np.cos(theta), x * np.sin(theta), -y))


def deform(points, edges, indices, moves, radius, *, cap=0.03, falloff=0.35):
    """Coincident UV splits share one graph node. Multiple views vote at each seed."""
    if not np.isfinite(radius) or radius <= 0:
        raise ValueError("머리 반경 오류")
    pts, inverse = np.unique(np.asarray(points, float), axis=0, return_inverse=True)
    inverse = inverse.ravel()
    seeds = inverse[np.asarray(indices, int)]
    delta = np.zeros_like(pts)
    np.add.at(delta, seeds, moves)
    count = np.bincount(seeds, minlength=len(pts))
    owners = np.flatnonzero(count)
    if not len(owners):
        return delta[inverse]
    delta[owners] /= count[owners, None]
    mag = np.linalg.norm(delta, axis=1)
    delta *= np.minimum(1.0, cap * radius / np.maximum(mag, 1e-20))[:, None]
    pairs = np.unique(np.sort(inverse[np.asarray(edges, int)], axis=1), axis=0)
    adj = [[] for _ in pts]
    for (a, b), length in zip(pairs, np.linalg.norm(pts[pairs[:, 0]] - pts[pairs[:, 1]], axis=1)):
        if a != b:
            adj[a].append((b, length))
            adj[b].append((a, length))
    sigma = falloff * radius
    distance = np.full(len(pts), np.inf)
    distance[owners] = 0
    source = np.arange(len(pts))
    queue = [(0.0, int(i)) for i in owners]
    while queue:
        d, i = heapq.heappop(queue)
        if d != distance[i]:
            continue
        for j, cost in adj[i]:
            nd = d + cost
            if nd <= 3 * sigma and nd < distance[j]:
                distance[j], source[j] = nd, source[i]
                heapq.heappush(queue, (nd, j))
    return (delta[source] * np.exp(-0.5 * (distance / sigma) ** 2)[:, None])[inverse]


def overlaps(a, b):
    result = {}
    for index, name in enumerate(("skin", "hair", "other")):
        union = (a == index) | (b == index)
        if union.any():
            result[name] = float(np.count_nonzero((a == index) & (b == index)) / union.sum())
    return result


def accept_holdout(before, after):
    return (
        bool(before)
        and before.keys() == after.keys()
        and all(np.isfinite(after[k]) and after[k] >= v for k, v in before.items())
    )


def face_ratios(points, height):
    """Section 7-12 ratios from visually checked front-view pixel landmarks."""
    if not np.isfinite(height) or height <= 0:
        raise ValueError("전신 높이 오류")
    p = {k: np.asarray(v, float) for k, v in points.items() if v is not None}

    def span(left, right, axis=0):
        return abs(float(p[right][axis] - p[left][axis])) if left in p and right in p else None

    def mean(*values):
        return float(np.mean(values)) if None not in values else None

    def ratio(x, y, factor=1):
        return factor * x / y if x is not None and y else None

    eye = mean(span("lo", "li"), span("ri", "ro"))
    gap = span("lc", "rc")
    cheek = span("face_l", "face_r")
    eye_y = mean(*(p[k][1] if k in p else None for k in ("lc", "rc")))
    chin_y = p["chin"][1] if "chin" in p else None
    mouth_y = mean(*(p[k][1] if k in p else None for k in ("ml", "mr")))
    depth = chin_y - eye_y if chin_y is not None and eye_y is not None else None
    placement = mouth_y - eye_y if mouth_y is not None and eye_y is not None else None
    return {
        "eye_centers_H": ratio(gap, height, 100),
        "inner_eye_over_eye": ratio(span("li", "ri"), eye),
        "eye_aspect": ratio(mean(span("lt", "lb", 1), span("rt", "rb", 1)), eye),
        "brow_gap_over_eye": ratio(span("bl", "br"), eye),
        "mouth_face_H": ratio(cheek, height, 100),
        "eye_over_face": ratio(eye, cheek),
        "centers_over_face": ratio(gap, cheek),
        "jaw_H": ratio(span("jaw_l", "jaw_r"), height, 100),
        "mouth_placement": ratio(placement, depth),
        "eye_chin_H": ratio(depth, height, 100),
        "mouth_over_centers": ratio(span("ml", "mr"), gap),
    }


PROFILE_LEVELS = np.array([0.1, 0.5, 0.8])


def read_profile(image, guides):
    """Follow the sloping jaw in a guided band, including where skin lies on skin."""
    from PIL import ImageFilter

    rgba = image.convert("RGBA")
    rgb = np.asarray(rgba.convert("RGB").filter(ImageFilter.GaussianBlur(0.65)), float)
    alpha = np.asarray(rgba.getchannel("A"), float)[..., None] / 255
    rgb = rgb * alpha + 80 * (1 - alpha)
    h, w = rgb.shape[:2]
    cx, eye, mouth, chin = (
        float(guides[k]) for k in ("center", "eye", "mouth", "chin")
    )
    if not 8 < cx < w - 9 or not 3 < eye < mouth - 4 < chin - 8 < h - 16:
        raise ValueError("얼굴 판독점이 그림을 벗어났다")

    # Chin shadow and lip crease are two distinct local features, each with its own guide.
    def vertical(hint, lip):
        x = round(cx)
        luminance = rgb.mean(2)
        if lip:
            lane = luminance[:, x - 4 : x + 5].mean(1)
            ys = np.arange(round(hint) - 4, round(hint) + 5)
            crease = (lane[ys - 2] + lane[ys + 2]) / 2 - lane[ys]
            peak = int(np.argmax(crease))
            sub = 0.0
            if 0 < peak < len(crease) - 1:
                a, mid, b = crease[peak - 1 : peak + 2]
                sub = np.clip(0.5 * (b - a) / max(2 * mid - a - b, 1e-8), -0.5, 0.5)
            return float(ys[peak] + sub)
        # The lowest part of a V is a small arc, not the boundary in one picked column.
        cols = np.arange(x - 7, x + 8)
        ys = np.arange(round(hint) - 8, round(hint) + 8)
        transition = abs(
            luminance[ys[:, None] - 1, cols] - luminance[ys[:, None] + 1, cols]
        )
        peak = transition.argmax(0)
        j = np.arange(len(cols))
        a = transition[np.maximum(peak - 1, 0), j]
        mid = transition[peak, j]
        b = transition[np.minimum(peak + 1, len(ys) - 1), j]
        sub = np.clip(0.5 * (b - a) / np.maximum(2 * mid - a - b, 1e-8), -0.5, 0.5)
        return float(np.percentile(ys[peak] + sub, 90))

    mouth, chin = vertical(mouth, True), vertical(chin, False)
    rows = mouth + PROFILE_LEVELS * (chin - mouth)
    ends = []
    for side, sign in (("left", 1), ("right", -1)):
        knots = np.asarray(guides[side], float)
        if knots.shape != (3,) or not np.isfinite(knots).all():
            raise ValueError("턱 윤곽 세 높이의 대략적 위치가 필요하다")
        # Trace a connected, sloping contour from cheek to chin. A brighter vertical
        # neck boundary can win on a single row but cannot form this path.
        ys = np.arange(int(rows[0]) - 3, int(chin) + 1)
        expected = np.interp(ys, np.r_[rows, chin], np.r_[knots, cx])
        expected[:3] = knots[0] + (ys[:3] - rows[0]) * (knots[1] - knots[0]) / (
            rows[1] - rows[0]
        )
        xx = np.arange(w)
        gradients = np.gradient(rgb, axis=(0, 1))
        previous = np.zeros(w)
        parents = []
        strengths = []
        for j, (row, hint) in enumerate(zip(ys, expected)):
            slope = expected[min(j + 1, len(ys) - 1)] - expected[max(j - 1, 0)]
            slope /= 2 if 0 < j < len(ys) - 1 else 1
            gy, gx = [v[row] for v in gradients]
            normal = np.linalg.norm(gx - slope * gy, axis=1)
            tangent = np.linalg.norm(slope * gx + gy, axis=1)
            strength = np.maximum(0.0, normal - 0.9 * tangent) / np.hypot(1, slope)
            reward = np.log1p(strength) - 0.028 * abs(xx - hint)
            reward[abs(xx - hint) > 16] = -1e6
            offsets = np.arange(-1, 5) * sign
            indices = xx[None, :] - offsets[:, None]
            choices = (
                previous[np.clip(indices, 0, w - 1)]
                - 0.36 * (offsets[:, None] - slope) ** 2
            )
            choices[(indices < 0) | (indices >= w)] = -1e6
            select = choices.argmax(axis=0)
            previous = reward + choices[select, xx]
            parents.append(indices[select, xx])
            strengths.append(strength)
        x = int(np.argmax(previous - 2.0 * abs(xx - cx)))
        path = []
        for j in reversed(range(len(ys))):
            a, m, b = (
                strengths[j][max(0, x - 1) : x + 2] if 0 < x < w - 1 else (0, 0, 0)
            )
            curvature = 2 * m - a - b
            dx = np.clip(0.5 * (b - a) / curvature, -0.5, 0.5) if curvature > 0 else 0
            path.append(x + dx)
            x = int(parents[j][x])
        path = np.array(path[::-1])
        if np.median([s[round(x)] for s, x in zip(strengths, path)]) < 3:
            raise ValueError("턱 명암 경계를 못 찾았다")
        ends.append(np.interp(rows, ys, path).tolist())
    widths = np.subtract(ends[1], ends[0])
    if np.any(widths <= 0) or np.any(np.diff(widths) >= 0):
        raise ValueError("턱 윤곽 순서 오류")
    return dict(
        center=cx,
        eye=eye,
        mouth=mouth,
        chin=chin,
        rows=rows.tolist(),
        left=ends[0],
        right=ends[1],
        widths=widths.tolist(),
        lower=(chin - mouth) / (chin - eye),
    )


def profile_delta(points, observed, target, *, front_depth, cap, depth_band=1.0):
    """Smooth displacement in projected pixels; positive depth points toward the camera."""
    x, y, depth = np.asarray(points, float).T
    eye, mouth, chin = [observed[k] for k in ("eye", "mouth", "chin")]
    cx = observed["center"]
    lower = (target["chin"] - target["mouth"]) / (target["chin"] - target["eye"])
    wanted = (mouth - lower * eye) / (1 - lower)
    height = chin - mouth
    levels = (y - mouth) / height

    def smooth(v):
        t = np.clip(v, 0, 1)
        return t * t * (3 - 2 * t)

    knots = np.r_[-1.0, -0.55, PROFILE_LEVELS, 1.0, 1.4]
    widths = np.asarray(observed["widths"])
    factors = np.asarray(target["widths"]) / widths - 1
    values = np.r_[0.0, 0.0, factors, factors[-1], 0.0]
    idx = np.searchsorted(knots, levels).clip(1, len(knots) - 1)
    t = smooth((levels - knots[idx - 1]) / (knots[idx] - knots[idx - 1]))
    gain = values[idx - 1] * (1 - t) + values[idx] * t
    # Leave lateral hair and the back of the head alone.
    half = np.interp(levels, PROFILE_LEVELS, widths / 2)
    lateral = 1 - smooth((abs(x - cx) - half - 2) / max(widths[0] * 0.17, 1))
    local = lateral * smooth((depth - front_depth) / depth_band)
    # Displace the cheek flanks. The central mouth crease remains an independent ruler.
    dx = (x - cx) * gain * smooth((abs(x - cx) / np.maximum(half, 1) - 0.35) / 0.35)
    dy = (wanted - chin) * np.clip(levels, 0, 1) * (1 - smooth((levels - 1) / 0.48))
    out = np.column_stack((dx * local, dy * local, np.zeros(len(x))))
    return (
        out
        * np.minimum(1.0, cap / np.maximum(np.linalg.norm(out, axis=1), 1e-12))[:, None]
    )


def jaw_iou(first, second):
    """Area overlap of measured jaw outlines in mouth-centred, whole-head pixel units."""
    length = max(p["chin"] - p["mouth"] for p in (first, second))
    y = np.arange(0, length, 0.125) + 0.0625

    def span(p):
        rows = np.r_[p["rows"], p["chin"]] - p["mouth"]
        edges = []
        for key in ("left", "right"):
            x = np.r_[p[key], p["center"]] - p["center"]
            edges.append(np.interp(y, rows, x, right=0.0))
        return edges

    a, b = span(first)
    c, d = span(second)
    intersection = np.maximum(0.0, np.minimum(b, d) - np.maximum(a, c)).sum()
    return float(intersection / ((b - a + d - c).sum() - intersection))


def smooth_face_offsets(points, edges, offsets, passes=2):
    """Relax only the displacement field on the welded face. Fixed exterior vertices stay fixed."""
    pts, inverse = np.unique(points, axis=0, return_inverse=True)
    inverse = inverse.ravel()
    total = np.zeros_like(pts)
    np.add.at(total, inverse, offsets)
    total /= np.bincount(inverse)[:, None]
    active = np.any(total != 0, axis=1)
    pairs = np.unique(np.sort(inverse[edges], axis=1), axis=0)
    a, b = pairs[pairs[:, 0] != pairs[:, 1]].T
    src, dst = np.r_[a, b], np.r_[b, a]
    counts = np.bincount(dst, minlength=len(pts))
    use = active & (counts > 0)
    for _ in range(passes):
        average = np.stack(
            [np.bincount(dst, weights=v[src], minlength=len(pts)) for v in total.T],
            axis=1,
        )
        total[use] = 0.8 * total[use] + 0.2 * average[use] / counts[use, None]
    return total[inverse]


def preserves_profile(candidate, original, reference):
    """The withheld outline and both lower widths must hold independently."""
    target = np.asarray(reference["widths"][1:])
    before = abs(np.asarray(original["widths"][1:]) - target)
    after = abs(np.asarray(candidate["widths"][1:]) - target)
    return bool(
        jaw_iou(candidate, reference) >= jaw_iou(original, reference) - 1e-9
        and np.all(after <= before + 1e-9)
    )


def jaw_target(observed, reference, drawing):
    """Transfer a registered drawing's two lower width ratios onto the baked head."""
    widths = np.asarray(observed["widths"], float).copy()
    widths[1:] *= (
        np.asarray(drawing["widths"])[1:] / np.asarray(reference["widths"])[1:]
    )
    return {**observed, "widths": widths.tolist()}


def jaw_field(points, observed, goal, *, front_depth):
    """Continuous lateral offsets in camera pixels, with a fixed upper face and back."""
    x, y, z = np.asarray(points).T
    height = observed["chin"] - observed["mouth"]
    level = (y - observed["mouth"]) / height
    x = x - observed["center"]
    widths = np.asarray(observed["widths"])
    spread = height * 0.42
    shifts = (np.asarray(goal["widths"])[1:] - widths[1:]) / 2
    amplitudes = shifts / np.tanh(widths[1:] / (2 * spread))

    def smooth(v):
        t = np.clip(v, 0, 1)
        return t * t * (3 - 2 * t)

    cheek, mid, low = PROFILE_LEVELS
    gain = amplitudes[0] * smooth((level - cheek) / (mid - cheek))
    gain += (amplitudes[1] - amplitudes[0]) * smooth((level - mid) / (low - mid))
    gain *= 1 - smooth((level - low) / 0.65)
    gain *= 1 - smooth((abs(x) - widths[1] * 0.60) / (0.8 * height))
    gain *= smooth((z - front_depth - 0.75 * height) / (1.3 * height))
    out = np.zeros_like(points, dtype=float)
    out[:, 0] = np.tanh(x / spread) * gain
    return out


def _hinges(tris):
    """Oriented manifold edges and opposite vertices. Skip boundaries and fans."""
    sides = np.concatenate([np.roll(tris, i, axis=1) for i in range(3)])
    keys = np.sort(sides[:, :2], axis=1)
    order = np.lexsort(keys.T)
    keys, sides = keys[order], sides[order]
    if len(keys) < 2:
        return np.empty((0, 4), dtype=int)
    matches = np.all(keys[1:] == keys[:-1], axis=1)
    idx = np.flatnonzero(
        matches & ~np.r_[False, matches[:-1]] & ~np.r_[matches[1:], False]
    )
    idx = idx[sides[idx, 0] == sides[idx + 1, 1]]
    return np.column_stack((sides[idx], sides[idx + 1, 2]))


def _hinge_normals(xyz):
    edge = xyz[:, 1] - xyz[:, 0]
    n = np.cross(edge, xyz[:, 2] - xyz[:, 0])
    m = np.cross(xyz[:, 3] - xyz[:, 0], edge)
    area = np.linalg.norm(n, axis=1)
    other = np.linalg.norm(m, axis=1)
    n /= np.maximum(area, 1e-20)[:, None]
    m /= np.maximum(other, 1e-20)[:, None]
    cosine = np.clip((n * m).sum(1), -1, 1)
    return np.arccos(cosine), edge, n, m, area, other


def fold_receipt(points, candidate, faces):
    """Count newly sharpened edges against the input, including UV seams."""
    points = np.asarray(points, float)
    candidate = np.asarray(candidate, float)
    unique, inv = np.unique(points, axis=0, return_inverse=True)
    inv = inv.ravel()
    tris = inv[np.asarray(faces)]
    _, first = np.unique(inv, return_index=True)
    if not np.array_equal(candidate[first][inv], candidate):
        raise ValueError("같은 위치의 이음매가 벌어졌다")
    hinges = _hinges(tris)
    before, _, _, _, a, b = _hinge_normals(unique[hinges])
    after, _, _, _, c, d = _hinge_normals(candidate[first][hinges])
    valid = (a > 1e-12) & (b > 1e-12)
    collapsed = valid & ((c <= 1e-12) | (d <= 1e-12))
    increase = np.degrees(after[valid] - before[valid])
    count = int(np.count_nonzero(increase > 10))
    return dict(
        edges=int(valid.sum()),
        over_10=count,
        over_20=int((increase > 20).sum()),
        max_increase=float(increase.max(initial=0)),
        collapsed=int(collapsed.sum()),
        accepted=bool(valid.any() and count <= 5 and not collapsed.any()),
    )


def relax_folds(points, faces, delta, *, trigger=4.0, passes=160):
    """Project excessive increases in dihedral angle back towards the original surface."""
    points = np.asarray(points, float)
    unique, inv = np.unique(points, axis=0, return_inverse=True)
    inv = inv.ravel()
    _, first = np.unique(inv, return_index=True)
    shifts = delta[first].copy()
    free = np.any(shifts != 0, axis=1)
    tris = inv[np.asarray(faces)]
    h = _hinges(tris)
    h = h[free[h].any(axis=1)]
    rest, _, _, _, area, other = _hinge_normals(unique[h])
    valid = (area > 1e-12) & (other > 1e-12)
    h, limit = h[valid], rest[valid] + np.deg2rad(trigger)
    rest_positions = unique[h]
    for _ in range(passes):
        xyz = rest_positions + shifts[h]
        angle, edge, n, m, area, other = _hinge_normals(xyz)
        active = angle > limit + 1e-5
        if not active.any():
            break
        ids = h[active]
        e = edge[active]
        a, _, c, d = xyz[active].transpose(1, 0, 2)
        # Gradients of signed hinge angle for the two opposite vertices.
        gc = (
            n[active]
            * (np.linalg.norm(e, axis=1) / np.maximum(area[active], 1e-14))[:, None]
        )
        gd = (
            m[active]
            * (np.linalg.norm(e, axis=1) / np.maximum(other[active], 1e-14))[:, None]
        )
        l2 = np.maximum((e * e).sum(1), 1e-14)
        gb = (
            -gc * (((c - a) * e).sum(1) / l2)[:, None]
            - gd * (((d - a) * e).sum(1) / l2)[:, None]
        )
        grad = np.stack((-gb - gc - gd, gb, gc, gd), axis=1)
        sign = np.sign(((d - a) * n[active]).sum(1))
        grad *= sign[:, None, None]
        grad *= free[ids][:, :, None]
        denom = np.maximum((grad**2).sum(axis=(1, 2)), 1e-14)
        moves = grad * ((limit[active] - angle[active]) / denom)[:, None, None]
        touched, index, count = np.unique(
            ids.ravel(), return_inverse=True, return_counts=True
        )
        for axis in range(3):
            shifts[touched, axis] += (
                np.bincount(index, weights=moves[:, :, axis].ravel()) / count
            )
    return shifts[inv]


# Surface finishing uses mesh units throughout. Reference fits are local graphs
# over the frontal tangent axes of the static head, never silhouettes or spheres.
def _unit_vectors(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-15)


def form_edges(tri):
    """Return welded edges and the two incident faces only for manifold hinges."""
    stacked = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    edges, inv, count = np.unique(
        np.sort(stacked, axis=1), axis=0, return_inverse=True, return_counts=True
    )
    order = np.argsort(inv.ravel(), kind="stable") % len(tri)
    starts = np.cumsum(count) - count
    two = count == 2
    return edges, two, np.column_stack((order[starts[two]], order[starts[two] + 1]))


FORM_MAX_STRETCH = 1.35


def form_stretch(p, q, tri):
    """Largest stretch or inverse stretch along ANY tangent direction at fixed UV."""

    def metric(v):
        a, b = (v[tri[:, 1:]] - v[tri[:, 0, None]]).transpose(1, 0, 2)
        return (a * a).sum(1), (a * b).sum(1), (b * b).sum(1)

    a, b, c = metric(p)
    d, e, f = metric(q)
    det = a * c - b * b
    valid = det > 1e-24
    den = np.where(valid, det, 1)
    trace = (c * d + a * f - 2 * b * e) / den
    prod = (d * f - e * e) / den
    high = (trace + np.sqrt(np.maximum(0, trace**2 - 4 * prod))) / 2
    low = prod / np.maximum(high, 1e-20)
    ratio = np.sqrt(np.maximum(high, 1 / np.maximum(low, 1e-20)))
    return np.where(
        valid, ratio, np.where(np.all(q[tri] == p[tri], axis=(1, 2)), 1.0, np.inf)
    )


def form_drawing(eyes, ends=None):
    """Compare mirrored curves in the drawing's eye-centre frame, retaining width."""
    centers = np.array(
        [[e["xs"].mean(), np.mean((e["top"] + e["bottom"]) / 2)] for e in eyes]
    )
    tangent = _unit_vectors(centers[1] - centers[0])
    up = np.array([-tangent[1], tangent[0]])
    curves = []
    arcs = []
    widths = []
    for i, e in enumerate(eyes):
        pts = np.column_stack((e["xs"], e["top"])) - centers[i]
        x = pts @ tangent * (1 if i == 0 else -1)
        y = pts @ up
        order = np.argsort(x)
        widths.append(float(np.ptp(x)))
        curves.append(np.interp(np.linspace(x.min(), x.max(), 65), x[order], y[order]))
        arcs.append(float(np.hypot(np.diff(x[order]), np.diff(y[order])).sum()))
    scale = np.mean(widths)
    rms = float(np.sqrt(np.mean((curves[0] - curves[1]) ** 2)) / scale)
    width_error = float(abs(widths[0] - widths[1]) / scale)
    terminal_error = (
        float(np.max(np.abs(np.diff(ends, axis=0))) / scale)
        if ends is not None
        else 0.0
    )
    # Allow for source pixel sampling at small resolutions.
    tolerance = max(1.5 / scale, 0.02)
    return dict(
        mirror=bool(max(rms, width_error, terminal_error) <= tolerance),
        terminal_error=terminal_error,
        terminal_px=ends,
        rms=rms,
        width_error=width_error,
        tolerance=tolerance,
        width_px=widths,
        arc_px=arcs,
        roll_deg=float(np.degrees(np.arctan2(*tangent[::-1]))),
    )


class FormPatch:
    """One labelled surface. Border vertices and artist landmarks remain anchored."""

    def __init__(self, p, tri, size, eye, locked=None):
        self.p = np.asarray(p, float)
        self.tri = np.asarray(tri, int)
        self.size = size
        self.eye = eye
        self.edges, two, self.pairs = form_edges(self.tri)
        self.hinges = self.edges[two]
        self.boundary = np.zeros(len(p), bool)
        self.boundary[self.edges[~two].ravel()] = True
        self.lock = self.boundary.copy()
        if locked is not None:
            self.lock |= locked
        self.nb = [set() for _ in p]
        for a, b in self.edges:
            self.nb[a].add(b)
            self.nb[b].add(a)
        self.spacing = float(
            np.median(np.linalg.norm(p[self.edges[:, 0]] - p[self.edges[:, 1]], axis=1))
        )

    def normals(self, q):
        t = q[self.tri]
        area = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        n = np.zeros_like(q)
        for j in self.tri.T:
            np.add.at(n, j, area)
        return _unit_vectors(area), _unit_vectors(n)

    def angles(self, normals):
        a, b = self.pairs.T
        return np.degrees(np.arccos(np.clip((normals[a] * normals[b]).sum(1), -1, 1)))

    def crease(self, angles):
        """Protect supported, near-straight chains, not isolated high-angle edges."""
        sharp = self.hinges[angles > 28]
        adj = {}
        for a, b in sharp:
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
        keep = np.zeros(len(self.p), bool)
        for a, b in sharp:
            chain = [a, b]
            for _ in range(2):
                chain.reverse()
                for _ in range(6):
                    i, j = chain[-2:]
                    candidates = [k for k in adj[j] if k not in chain]
                    if not candidates:
                        break
                    direction = _unit_vectors(self.p[j] - self.p[i])
                    cos = _unit_vectors(self.p[candidates] - self.p[j]) @ direction
                    if cos.max() < 0.78:
                        break
                    chain.append(candidates[np.argmax(cos)])
            d = self.p[chain]
            length = np.linalg.norm(np.diff(d, axis=0), axis=1).sum()
            if (
                len(chain) >= 6
                and length >= 5 * self.spacing
                and np.linalg.norm(d[-1] - d[0]) > 0.88 * length
            ):
                keep[chain[1:-1]] = True
        return keep

    def targets(self):
        p = self.p
        fn, vn = self.normals(p)
        angle = self.angles(fn)
        peak = np.zeros(len(p))
        for v in self.hinges.T:
            np.maximum.at(peak, v, angle)
        chain = self.crease(angle)
        ref = vn.copy()
        offset = np.zeros(len(p))
        noise = np.full(len(p), self.spacing)
        target = p.copy()
        bilateral = np.zeros_like(p)
        for i in np.flatnonzero((peak > 4) | self.eye):
            direct = self.nb[i]
            if not direct:
                continue
            known = {i}
            front = {i}
            for _ in range(4):
                front = set().union(*(self.nb[j] for j in front)) - known
                known |= front
            outer = np.array(sorted(known - direct - {i}), int)
            if len(outer) < 9:
                continue
            delta = p[outer] - p[i]
            radius = np.median(np.linalg.norm(delta[:, :2], axis=1))
            if radius < 1e-10:
                continue
            x, y, z = (delta / radius).T
            A = np.column_stack((np.ones_like(x), x, y, x * x, x * y, y * y))
            # Facing ring samples and radial distance, then robust residual reweighting.
            base = np.exp(-0.42 * (x * x + y * y)) * np.clip(vn[outer, 2], 0.02, 1) ** 2
            base *= np.where(peak[outer] > 48, 0.12, 1)
            weight = base
            for _ in range(3):
                w = np.sqrt(weight)
                coef, _, rank, _ = np.linalg.lstsq(A * w[:, None], z * w, rcond=1e-7)
                if rank < 6:
                    break
                err = abs(A @ coef - z)
                mad = np.median(err[base >= np.median(base)])
                weight = base / (1 + (err / max(0.006, 2 * mad)) ** 2)
            if rank < 6:
                continue
            normal = _unit_vectors(np.array([-coef[1], -coef[2], 1.0]))
            if normal[2] < 0.18:
                continue
            ref[i] = normal
            offset[i] = -coef[0] * radius * normal[2]
            noise[i] = max(0.00008 * self.size, 1.48 * mad * radius * normal[2])
            ids = np.array(sorted(direct))
            d = p[ids] - p[i]
            align = (vn[ids] @ normal).clip(-1, 1)
            w = np.exp(-np.square(np.linalg.norm(d, axis=1) / radius) - 4 * (1 - align))
            filtered = _unit_vectors(np.sum(vn[ids] * w[:, None], axis=0))
            bilateral[i] = filtered * np.average(d @ filtered, weights=w)
        inverted = (fn * _unit_vectors(ref[self.tri].mean(1))).sum(1) < 0
        folded = np.zeros(len(p), bool)
        folded[self.tri[inverted].ravel()] = True
        bump = (offset > np.maximum(2.8 * noise, 0.18 * self.spacing)) & (peak > 22)
        wing = (bump | folded) & (~chain | folded)
        rough = abs(offset) > np.maximum(
            1.6 * noise, (0.025 if self.eye else 0.055) * self.spacing
        )
        if self.eye:
            # Maintain the frontal gaze and specular coordinates exactly.
            use = rough
            target[use, 2] -= offset[use] / np.maximum(0.18, ref[use, 2])
        else:
            use = rough & ~chain & (peak > 8)
            target[use] += 0.55 * bilateral[use] - 0.45 * offset[use, None] * ref[use]
            target[wing] = p[wing] - offset[wing, None] * ref[wing]
            # Normal projection cannot open an overturned triangle in its own
            # plane. Redistribute only its folded fan in the fitted tangent plane.
            for i in np.flatnonzero(folded):
                d = p[sorted(self.nb[i])].mean(0) - p[i]
                target[i] += d - np.dot(d, ref[i]) * ref[i]
        if not self.eye and wing.any():
            target = self._attach_fold(target, wing, folded, ref, chain)
        target[self.lock] = p[self.lock]
        return dict(
            target=target,
            reference=ref,
            offset=offset,
            noise=noise,
            wing=wing,
            folded=inverted,
            chain=chain,
            peak=peak,
        )

    def _attach_fold(self, goal, wing, folded, normal, chain):
        """Integrate rest triangles rotated onto a healthy collar normal.

        Each individual rotated triangle is isometric. Shared vertices solve
        for a common position and the collar fixes the chart to the face.
        """
        p, tri = self.p, self.tri
        if not np.any(folded & ~self.lock):
            return goal
        support = wing.copy()
        for _ in range(3):
            support[self.edges[support[self.edges].any(1)].ravel()] = True
        support &= ~self.lock & (~chain | folded)
        fn, _ = self.normals(p)
        desired = _unit_vectors(normal[tri].mean(1))
        weight = np.mean(wing[tri], axis=1)
        reversed_face = (fn * desired).sum(1) < 0
        weight[reversed_face] = 1.0
        # A face almost facing backwards cannot use a normalized linear blend.
        axis = np.cross(fn, desired)
        fallback = _unit_vectors(p[tri[:, 1]] - p[tri[:, 0]])
        length = np.linalg.norm(axis, axis=1)
        axis = np.where(length[:, None] > 1e-8, _unit_vectors(axis), fallback)
        angle = np.arctan2(length, np.clip((fn * desired).sum(1), -1, 1)) * weight
        local = p[tri] - p[tri].mean(1, keepdims=True)
        ax = axis[:, None, :]
        rot = (
            local
            + np.sin(angle)[:, None, None] * np.cross(ax, local)
            + (1 - np.cos(angle))[:, None, None] * np.cross(ax, np.cross(ax, local))
        )
        # Small triangles need the same angular fidelity as their larger neighbours.
        radius = np.linalg.norm(local, axis=2).mean(1)
        weights = 1 / np.maximum(radius, self.spacing * 0.05) ** 2
        denom = np.bincount(
            tri.ravel(), weights=np.repeat(weights, 3), minlength=len(p)
        ).clip(1e-15)
        q = goal.copy()
        anchor = np.where(wing, 0.005, 0.025)[:, None]
        for _ in range(100):
            desired_pos = q[tri].mean(1, keepdims=True) + rot
            summed = np.zeros_like(q)
            np.add.at(
                summed,
                tri.ravel(),
                (weights[:, None, None] * desired_pos).reshape(-1, 3),
            )
            q[support] = ((1 - anchor) * summed / denom[:, None] + anchor * goal)[
                support
            ]
        # Unfold any remaining reversed projected areas with the local
        # reference held fixed. Weight by the free vertices on each triangle.
        # Targets are computed once. Only advance() may move exported vertices.
        reference = desired
        rest_area = np.linalg.norm(
            np.cross(p[tri[:, 1]] - p[tri[:, 0]], p[tri[:, 2]] - p[tri[:, 0]]), axis=1
        )
        for _ in range(50):
            a, b, c = q[tri].transpose(1, 0, 2)
            signed = (np.cross(b - a, c - a) * reference).sum(1)
            bad = (
                (signed < 0.08 * rest_area)
                & support[tri].any(1)
                & (rest_area > self.spacing**2 * 1e-5)
            )
            if not bad.any():
                break
            ids = tri[bad]
            n = reference[bad]
            gb = np.cross(c[bad] - a[bad], n)
            gc = np.cross(n, b[bad] - a[bad])
            grad = np.stack((-gb - gc, gb, gc), axis=1) * support[ids, None]
            scale = (0.10 * rest_area[bad] - signed[bad]) / np.maximum(
                1e-16, (grad * grad).sum((1, 2))
            )
            move = grad * scale[:, None, None]
            norm = np.linalg.norm(move, axis=2).max(1)
            move *= np.minimum(1, self.spacing * 0.15 / np.maximum(norm, 1e-15))[
                :, None, None
            ]
            out = np.zeros_like(q)
            np.add.at(out, ids.ravel(), move.reshape(-1, 3))
            q += out / np.bincount(ids.ravel(), minlength=len(q)).clip(1)[:, None]
        goal[support] = q[support]
        return goal

    def unfold_patch(self, field, band):
        """Fit the fixed collar normals while retaining the tangent metric of each face."""
        tri = self.tri[band[self.tri].any(1)]
        ids, local = np.unique(tri, return_inverse=True)
        tri = local.reshape(-1, 3)
        p = self.p[ids] / self.spacing
        free = band[ids] & ~self.lock[ids]
        q = p.copy()
        # Extend healthy collar normals across the connected fold. Independent
        # local fits on opposite sides of a thin flap can point in very
        # different directions even if both are individually well conditioned.
        local_ref = field["reference"][ids].copy()
        anchor = local_ref.copy()
        edges, _, _ = form_edges(tri)
        a, b = edges.T
        row, col = np.r_[a, b], np.r_[b, a]
        length = np.linalg.norm(p[row] - p[col], axis=1)
        weights = 1 / np.maximum(length, 0.12)
        reliable = (~field["wing"][ids]) & (field["peak"][ids] < 35)
        denom = np.bincount(row, weights=weights, minlength=len(p))
        for _ in range(36):
            average = np.zeros_like(p)
            np.add.at(average, row, weights[:, None] * local_ref[col])
            local_ref = _unit_vectors(
                average + denom[:, None] * reliable[:, None] * anchor
            )
        desired = _unit_vectors(local_ref[tri].mean(1))
        old = p[tri]
        edges = (old[:, 1:] - old[:, :1]).transpose(0, 2, 1)
        _, r = np.linalg.qr(edges, mode="reduced")
        usable = np.abs(np.linalg.det(r)) > 1e-8
        tri = tri[usable]
        desired = desired[usable]
        if not len(tri):
            return self.p.copy()
        inv = np.linalg.inv(r[usable])
        coeff = np.concatenate((-inv.sum(1, keepdims=True), inv), axis=1)
        rest_normal = _unit_vectors(
            np.cross(p[tri[:, 1]] - p[tri[:, 0]], p[tri[:, 2]] - p[tri[:, 0]])
        )
        reference = _unit_vectors(field["reference"][ids][tri].mean(1))
        original = (rest_normal * reference).sum(1)
        # A healthy triangle keeps its original direction. A reversed one
        # is steered through the tangent, with a nonzero facing margin.
        threshold = np.minimum(0.45, original)
        threshold[original < 0] = 0.45
        for _ in range(64):
            face = q[tri]
            b, c = (face[:, 1:] - face[:, :1]).transpose(1, 0, 2)
            cross = np.cross(b, c)
            n = _unit_vectors(cross)
            cos = (n * reference).sum(1)
            normal_derivative = (reference - cos[:, None] * n) / np.maximum(
                np.linalg.norm(cross, axis=1)[:, None], 1e-12
            )
            gb, gc = np.cross(c, normal_derivative), np.cross(normal_derivative, b)
            orientation = np.stack((-gb - gc, gb, gc), axis=1)
            active = cos < threshold
            orientation *= 2 * active[:, None, None]
            # Derivatives of the two lengths and the shear in the original
            # triangle's orthonormal tangent frame, including thin triangles.
            g = np.einsum("fvi,fvk->fik", face, coeff)
            u, v = g[:, :, 0], g[:, :, 1]
            lengths = np.linalg.svd(g, compute_uv=False)
            strain = np.maximum(lengths[:, 0], 1 / np.maximum(0.05, lengths[:, -1]))
            w = 1.3 * np.maximum(1, strain / 1.12) ** 4
            j1 = w[:, None, None] * coeff[:, :, 0, None] * u[:, None]
            j2 = w[:, None, None] * coeff[:, :, 1, None] * v[:, None]
            j3 = w[:, None, None] * (
                coeff[:, :, 0, None] * v[:, None] + coeff[:, :, 1, None] * u[:, None]
            )
            # Match the full normal as well as its sign. A sign-only solve can
            # merely move the crease to a neighbouring healthy triangle.
            denom = np.maximum(np.linalg.norm(cross, axis=1), 1e-12)
            differential = (
                np.eye(3)[None, :, :] - n[:, :, None] * n[:, None, :]
            ) / denom[:, None, None]
            db = np.cross(c[:, None, :], differential)
            dc = np.cross(differential, b[:, None, :])
            basis = np.stack((-db - dc, db, dc), axis=2)
            normal_target = np.where(
                ((original > 0.98) | field["chain"][ids][tri].all(1))[:, None],
                rest_normal,
                desired,
            )
            jac = np.concatenate(
                (np.stack((orientation, j1, j2, j3), axis=1), 0.85 * basis), axis=1
            )
            rhs = np.column_stack(
                (
                    2 * np.maximum(0, threshold - cos),
                    0.5 * w * (1 - (u * u).sum(1)),
                    0.5 * w * (1 - (v * v).sum(1)),
                    -w * (u * v).sum(1),
                    0.85 * (normal_target - n),
                )
            )

            def back(values):
                out = np.zeros_like(q)
                np.add.at(
                    out,
                    tri.ravel(),
                    np.einsum("fr,frvi->fvi", values, jac).reshape(-1, 3),
                )
                out[~free] = 0
                return out

            def normal_eq(delta):
                return back(np.einsum("frvi,fvi->fr", jac, delta[tri])) + 0.12 * delta

            residual = back(rhs)
            diag = np.full_like(q, 0.12)
            np.add.at(diag, tri.ravel(), (jac**2).sum(1).reshape(-1, 3))
            direction = residual / diag
            move = np.zeros_like(q)
            norm = (residual * direction).sum()
            for _ in range(55):
                if norm < 1e-14:
                    break
                h = normal_eq(direction)
                alpha = norm / max(1e-18, (h * direction).sum())
                move += alpha * direction
                residual -= alpha * h
                z = residual / diag
                new_norm = (residual * z).sum()
                direction = z + (new_norm / norm) * direction
                norm = new_norm
            speed = np.linalg.norm(move, axis=1).max()
            if speed < 1e-6:
                break
            q += move * min(0.65, 0.13 / max(1e-12, speed))
        target = self.p.copy()
        target[ids[free]] = q[free] * self.spacing
        return target

    def measure(self, q, field):
        fn, _ = self.normals(q)
        angles = self.angles(fn)
        ref = field["reference"]
        displacement = ((q - self.p) * ref).sum(1)
        residual = field["offset"] + displacement
        folded = (fn * _unit_vectors(ref[self.tri].mean(1))).sum(1) < 0
        protrudes = residual > np.maximum(2.8 * field["noise"], 0.18 * self.spacing)
        a, b = self.pairs.T
        # Change of neighbouring normal gradients, in degrees per local edge.
        mean = np.bincount(
            np.r_[a, b], weights=np.tile(angles, 2), minlength=len(fn)
        ) / np.maximum(1, np.bincount(np.r_[a, b], minlength=len(fn)))
        variation = abs(mean[a] - mean[b])
        return angles, folded, protrudes, variation

    def _relieve_strain(self, q, proposal, allowed, step):
        """Project each overstrained triangle in its material tangent frame.
        Adjacent unlocked skin shares the correction (Jacobi least squares).
        """
        p = self.p
        for _ in range(12):
            bad = form_stretch(p, proposal, self.tri) > 1.33
            if not bad.any():
                break
            tri = self.tri[bad]
            old = p[tri]
            new = proposal[tri]
            e = (old[:, 1:] - old[:, :1]).transpose(0, 2, 1)
            _, r = np.linalg.qr(e, mode="reduced")
            valid = abs(np.linalg.det(r)) > 1e-14 * self.size**2
            if not valid.any():
                break
            r = r[valid]
            tri = tri[valid]
            new = new[valid]
            gradient = (new[:, 1:] - new[:, :1]).transpose(0, 2, 1) @ np.linalg.inv(r)
            u, s, vh = np.linalg.svd(gradient, full_matrices=False)
            edges = ((u * np.clip(s, 1 / 1.30, 1.30)[:, None, :]) @ vh @ r).transpose(
                0, 2, 1
            )
            local = np.concatenate((np.zeros_like(edges[:, :1]), edges), axis=1)
            err = (
                local
                - local.mean(1, keepdims=True)
                - (new - new.mean(1, keepdims=True))
            )
            delta = np.zeros_like(q)
            np.add.at(delta, tri.ravel(), err.reshape(-1, 3))
            count = np.bincount(tri.ravel(), minlength=len(q)).clip(1)
            if self.eye:
                delta[:, :2] = 0
            proposal[allowed] += delta[allowed] / count[allowed, None]
            move = proposal - q
            proposal[:] = (
                q
                + move
                * np.minimum(1, step / np.maximum(1e-20, np.linalg.norm(move, axis=1)))[
                    :, None
                ]
            )
        return proposal

    def advance(
        self,
        field,
        symmetry,
        symmetry_vertices=(),
        correct_symmetry=None,
        regions=None,
        start=None,
    ):
        p = self.p
        q = (p if start is None else start).copy()
        goal = field["target"]
        fn0, _ = self.normals(p)
        log = []
        prev = self.measure(q, field)
        sym = symmetry(q)
        allowed = np.any(goal != p, axis=1)
        allowed[self.edges[allowed[self.edges].any(1)].ravel()] = True
        allowed &= ~(self.lock | field["chain"])
        groups = (
            []
            if regions is None
            else [
                np.any(regions[self.hinges] == name, axis=1)
                for name in np.unique(regions)
            ]
        )
        for k in range(40):
            remaining = goal - q
            step = self.size * (0.00075 if k < 12 else 0.00025)
            # Neighbours share a step fraction. Clipping each arrow separately
            # shears a small triangle even if all its vertices share a rotation.
            speed = np.linalg.norm(remaining, axis=1)
            for _ in range(3):
                nearby = speed[self.edges].max(1)
                np.maximum.at(speed, self.edges.ravel(), np.repeat(nearby, 2))
            delta = remaining * np.minimum(1, step / np.maximum(speed, 1e-20))[:, None]
            if abs(delta).max() < 1e-12:
                break
            accepted = False
            rejected_by = set()
            for trial in range(7):
                proposal = self._relieve_strain(
                    q, q + delta * 0.5**trial, allowed, step * 0.5**trial
                )
                before = self.normals(q)[0]
                reference = _unit_vectors(field["reference"][self.tri].mean(1))
                # A single sliver or rim correspondence cannot spend the
                # distortion budget of an unrelated cheek. Revert its own fan.
                for _ in range(24):
                    if (
                        len(symmetry_vertices)
                        and symmetry(proposal) > sym + 1e-8 * self.size
                    ):
                        rejected_by.add("대칭 오차")
                        if correct_symmetry:
                            correct_symmetry(proposal, q, allowed, step * 0.5**trial)
                        if symmetry(proposal) > sym + 1e-8 * self.size:
                            proposal[symmetry_vertices] = q[symmetry_vertices]
                    stretch = form_stretch(p, proposal, self.tri)
                    after = self.normals(proposal)[0]
                    bad = (stretch > FORM_MAX_STRETCH) | (
                        ((before * after).sum(1) <= 0)
                        & (np.linalg.norm(fn0, axis=1) > 0.5)
                    )
                    bad |= ((after * reference).sum(1) < 0) & ~prev[1]
                    if bad.any():
                        if (stretch > FORM_MAX_STRETCH).any():
                            rejected_by.add("UV 변형")
                        if np.any(bad & (stretch <= FORM_MAX_STRETCH)):
                            rejected_by.add("면 뒤집힘")
                        ids = self.tri[bad].ravel()
                        proposal[ids] = q[ids]
                        continue
                    variation = self.measure(proposal, field)[3] - prev[3]
                    worsening = [
                        g for g in groups if g.any() and variation[g].mean() > 1e-8
                    ]
                    if worsening:
                        rejected_by.add("부위 곡률")
                        masked = np.logical_or.reduce(worsening)
                        touched_faces = np.zeros(len(self.tri), bool)
                        touched_faces[self.pairs[masked].ravel()] = True
                        neighbors = self.pairs[touched_faces[self.pairs].any(1)].ravel()
                        nodes = self.tri[neighbors].ravel()
                        if not np.array_equal(proposal[nodes], q[nodes]):
                            proposal[nodes] = q[nodes]
                            continue
                    if variation.mean() <= 1e-8:
                        break
                    rejected_by.add("전체 곡률")
                    # A locally worsening fan should not stall an independent fold.
                    # Undo the largest positive contributions and recheck the
                    # realised, whole-surface change before accepting anything.
                    limit = np.quantile(variation[variation > 0], 0.88)
                    nodes = self.tri[self.pairs[variation >= limit]].ravel()
                    if np.array_equal(proposal[nodes], q[nodes]):
                        break
                    proposal[nodes] = q[nodes]
                stretch = form_stretch(p, proposal, self.tri)
                after = self.normals(proposal)[0]
                measure = self.measure(proposal, field)
                err = symmetry(proposal)
                curve = float(measure[3].mean())
                drift = float(
                    np.linalg.norm(proposal[self.lock] - p[self.lock], axis=1).max(
                        initial=0
                    )
                )
                movement = float(np.linalg.norm(proposal - q, axis=1).max(initial=0))
                if (
                    movement > 1e-12
                    and drift == 0
                    and stretch.max() <= FORM_MAX_STRETCH + 1e-6
                    and np.all(
                        (before * after).sum(1)[np.linalg.norm(fn0, axis=1) > 0.5] > 0
                    )
                    and measure[1].sum() <= prev[1].sum()
                    and all(
                        not g.any() or measure[3][g].mean() <= prev[3][g].mean() + 1e-8
                        for g in groups
                    )
                    and curve <= prev[3].mean() + 1e-8
                    and err <= sym + 1e-8 * self.size
                ):
                    q = proposal
                    sym = err
                    prev = measure
                    accepted = True
                    break
            log.append(
                dict(
                    step=k + 1,
                    accepted=accepted,
                    halvings=trial,
                    move=movement,
                    stretch=float(stretch.max()),
                    curvature=curve,
                    symmetry=float(err),
                    protected=drift,
                    reverted_for=sorted(rejected_by),
                    regional_curvature={}
                    if regions is None
                    else {
                        str(name): float(measure[3][g].mean())
                        for name, g in zip(np.unique(regions), groups)
                        if g.any()
                    },
                )
            )
            if not accepted:
                break
        return q, log
