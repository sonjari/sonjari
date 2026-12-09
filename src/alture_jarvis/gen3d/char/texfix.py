# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Measurements and proposals in a first-hit face image. Coordinates come from its features."""

import numpy as np
from PIL import Image, ImageFilter
from . import color

LUMA = np.array([0.2126, 0.7152, 0.0722])


def lum(rgb):
    return rgb @ LUMA / 255


def grow(m, r):
    if r < 1:
        return m.copy()
    a = (
        np.pad(np.asarray(m, np.int32), ((r + 1, r), (r + 1, r)))
        .cumsum(0, dtype=np.int32)
        .cumsum(1, dtype=np.int32)
    )
    k = 2 * r + 1
    return (a[k:, k:] - a[:-k, k:] - a[k:, :-k] + a[:-k, :-k]) > 0


def clusters(mask):
    # Union overlapping horizontal runs, including a one-pixel diagonal contact.
    padded = np.pad(mask, ((0, 0), (1, 1)))
    change = padded[:, 1:] != padded[:, :-1]
    ys, starts = np.where(change & padded[:, 1:])
    _, ends = np.where(change & ~padded[:, 1:])
    parent = list(range(len(starts)))
    rows = np.searchsorted(ys, np.arange(mask.shape[0] + 1))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for row in range(1, mask.shape[0]):
        j = rows[row - 1]
        for i in range(rows[row], rows[row + 1]):
            while j < rows[row] and ends[j] < starts[i]:
                j += 1
            k = j
            while k < rows[row] and starts[k] <= ends[i]:
                parent[root(k)] = root(i)
                k += 1
    groups = {}
    for i in range(len(ys)):
        groups.setdefault(root(i), []).append(i)
    for runs in groups.values():
        yield (
            np.repeat(ys[runs], ends[runs] - starts[runs]),
            np.concatenate([np.arange(starts[i], ends[i]) for i in runs]),
        )


def sclera_seeds(rgb, neutral):
    """Locate a dark pigmented disk between two aligned, bright scleral lobes."""
    h, w = neutral.shape
    y, x = np.indices(neutral.shape)
    regions = []
    for left, right in ((0.12, 0.49), (0.51, 0.88)):
        lobes = []
        for ys, xs in clusters(
            neutral & (x > w * left) & (x < w * right) & (y > h * 0.40) & (y < h * 0.72)
        ):
            if (
                len(xs) > 8
                and 0.015 * w < np.ptp(xs) < 0.19 * w
                and 0.02 * h < np.ptp(ys) < 0.13 * h
            ):
                mid = abs(ys - np.median(ys)) < max(2, np.ptp(ys) * 0.2)
                lobes.append((xs[mid].min(), xs[mid].max(), ys.min(), ys.max()))
        pairs = []
        for a in lobes:
            for b in lobes:
                height = min(a[3], b[3]) - max(a[2], b[2])
                width = b[0] - a[1]
                if height < 3 or not 0.6 * height <= width <= 2 * height:
                    continue
                top = (a[2] + b[2]) / 2
                bottom = (a[3] + b[3]) / 2
                cx = (a[1] + b[0]) / 2
                cy = (top + bottom) / 2
                oval = ((x - cx) / max(2, width / 2)) ** 2 + (
                    (y - cy) / max(2, (bottom - top) / 2)
                ) ** 2 <= 1
                seed = oval & (lum(rgb) < np.median(lum(rgb)[neutral]) - 0.12)
                if seed.sum() >= oval.sum() * 0.45:
                    pairs.append(([a[1], top, b[0], bottom], seed))
        if len(pairs) != 1:
            return []
        regions.append(pairs[0])
    return regions


def features(rgb, *, drawing=False):
    """Trace each opening from chromatic seeds and attached low-chroma sclera."""
    rgb = np.asarray(rgb, dtype=np.uint8)
    seeds = color.iris_regions(Image.fromarray(rgb))
    light = lum(rgb)
    r, g, b = rgb.astype(float).transpose(2, 0, 1)
    neutral = (
        (light > 0.40)
        & (light < 0.97)
        & ((rgb.max(2).astype(int) - rgb.min(2)) < 48)
        & (r - b < 34)
    )
    if len(seeds) != 2:
        seeds = sclera_seeds(rgb, neutral & (light > 0.55))
    if len(seeds) != 2:
        raise ValueError("사람 확인 · 두 눈의 색과 눈 뜬 자리를 구분할 수 없다")
    yy, xx = np.indices(light.shape)
    masks = {
        name: np.zeros(light.shape, bool)
        for name in ("opening", "iris", "white", "liner", "brow", "lower", "band")
    }
    eyes = []
    for box, seed in seeds:
        x0, y0, x1, y1 = box
        w = max(4, x1 - x0)
        h = max(4, y1 - y0)
        cx = (x0 + x1) / 2
        cy = (y0 + y1) / 2
        roi = (abs(xx - cx) < 2 * w) & (abs(yy - cy) < 0.71 * h)
        # Only neutral pixels in the connected eye basin can extend its outline.
        pupil = ((xx - cx) / (0.48 * w)) ** 2 + ((yy - cy) / (0.49 * h)) ** 2 < 1
        inside = (neutral | seed | pupil) & roi
        radius = 1
        extent = np.asarray(
            Image.fromarray(grow(inside, radius)).filter(
                ImageFilter.MinFilter(2 * radius + 1)
            )
        )
        pieces = [(y, x) for y, x in clusters(extent) if seed[y, x].any()]
        if len(pieces) != 1:
            raise ValueError("사람 확인 · 눈동자와 흰자가 연결되지 않았다")
        y, x = pieces[0]
        xs = np.unique(x)
        top = np.array([y[x == u].min() for u in xs])
        bottom = np.array([y[x == u].max() for u in xs])
        # Fill the pupil notch using neighbouring columns; keep the slant at both corners.
        radius = max(1, round(w * 0.10))
        for curve in (top, bottom):
            curve[:] = np.median(
                np.lib.stride_tricks.sliding_window_view(
                    np.pad(curve, radius, mode="edge"), 2 * radius + 1
                ),
                axis=1,
            )
        opening = np.zeros_like(roi)
        liner = opening.copy()
        brow = opening.copy()
        lower = opening.copy()
        for u, t, d in zip(xs, top, bottom):
            opening[t : d + 1, u] = True
            st = max(0, t - round(h * 1.2))
            rows = np.arange(st, t)
            dark = light[rows, u] < 0.33
            runs = np.split(rows[dark], np.flatnonzero(np.diff(rows[dark]) > 1) + 1)
            runs = [run for run in runs if len(run)]
            if runs and t - runs[-1][-1] <= max(3, 0.20 * h):
                last = runs.pop()
                # Trace the very dark contiguous core from the opening towards the brow.
                core = np.flatnonzero(light[last, u] < 0.09)
                if len(last) > 0.27 * h and len(core):
                    split = core[-1]
                    while split > 0 and light[last[split - 1], u] < 0.09:
                        split -= 1
                    if split >= max(2, h * 0.07) and len(last) - split >= 2:
                        brow[last[:split], u] = True
                        last = last[split:]
                liner[last, u] = True
            # A lighter brow may sit above the dark liner. Detect a local dark valley.
            end = np.flatnonzero(liner[:, u])
            end = int(end[0]) if len(end) else t
            rows = np.arange(max(1, end - round(h * 0.85)), max(1, end - 1))
            if len(rows):
                vals = light[rows, u]
                contrast = np.quantile(vals, 0.85) - vals
                # Prefer the nearest distinct valley above the lid.
                darkrows = rows[(contrast > 0.065) & (vals < 0.59)]
                bands = np.split(darkrows, np.flatnonzero(np.diff(darkrows) > 1) + 1)
                bands = [
                    a for a in bands if len(a) and len(a) < 0.52 * h and a[-1] < end - 1
                ]
                if bands:
                    band = max(bands, key=lambda a: np.mean(contrast[a - rows[0]]))
                    brow[band, u] = True
            lo = max(t, d - 1)
            hi = min(len(light), d + max(3, round(h * 0.18)) + 1)
            if hi > lo:
                k = lo + np.argmin(light[lo:hi, u])
                lower[k, u] = True
        # Reconcile the per-column split across the eyelid. An isolated dark speck
        # must not move the full brow/liner boundary up or down for one column.
        joined = brow | liner
        splitcols = []
        splitrows = []
        for u in xs:
            by = np.flatnonzero(brow[:, u])
            ly = np.flatnonzero(liner[:, u])
            if len(by) and len(ly) and by[-1] < ly[0]:
                splitcols.append(u)
                splitrows.append((by[-1] + ly[0]) / 2)
        if len(splitcols) >= 4:
            split = np.interp(xs, splitcols, splitrows)
            radius = max(1, round(w * 0.12))
            split = np.median(
                np.lib.stride_tricks.sliding_window_view(
                    np.pad(split, radius, mode="edge"), 2 * radius + 1
                ),
                axis=1,
            )
            for u, edge in zip(xs, split):
                above = np.arange(len(rgb)) < edge
                brow[:, u] = joined[:, u] & above
                liner[:, u] = joined[:, u] & ~above
        if drawing:
            # Require a valley bracketed by skin on both sides. A broad diagonal
            # shadow above the lid has a one-sided gradient and is not a brow.
            r = max(2, round(h * 0.13))
            channel = rgb.astype(float) / 255
            for u, t in zip(xs, top):
                lid = np.flatnonzero(liner[:, u])
                end = lid[0] if len(lid) else t
                rows = np.arange(
                    max(r, end - round(h * 1.15)), min(len(rgb) - r, end - r)
                )
                if not len(rows):
                    continue
                contrast = np.minimum(
                    channel[rows - r, u, 0] - channel[rows, u, 0],
                    channel[rows + r, u, 0] - channel[rows, u, 0],
                )
                peak = int(np.argmax(contrast))
                if contrast[peak] < 0.055:
                    continue
                part = contrast > max(0.035, 0.35 * contrast[peak])
                above = peak
                below = peak
                while above and part[above - 1]:
                    above -= 1
                while below + 1 < len(rows) and part[below + 1]:
                    below += 1
                brow[:, u] = False
                brow[rows[above : below + 1], u] = True
        # The inner and outer ink strokes sometimes extend beyond the white opening.
        # Continue an attached dark component from each corner without crossing skin.
        for j, direction in ((0, -1), (-1, 1)):
            corner = xs[j]
            zone = (
                (direction * (xx - corner) >= -1)
                & (direction * (xx - corner) <= 0.20 * w)
                & (yy >= top[j] - 0.48 * h)
                & (yy <= bottom[j] + 0.23 * h)
            )
            for rows, cols in clusters(zone & (light < 0.32)):
                if liner[rows, cols].any():
                    outside = direction * (cols - corner) > 0
                    liner[rows[outside], cols[outside]] = True
        width = xs[-1] - xs[0] + 1
        if width < 1.1 * w or width > 4 * w:
            raise ValueError("사람 확인 · 눈 끝의 신뢰 범위 부족")
        iris = opening & (pupil | seed | (~neutral & (abs(xx - cx) < w * 0.63)))
        white = opening & neutral & ~iris & (light < 0.94)
        if drawing:
            white &= (light >= 0.50) & (
                (rgb.max(2).astype(float) - rgb.min(2))
                < 0.12 * np.maximum(rgb.max(2), 1)
            )
        if not white.any():
            raise ValueError("사람 확인 · 흰자 표본 없음")
        band = (
            (xx >= xs[0])
            & (xx <= xs[-1])
            & (yy >= top.min() - h)
            & (yy <= bottom.max() + h * 0.15)
        )
        for key, m in zip(masks, (opening, iris, white, liner, brow, lower, band)):
            masks[key] |= m
        eyes.append(
            dict(xs=xs, top=top, bottom=bottom, span=float(width), height=float(h))
        )
    masks["eyes"] = eyes
    return masks


def eye_points(f):
    return np.array(
        [
            (e["xs"][j], (e["top"][j] + e["bottom"][j]) / 2)
            for e in f["eyes"]
            for j in (0, -1)
        ]
    )


def register(source, dest):
    """Least-squares similarity from the four corresponding opening corners."""
    a, b = np.asarray(source, float), np.asarray(dest, float)
    ac, bc = a - a.mean(0), b - b.mean(0)
    u, s, v = np.linalg.svd(ac.T @ bc)
    rot = u @ v
    if np.linalg.det(rot) <= 0 or s.sum() == 0:
        raise ValueError("눈 네 점 대응 오류")
    matrix = rot * (s.sum() / np.square(ac).sum())
    return lambda points: (np.asarray(points) - a.mean(0)) @ matrix + b.mean(0)


def frame_parts(f):
    pts = eye_points(f)
    left, right = pts[:, 0].min(), pts[:, 0].max()
    span = right - left
    cy = np.mean(pts[:, 1])
    cx = (left + right) / 2
    y, x = np.indices(f["opening"].shape)
    cheek = (abs(x - cx) < span * 0.61) & (y > cy) & (y < cy + span * 0.64)
    mouth = (
        (abs(x - cx) < span * 0.22) & (y > cy + 0.25 * span) & (y < cy + 0.60 * span)
    )
    return cheek, mouth


def matching_parts(rgb, f, goal, gf):
    """Lock an entire already-matched feature on either side, including its edges."""
    aligned = register(eye_points(f), eye_points(gf))
    locked = np.zeros(rgb.shape[:2], bool)
    for eye in f["eyes"]:
        for key in ("brow", "liner", "opening"):
            ys, xs = np.where(f[key][:, eye["xs"][0] : eye["xs"][-1] + 1])
            if not len(xs):
                continue
            xs += eye["xs"][0]
            pos = np.rint(aligned(np.column_stack((xs, ys)))).astype(int)
            if (pos < 0).any() or (pos >= np.array(goal.shape[1::-1])).any():
                continue
            if np.array_equal(rgb[ys, xs], goal[pos[:, 1], pos[:, 0]]):
                locked[ys, xs] = True
    return locked


def differences(base, goal, f):
    if base.shape != goal.shape:
        raise ValueError("승인 그림과 굽기 입력의 크기가 다르다")
    delta = np.max(abs(base.astype(int) - goal.astype(int)), axis=2)
    changed = delta > 4
    cheek, mouth = frame_parts(f)
    lips = np.zeros_like(mouth)
    for image in (base, goal):
        trace = mouth_trace(image, f)
        if trace is not None:
            cols, rows = trace
            lips[rows, cols] = True
    mouth &= grow(lips, max(2, round(f["eyes"][0]["height"] * 0.12)))
    eye = grow(f["opening"] | f["liner"] | f["lower"], 2)
    out = []
    span = f["eyes"][0]["span"]
    brow_near = grow(f["brow"], max(1, round(0.08 * span))) & ~f["opening"]
    for y, x in clusters(changed):
        sy, sx = max(0, y.min() - 2), max(0, x.min() - 2)
        patch = goal[sy : y.max() + 3, sx : x.max() + 3]
        mask = np.zeros(patch.shape[:2], bool)
        mask[y - sy, x - sx] = True
        ring = grow(mask, 2) & ~mask
        local = np.median(patch[ring], axis=0) if ring.any() else np.zeros(3)
        to_skin = (
            np.linalg.norm(goal[y, x] - local, axis=1).mean()
            < np.linalg.norm(base[y, x] - local, axis=1).mean()
        )
        if mouth[y, x].mean() > 0.7:
            kind = "mouth"
        elif brow_near[y, x].mean() > 0.45 and np.ptp(x) > 2 * np.ptp(y):
            kind = "brow"
        elif (
            eye[y, x].mean() > 0.45 and lum(goal[y, x]).mean() < lum(base[y, x]).mean()
        ):
            kind = "liner"
        elif (
            to_skin
            and abs(np.mean(lum(base[y, x])) - lum(local)) > 4 / 255
            and np.mean(np.linalg.norm(goal[y, x] - local, axis=1))
            <= max(
                12,
                np.percentile(np.linalg.norm(patch[ring] - local, axis=1), 90)
                if ring.any()
                else 0,
            )
            and local[0] > local[2] + 12
            and len(x) < 0.075 * span**2
            and (
                cheek[y, x].mean() > 0.8
                or (brow_near[y, x].any() and len(x) < 0.012 * span**2)
            )
        ):
            kind = "skin"
        else:
            kind = "확인"
        description = {"mouth": "입선 이동", "liner": "선 잇기", "확인": "사람 확인"}
        if kind == "skin":
            description[kind] = (
                "흉터 지움"
                if max(np.ptp(x), np.ptp(y)) > 2 * max(1, min(np.ptp(x), np.ptp(y)))
                else "점 지움"
            )
        if kind == "brow":
            description[kind] = (
                "덧선 지움"
                if lum(goal[y, x]).mean() > lum(base[y, x]).mean()
                else "눈썹 획"
            )
        out.append(dict(kind=kind, description=description[kind], y=y, x=x))
    return out


def failures(stats, baseline_blobs):
    limits = dict(
        protected=0,
        forks=0,
        blobs=baseline_blobs,
        iris99=0.01,
        gaps=0,
        white_error=0.03,
        orm_error=0,
        stripe_excess=0.03,
    )
    return [
        name
        for name, value in stats.items()
        if name in limits and (not np.isfinite(value) or value > limits[name])
    ]


def boxmean(a, r):
    a = np.asarray(a, float)
    p = np.pad(a, ((r + 1, r), (r + 1, r)), mode="edge").cumsum(0).cumsum(1)
    k = 2 * r + 1
    return (p[k:, k:] - p[:-k, k:] - p[k:, :-k] + p[:-k, :-k]) / (k * k)


def inpaint(rgb, mask, skin):
    """Interpolate locally from surrounding skin. No wraparound at image borders."""
    y, x = np.where(mask)
    if not len(x):
        return rgb.copy()
    r = max(3, int(np.sqrt(len(x)) * 0.65))
    r = min(r, max(4, int(0.035 * min(mask.shape))))
    crop = np.s_[
        max(0, y.min() - 2 * r) : y.max() + 2 * r + 1,
        max(0, x.min() - 2 * r) : x.max() + 2 * r + 1,
    ]
    target = mask[crop]
    src = rgb[crop].astype(float)
    known = skin[crop] & ~target
    if not known.any():
        raise ValueError("둘레 피부 표본 없음")
    n = boxmean(known, r)
    init = np.stack(
        [
            boxmean(channel * known, r) / np.maximum(n, 1e-12)
            for channel in src.transpose(2, 0, 1)
        ],
        axis=2,
    )
    init[n == 0] = np.median(src[known], axis=0)
    smooth = src.copy()
    smooth[target] = init[target]
    for _ in range(64):
        pad = np.pad(smooth, ((1, 1), (1, 1), (0, 0)), mode="edge")
        valid = np.pad(known | target, 1, mode="edge")
        count = np.zeros(target.shape)
        acc = np.zeros_like(smooth)
        for move in (
            np.s_[:-2, 1:-1],
            np.s_[2:, 1:-1],
            np.s_[1:-1, :-2],
            np.s_[1:-1, 2:],
        ):
            count += valid[move]
            acc += pad[move] * valid[move][:, :, None]
        mean = acc / np.maximum(count, 1)[:, :, None]
        smooth[target] = mean[target]
    result = rgb.copy()
    result[crop][target] = np.rint(smooth[target]).clip(0, 255)
    return result


def skin_pixels(rgb):
    r, g, b = rgb.astype(float).transpose(2, 0, 1)
    return (r - b > 14) & (r > g) & (lum(rgb) > 0.29)


def mouth_trace(rgb, feat):
    _, region = frame_parts(feat)
    light = lum(rgb)
    radius = max(2, round(feat["eyes"][0]["span"] * 0.05))
    valley = boxmean(light, radius) - light
    y, x = np.where(region)
    if not len(x):
        return None
    pts = eye_points(feat)
    mid = pts[:, 0].mean()
    eye_width = feat["eyes"][0]["span"]
    lines = []
    for ys, xs in clusters((valley > 0.065) & region):
        if (
            np.ptp(xs) > 0.22 * eye_width
            and np.ptp(xs) > np.ptp(ys) * 2
            and abs(xs.mean() - mid) < 0.25 * eye_width
        ):
            lines.append((ys, xs))
    if not lines:
        return None
    ys, xs = max(lines, key=lambda p: np.ptp(p[1]))
    cols = np.arange(xs.min(), xs.max() + 1)
    centers = [np.average(ys[xs == x], weights=valley[ys[xs == x], x]) for x in cols]
    rows = np.floor(np.asarray(centers) + 0.5).astype(int)
    return cols, rows


def height_bins(f):
    bins = np.full(f["white"].shape, -1, np.int8)
    for eye in f["eyes"]:
        for x, t, b in zip(eye["xs"], eye["top"], eye["bottom"]):
            ys = np.flatnonzero(f["white"][:, x])
            if len(ys) >= 4:
                a, d = ys.min(), ys.max()
                bins[ys, x] = np.minimum(4, (ys - a) * 5 // max(1, d - a + 1))
    return bins


def white_levels(rgb, bins):
    light = lum(rgb)
    if any(not (bins == i).any() for i in range(5)):
        raise ValueError("흰자 높이 표본 부족")
    return np.array([light[bins == i].mean() for i in range(5)])


def sclera_proposal(rgb, f, ref, rf):
    a, b = height_bins(f), height_bins(rf)
    out = rgb.copy()
    for i in range(5):
        source = rgb[a == i].astype(float)
        dest = ref[b == i].astype(float)
        if not len(source) or not len(dest):
            raise ValueError("흰자 높이 표본 부족")
        scaled = source * (dest.mean(0) / np.maximum(source.mean(0), 1))
        # Suppress isolated bright stripes within a height bin while retaining the gradient.
        limit = np.percentile(dest, 95, axis=0)
        scaled = np.minimum(scaled, limit)
        out[a == i] = np.rint(scaled).clip(0, 255)
    target_peak, _, _ = stripe(ref, rf)
    _, region, ridge = stripe(out, f)
    excess = np.maximum(0, ridge - target_peak)
    out[region] = np.rint(out[region].astype(float) - 255 * excess[region, None]).clip(
        0, 255
    )
    return f["white"], out


def lower_values(rgb, f):
    light = lum(rgb)
    mask = f["lower"]
    runs = 0
    peaks = []
    for e in f["eyes"]:
        xs = e["xs"]
        trim = max(1, round(0.12 * len(xs)))
        xs = xs[trim:-trim]
        vals = []
        for x in xs:
            row = np.flatnonzero(mask[:, x])[0]
            rad = max(1, round(0.04 * e["height"]))
            vals.append(light[max(0, row - rad) : row + rad + 1, x].min())
        gap = np.asarray(vals) > 60 / 255
        runs += int(np.sum(gap & ~np.r_[False, gap[:-1]]))
        peaks.append(max(vals, default=0) * 255)
    return runs, peaks


def upper_gaps(rgb, f):
    light = lum(rgb)
    broken = np.zeros_like(f["liner"])
    count = 0
    for eye in f["eyes"]:
        flags = []
        for x, y in zip(eye["xs"], eye["top"]):
            radius = max(2, round(eye["height"] * 0.5))
            flags.append(np.min(light[max(0, y - radius) : y + 1, x]) > 0.33)
        flags = np.asarray(flags)
        count += int((flags & ~np.r_[False, flags[:-1]]).sum())
        for x, y in zip(eye["xs"][flags], eye["top"][flags]):
            broken[max(0, y - max(2, round(eye["height"] * 0.09))) : y, x] = True
    return count, broken


def brow_tone(rgb, f):
    mask = f["brow"]
    around = grow(mask, 4) & ~mask & skin_pixels(rgb) & ~(f["liner"] | f["opening"])
    if not mask.any() or not around.any():
        return None
    a = np.median(rgb[mask], axis=0)
    b = np.median(rgb[around], axis=0)
    sat = lambda color: float(np.ptp(color) / max(1, color.max()))
    widths = mask.sum(0)
    return dict(
        rgb_ratio=(a / np.maximum(b, 1)).tolist(),
        luma_delta=float(lum(a) - lum(b)),
        saturation_delta=sat(a) - sat(b),
        width_median=float(np.median(widths[widths > 0])),
    )


def match_brow_ratio(rgb, stroke, observed, target):
    """Compensate the measured skin-relative RGB attenuation of a thin stroke."""
    gain = np.asarray(target["rgb_ratio"]) / np.maximum(observed["rgb_ratio"], 1 / 255)
    out = rgb.copy()
    out[stroke] = np.rint(rgb[stroke] * gain).clip(0, 255)
    return out


def small_blobs(rgb, f):
    limit = max(2, round(np.mean([e["span"] for e in f["eyes"]]) ** 2 * 0.001))
    return sum(len(y) < limit for y, x in clusters((lum(rgb) < 0.30) & f["band"]))


def brow_stroke(f, rf):
    stroke = np.zeros_like(f["brow"])
    zones = np.zeros_like(stroke)
    rows = np.arange(len(stroke))
    for e, re in zip(f["eyes"], rf["eyes"]):
        xs = e["xs"]
        centers = []
        cols = []
        thick = []
        for x in re["xs"]:
            inds = np.flatnonzero(rf["brow"][:, x])
            if len(inds):
                thick.append(len(inds))
        for x in xs:
            inds = np.flatnonzero(f["brow"][:, x])
            if len(inds):
                cols.append(x)
                centers.append(np.median(inds))
        if len(cols) < 4 or not thick:
            continue
        good = np.array(cols)
        mid = np.array(centers)
        # An outlying hair shadow cannot set the centreline of a stroke.
        polynomial = np.polynomial.Polynomial.fit(good, mid, 2)
        residual = abs(polynomial(good) - mid)
        keep = residual <= max(1, 2 * np.median(residual))
        if keep.sum() >= 3:
            polynomial = np.polynomial.Polynomial.fit(good[keep], mid[keep], 2)
        width = max(1, np.median(thick) * e["span"] / re["span"])
        for x in range(cols[0], cols[-1] + 1):
            phase = (x - cols[0]) / max(1, cols[-1] - cols[0])
            half = 0.5 * width * np.sin(np.pi * phase) ** 0.55
            line = polynomial(x)
            stroke[:, x] = abs(rows - line) <= max(0.5, half)
            zones[:, x] = abs(rows - line) <= max(width * 1.5, 3)
    allowed = ~(f["opening"] | f["liner"])
    return stroke & allowed, zones & allowed


def fork_mask(rgb, stroke, zone, liner=None):
    light = lum(rgb)
    r = max(1, round(np.sqrt(stroke.sum()) * 0.09))
    p = np.pad(light, ((r, r), (0, 0)), mode="edge")
    valley = (p[: -2 * r] + p[2 * r :]) * 0.5 - light
    other = zone & ~grow(stroke, 1) & (valley > 0.03)
    if liner is not None:
        # A monotone transition into the lid contour is one line. A second stroke
        # has a lighter interval between its valley and the nearest liner pixel.
        for y, x in zip(*np.where(other)):
            ly = np.flatnonzero(liner[:, x])
            if len(ly):
                j = ly[np.argmin(abs(ly - y))]
                if (
                    abs(j - y) <= r
                    and light[min(j, y) : max(j, y) + 1, x].max()
                    <= max(light[y, x], light[j, x]) + 0.03
                ):
                    other[y, x] = False
    mask = np.zeros_like(zone)
    count = 0
    for ys, xs in clusters(other):
        if np.ptp(xs) >= max(3, r + 1) and np.ptp(xs) > np.ptp(ys):
            mask[ys, xs] = True
            count += 1
    return count, mask


def fork_count(rgb, stroke, zone, liner=None):
    return fork_mask(rgb, stroke, zone, liner)[0]


def brow_proposal(rgb, f, ref, rf):
    stroke, zone = brow_stroke(f, rf)
    skin = skin_pixels(rgb)
    feather = max(2, round(np.mean([e["height"] for e in f["eyes"]]) * 0.09))
    allowed = grow(zone | f["brow"], feather) & ~(f["liner"] | f["opening"])
    clear = inpaint(rgb, allowed, skin)
    near = grow(rf["brow"], 4) & ~rf["brow"] & skin_pixels(ref)
    if not near.any() or not stroke.any():
        raise ValueError("눈썹과 둘레 피부의 색조 표본 부족")
    backdrop = inpaint(
        ref, rf["brow"], skin_pixels(ref) & ~(rf["liner"] | rf["opening"])
    )
    ratio = np.median(ref[rf["brow"]] / np.maximum(backdrop[rf["brow"]], 1), axis=0)
    clear[stroke] = np.rint(clear[stroke] * ratio).clip(0, 255)
    return allowed, clear


def _lid_curve(x, samples, at):
    """Cubic Hermite curve through seven locally fitted contour landmarks."""
    x = np.asarray(x, float)
    nodes = np.linspace(x[0], x[-1], 7)
    width = (x[-1] - x[0]) / 6
    values = []
    for knot in nodes:
        use = abs(x - knot) <= max(2, width * 0.78)
        if not use.any():
            values.append(np.interp(knot, x, samples))
            continue
        local = x[use] - knot
        slope = np.polyfit(local, samples[use], 1)[0] if len(local) > 1 else 0.0
        values.append(np.median(samples[use] - slope * local))
    values = np.array(values)
    slopes = np.gradient(values, nodes)
    phase = np.clip((at - nodes[0]) / width, 0, 6)
    k = np.minimum(phase.astype(int), 5)
    t = phase - k
    return (
        (2 * t**3 - 3 * t**2 + 1) * values[k]
        + (t**3 - 2 * t**2 + t) * width * slopes[k]
        + (-2 * t**3 + 3 * t**2) * values[k + 1]
        + (t**3 - t**2) * width * slopes[k + 1]
    )


def _contour(xs, observed, upper):
    """Opening samples bound a smooth arc. A pupil notch cannot pull the lid inward."""
    side = 1 if upper else -1
    y = side * np.asarray(observed, float)
    radius = max(1, round(len(xs) * 0.022))
    median = np.median(
        np.lib.stride_tricks.sliding_window_view(
            np.pad(y, radius, mode="edge"), 2 * radius + 1
        ),
        axis=1,
    )
    hull = []
    for i in range(len(xs)):
        while len(hull) >= 2:
            j, k = hull[-2:]
            if (median[k] - median[j]) * (xs[i] - xs[k]) < (median[i] - median[k]) * (
                xs[k] - xs[j]
            ):
                break
            hull.pop()
        hull.append(i)
    envelope = np.interp(xs, xs[hull], median[hull])
    return side * _lid_curve(xs, envelope, xs)


def lid_reference(rgb, f, ref, rf):
    """Corresponding drawing pixels; never move the mesh eyelid to a drawing coordinate."""
    target = np.zeros_like(rgb)
    zone = np.zeros(rgb.shape[:2], bool)
    for e, re in zip(f["eyes"], rf["eyes"]):
        xs, rx = e["xs"], re["xs"]
        scale = np.ptp(rx) / np.ptp(xs)
        x = np.arange(
            max(0, int(xs[0] - 0.24 * e["span"])),
            min(rgb.shape[1], int(xs[-1] + 0.24 * e["span"]) + 1),
        )
        u = rx[0] + (x - xs[0]) * scale
        top = np.interp(x, xs, e["top"])
        yy = np.arange(len(rgb))[:, None]
        rows = np.interp(u, rx, re["top"]) + (yy - top) * scale
        target[:, x] = ref[
            np.rint(rows).astype(int).clip(0, len(ref) - 1),
            np.rint(u).astype(int).clip(0, ref.shape[1] - 1),
        ]
        zone[:, x] = (yy >= top - e["height"] * 0.85) & (
            yy <= np.maximum(top + 3, np.interp(x, xs, e["bottom"]))
        )
    span = sum(e["span"] for e in f["eyes"])
    return dict(
        rgb=target,
        zone=zone,
        area_limit=max(2, int(np.ceil(span * 0.04))),
        component_limit=max(1, int(np.ceil((span * 0.01) ** 2))),
    )


def dark_receipt(base, pic, guide):
    wrong = (
        guide["zone"]
        & (pic.max(2) < 60)
        & (base.max(2) >= 60)
        & (guide["rgb"].max(2) >= 60)
    )
    sizes = [len(ys) for ys, _ in clusters(wrong)]
    area = sum(sizes)
    largest = max(sizes, default=0)
    return dict(
        area=area,
        largest=largest,
        components=len(sizes),
        area_limit=guide["area_limit"],
        component_limit=guide["component_limit"],
        accepted=area <= guide["area_limit"] and largest <= guide["component_limit"],
    )


def _lid_profile(ref, rf, e, upper):
    xs = e["xs"]
    measured = rf["liner"] if upper else rf["lower"]
    lip = e["top"] if upper else e["bottom"]
    widths = np.zeros(len(xs))
    centers = np.full((len(xs), 3), np.nan)
    edges = centers.copy()
    for i, (x, y) in enumerate(zip(xs, lip)):
        col = np.flatnonzero(measured[:, x])
        if not len(col):
            continue
        col = col[abs(col - y) <= max(4, 0.58 * e["height"])]
        if not len(col):
            continue
        if not upper:
            # Grow the sampled trough only while it stays distinct from nearby skin.
            trough = int(col[-1])
            radius = max(2, round(0.12 * e["height"]))
            col = np.arange(max(0, trough - radius), min(len(ref), trough + radius + 1))
            col = col[
                (lum(ref[col, x]) <= lum(ref[trough, x]) + 0.065)
                & ~rf["white"][col, x]
                & ~rf["iris"][col, x]
            ]
        ink = ref[col, x]
        if upper and len(ink):
            warm = (ink[:, 0].astype(int) >= ink[:, 1]) & (
                ink[:, 0].astype(int) > ink[:, 2].astype(int) + 2
            )
            if warm.any():
                ink = ink[warm]
        if len(ink) == 0:
            continue
        if np.min(lum(ink)) > 0.55:
            continue
        widths[i] = len(ink)
        order = np.argsort(lum(ink))
        centers[i] = np.median(ink, axis=0)
        edges[i] = np.median(ink[order[len(ink) // 2 :]], axis=0)
    # Verify evidence outside the pupil; an iris rim on an unlined eye is not a lid.
    ok = widths > 0
    outside = (np.arange(len(xs)) < len(xs) * 0.25) | (
        np.arange(len(xs)) > len(xs) * 0.75
    )
    if (outside & ok).sum() < max(3, 0.14 * len(xs)):
        return None

    def smoothed(values):
        return _lid_curve(xs, np.interp(xs, xs[ok], values[ok]), xs)

    core = np.stack([smoothed(c) for c in centers.T], axis=1).clip(0, 255)
    edge = np.stack([smoothed(c) for c in edges.T], axis=1).clip(0, 255)
    thickness = _lid_curve(xs, widths, xs).clip(0, widths.max())
    # The first rise to half the typical interior width measures each fade.
    # Keep unresolved subpixel endpoints antialiased over one sample.
    interior = thickness[len(xs) // 4 : len(xs) - len(xs) // 4]
    half = max(1.0, np.median(interior) * 0.5)
    full = np.flatnonzero(thickness >= half)
    fade = (1 + full[0], len(xs) - full[-1]) if len(full) else (1, 1)
    taper = np.minimum(
        (xs - xs[0] + 0.5) / fade[0], (xs[-1] - xs + 0.5) / fade[1]
    ).clip(0, 1)
    curve = _lid_curve(xs, lip, xs)
    phase = np.r_[0, np.cumsum(np.hypot(1, np.diff(curve)))]
    phase /= phase[-1]
    return dict(
        fade=fade,
        phase=phase,
        width=np.where(
            widths > 0,
            np.maximum(np.minimum(widths, 2), thickness * taper),
            thickness * taper,
        ),
        core=core,
        edge=edge,
        curve=curve,
    )


def lid_branches(ref, features, eye, side):
    """Trace isolated warm ink outside a corner. An unresolved fan supplies no strokes."""
    rgb = ref.astype(float)
    light = lum(rgb)
    radius = max(2, round(eye["span"] * 0.045))
    contrast = boxmean(light, radius) - light
    result = []
    for tag, j in (
        ("inner", -1 if side == 0 else 0),
        ("outer", 0 if side == 0 else -1),
    ):
        x0 = int(eye["xs"][j])
        y0 = int(eye["top"][j])
        direction = 1 if j == -1 else -1
        limit = max(3, round(eye["span"] * 0.23))
        columns = x0 + direction * np.arange(limit + 1)
        columns = columns[(columns >= 0) & (columns < ref.shape[1])]
        lo = max(0, y0 - round(0.55 * eye["height"]))
        hi = min(len(ref), y0 + round(0.30 * eye["height"]) + 1)
        if hi <= lo or len(columns) < 3:
            continue
        region = np.s_[lo:hi, columns]
        warm = (rgb[:, :, 0] >= rgb[:, :, 1]) & (rgb[:, :, 0] > rgb[:, :, 2])
        binary = (light[region] < 0.46) & (contrast[region] > 0.045) & warm[region]
        # Follow each narrow terminal run towards its root. Connected-component
        # counting alone collapses all branches when they share the same stem.
        runs = []
        for col in binary.T:
            idx = np.flatnonzero(col)
            runs.append(
                [
                    part
                    for part in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1)
                    if len(part)
                ]
            )
        leaves = []
        for k in range(3, len(runs)):
            for part in runs[k]:

                def near(a, b):
                    return a[0] <= b[-1] + 2 and b[0] <= a[-1] + 2

                if k + 1 < len(runs) and any(near(part, nxt) for nxt in runs[k + 1]):
                    continue
                if len(part) > max(3, 0.05 * eye["span"]):
                    continue
                path = [part]
                for j0 in range(k - 1, -1, -1):
                    adj = [v for v in runs[j0] if near(v, path[-1])]
                    if not adj:
                        break
                    path.append(
                        min(adj, key=lambda v: abs(np.median(v) - np.median(path[-1])))
                    )
                start = k + 1 - len(path)
                if start > 1 or len(path) < max(4, 0.035 * eye["span"]):
                    continue
                x = np.arange(start, k + 1)
                path = path[::-1]
                y = np.array([np.median(v) for v in path]) + lo
                thickness = float(np.median([len(v) for v in path[len(path) // 2 :]]))
                if thickness > max(3, 0.045 * eye["span"]):
                    continue
                fit = np.polynomial.Polynomial.fit(x, y - y0, 2)(x)
                if np.mean(abs(fit - (y - y0))) > 1.5:
                    continue
                if tag == "outer" and fit[-1] > fit[0]:
                    continue
                if any(abs(k - end) < 3 and abs(y[-1] - h) < 3 for end, h in leaves):
                    continue
                leaves.append((k, y[-1]))
                result.append(
                    dict(
                        corner=tag,
                        direction=direction,
                        dx=x.tolist(),
                        dy=fit.tolist(),
                        width=thickness,
                        angle=float(
                            np.degrees(np.arctan2(fit[-1] - fit[0], k - start))
                        ),
                        length=float(np.hypot(np.diff(x), np.diff(fit)).sum()),
                        color=np.median(
                            ref[np.rint(y).astype(int), columns[x]], axis=0
                        ).tolist(),
                    )
                )
    return result


def _lid_paint(rgb, f, ref, rf):
    mask = np.zeros(rgb.shape[:2], bool)
    coverage = np.zeros(mask.shape, float)
    ink = np.zeros_like(rgb, dtype=float)
    mapped = lid_reference(rgb, f, ref, rf)
    fit = register(eye_points(rf), eye_points(f))
    unit = fit([[0, 0], [1, 0]])
    scale = np.linalg.norm(unit[1] - unit[0])
    for side, (eye, re) in enumerate(zip(f["eyes"], rf["eyes"])):
        xs = eye["xs"]
        width = eye["span"]
        if np.median(eye["bottom"] - eye["top"]) < 0.06 * width:
            raise ValueError("눈이 충분히 열리지 않아 윤곽을 판독할 수 없다")
        for upper in (True, False):
            profile = _lid_profile(ref, rf, re, upper)
            if profile is None:
                continue
            raw = eye["top"] if upper else eye["bottom"]
            curve = _contour(xs, raw, True) if upper else _lid_curve(xs, raw, xs) + 0.5
            if upper:
                curve -= 0.5
            arc = np.r_[0, np.cumsum(np.hypot(1, np.diff(curve)))]
            phase = arc / arc[-1]
            thickness = np.interp(phase, profile["phase"], profile["width"]) * scale
            if upper:
                # The two boundaries of one ribbon are smooth. A reference
                # column crossing a lash or pupil cannot create a second peak.
                outer_curve = np.polynomial.Polynomial.fit(xs, curve - thickness, 2)(xs)
                thickness = (curve - outer_curve).clip(0, thickness.max())
                # Match a measured outer upturn on the skin side. Keep the
                # opening contact fixed and account for the mesh's own tilt.
                outward = phase if side == 0 else 1 - phase
                end = 0 if side == 0 else -1
                ref_phase = 0.125 if side == 0 else 0.875
                shoulder_ref = np.searchsorted(profile["phase"], ref_phase)
                rise = profile["curve"][shoulder_ref] - profile["curve"][end]
                if rise > 1:
                    shoulder = np.argmin(abs(outward - 0.125))
                    existing = outer_curve[shoulder] - outer_curve[end]
                    weight = (1 - outward / 0.125).clip(0, 1)
                    thickness += (
                        max(0, rise * scale - existing) * weight**2 * (3 - 2 * weight)
                    )
                # Round off each terminal cap over its measured half-width.
                thickness *= np.minimum(
                    (xs - xs[0] + 0.5) / max(1, thickness[0] * 0.5),
                    (xs[-1] - xs + 0.5) / max(1, thickness[-1] * 0.5),
                ).clip(0, 1)
            core = np.column_stack(
                [np.interp(phase, profile["phase"], v) for v in profile["core"].T]
            )
            edge = np.column_stack(
                [np.interp(phase, profile["phase"], v) for v in profile["edge"].T]
            )
            extension = max(2, round(width * 0.32))
            cols = np.arange(
                max(0, xs[0] - extension), min(rgb.shape[1], xs[-1] + extension + 1)
            )
            y = np.arange(len(rgb))[:, None]
            contact = np.interp(cols, xs, curve)
            dist = (contact - y) if upper else (y - contact)
            within = (cols >= xs[0]) & (cols <= xs[-1])
            thick = np.interp(cols, xs, thickness)
            opacity = np.minimum(dist + 1, thick - dist + 0.5).clip(0, 1) * within
            # Erase the old baked pigment on the skin side, including canthal tails.
            low = np.interp(cols, xs, raw)
            outer = (low - y) if upper else (y - low)
            corridor = (outer >= -max(2, 0.16 * eye["height"])) & (
                outer <= eye["height"] * (0.90 if upper else 0.48)
            )
            old = grow((lum(rgb[:, cols]) < 0.47) & corridor, 2) & corridor
            # Erase actual canthal ink, without flooding into dark temple hair.
            trail = grow(f["liner"] | f["lower"], 2)[:, cols]
            nasal = cols > xs[-1] if side == 0 else cols < xs[0]
            old &= within | trail | nasal
            active = (old | (opacity > 0)) & ~(f["white"] | f["iris"])[:, cols]
            mask[:, cols] |= active
            blend = (2 * abs(dist / np.maximum(thick, 1) - 0.5)).clip(0, 1) ** 2
            k = (cols - xs[0]).clip(0, len(xs) - 1)
            color = (
                core[k][None, :, :] * (1 - blend[:, :, None])
                + edge[k][None, :, :] * blend[:, :, None]
            )
            if upper:
                # Darkened sclera can be missed by the opening detector. Retain
                # that eye-side shading below the fitted contact, away from skin.
                inside = (dist < 0) & within & (y < low) & active
                eye_side = np.clip(-dist / np.maximum(1, low - contact), 0, 1)
                sampled = rgb[:, cols].astype(float)
                shadow = (
                    core[k][None, :, :] * (1 - eye_side[:, :, None])
                    + sampled * eye_side[:, :, None]
                )
                shade_pixels = inside & (lum(sampled) < 0.4)
                tile = ink[:, cols]
                tile[shade_pixels] = shadow[shade_pixels]
                ink[:, cols] = tile
                coverage[:, cols] = np.maximum(
                    coverage[:, cols], shade_pixels.astype(float)
                )
            coverage[:, cols] = np.maximum(coverage[:, cols], opacity * active)
            write = (opacity > 0) & active
            tile = ink[:, cols]
            tile[write] = color[write]
            ink[:, cols] = tile
        if _lid_profile(ref, rf, re, True) is not None:
            for branch in lid_branches(ref, rf, re, side):
                direction = branch["direction"]
                j = -1 if direction == 1 else 0
                offsets = np.arange(0, int(max(branch["dx"]) * scale) + 1)
                cols = eye["xs"][j] + direction * offsets
                valid = (cols >= 0) & (cols < rgb.shape[1])
                cols = cols[valid]
                offsets = offsets[valid]
                line = eye["top"][j] + scale * np.interp(
                    offsets / scale, branch["dx"], branch["dy"]
                )
                thick = (
                    branch["width"]
                    * scale
                    * (1 - offsets / (1 + scale * max(branch["dx"])))
                )
                alpha = (
                    thick * 0.5 + 0.5 - abs(np.arange(len(rgb))[:, None] - line)
                ).clip(0, 1)
                active = alpha > 0
                mask[:, cols] |= active
                tile = ink[:, cols]
                tile[active] = branch["color"]
                ink[:, cols] = tile
                coverage[:, cols] = np.maximum(coverage[:, cols], alpha)
    mask &= ~(f["white"] | f["iris"])
    if not mask.any():
        return mask, rgb.copy(), coverage
    clear = inpaint(rgb, mask, skin_pixels(rgb) & ~mask & ~f["brow"] & ~f["opening"])
    result = rgb.copy()
    colors = clear * (1 - coverage[:, :, None]) + ink * coverage[:, :, None]
    result[mask] = np.rint(colors[mask]).clip(0, 255)
    # Never introduce black where the corresponding source drawing carries colour.
    wrong = (
        mask & (rgb.max(2) >= 60) & (result.max(2) < 60) & (mapped["rgb"].max(2) >= 60)
    )
    value = result[wrong].astype(int)
    result[wrong] = np.clip(value + (60 - value.max(1))[:, None], 0, 255)
    return mask, result, coverage


def lid_measure(pic, f, ref, rf):
    """Measure rendered ink runs independently of the proposed stroke's mask."""
    light = lum(pic)
    colors = []
    widths = []
    rough = [[], []]
    missing = 0
    checked = 0
    for eye, other in zip(f["eyes"], rf["eyes"]):
        profile = _lid_profile(ref, rf, other, True)
        if profile is None:
            continue
        xs = eye["xs"]
        upper = eye["top"]
        axis = _lid_curve(xs, upper, xs)
        surrounding = (
            grow(f["liner"] | f["opening"], max(2, round(eye["height"] * 0.25)))
            & skin_pixels(pic)
            & ~(f["brow"] | f["liner"] | f["opening"])
        )
        skin_luma = (
            np.median(light[:, xs][surrounding[:, xs]])
            if surrounding[:, xs].any()
            else 0.6
        )
        edge_y = [[], []]
        valid = []
        bins = [[] for _ in range(5)]
        flags = []
        for i, x in enumerate(xs):
            phase = i / max(1, len(xs) - 1)
            thick = (
                float(np.interp(phase, profile["phase"], profile["width"]))
                * eye["span"]
                / other["span"]
            )
            if thick < 1 or i == 0 or i == len(xs) - 1:
                continue
            expected = axis[i] - 0.5 * thick
            lo = max(0, int(min(axis[i], upper[i]) - max(4, 0.65 * eye["height"])))
            hi = min(len(pic), round(max(axis[i], upper[i])) + 1)
            rows = np.arange(lo, hi)
            core = np.array(
                [np.interp(phase, profile["phase"], v) for v in profile["core"].T]
            )
            cut = (float(lum(core)) + skin_luma) * 0.5
            acceptable = (
                (light[rows, x] < cut) & ~f["white"][rows, x] & ~f["iris"][rows, x]
            )
            ink = rows[acceptable]
            runs = np.split(ink, np.where(np.diff(ink) > 1)[0] + 1) if len(ink) else []
            checked += 1
            flags.append(not runs)
            if not runs:
                continue
            run = min(runs, key=lambda r: abs(np.mean(r) - expected))
            valid.append(x)
            edge_y[0].append(run[0])
            edge_y[1].append(run[-1])
            bins[min(4, int(phase * 5))].append(len(run))
            colors.append(pic[run[len(run) // 2], x])
        missing += sum(
            bit and (j == 0 or not flags[j - 1]) for j, bit in enumerate(flags)
        )
        for a, rows in enumerate(edge_y):
            if len(valid) >= 8:
                residual = np.asarray(rows) - _lid_curve(
                    np.array(valid), np.asarray(rows), np.array(valid)
                )
                rough[a].extend(residual.tolist())
        widths.append([float(np.median(bin)) if bin else None for bin in bins])
    return dict(
        gaps=int(missing),
        columns=checked,
        edge_rms=[float(np.sqrt(np.mean(np.square(v)))) if v else None for v in rough],
        core_rgb=np.median(colors, axis=0).tolist() if colors else None,
        widths=widths,
    )


def liner_proposal(rgb, f, ref, rf):
    mask, out, _ = _lid_paint(rgb, f, ref, rf)
    return mask, out


def mouth_proposal(rgb, f, base, bf, ref, rf):
    traces = [mouth_trace(pic, feat) for pic, feat in [(rgb, f), (base, bf), (ref, rf)]]
    if any(t is None for t in traces):
        raise ValueError("입선 대응 불명확")
    (x, y), (bx, by), (tx, ty) = traces

    def sample(xs, ys):
        return np.interp(np.linspace(0, 1, len(x)), np.linspace(0, 1, len(xs)), ys)

    shifts = (sample(tx, ty) - sample(bx, by)) * len(x) / len(bx)
    shifts -= np.median(shifts[len(x) // 3 : 2 * len(x) // 3 + 1])
    shift = np.rint(shifts).astype(int)
    if abs(shift).max() > 0.2 * len(x):
        raise ValueError("입꼬리 이동 상한")
    mask = np.zeros_like(f["opening"])
    old = mask.copy()
    radius = max(1, round(len(x) * 0.045))
    for dx in range(-radius, radius + 1):
        old[(y + dx).clip(0, len(rgb) - 1), x] = True
        mask[(y + shift + dx).clip(0, len(rgb) - 1), x] = True
    out = inpaint(rgb, old, skin_pixels(rgb))
    for dx in range(-radius, radius + 1):
        out[(y + shift + dx).clip(0, len(rgb) - 1), x] = rgb[
            (y + dx).clip(0, len(rgb) - 1), x
        ]
    return mask | old, out, shift


def marks(rgb, f, base, bf, goal, gf, edits):
    """Find compact skin outliers and confirm absence in both registered drawings."""
    transform = register(eye_points(f), eye_points(gf))
    cheek, mouth = frame_parts(f)
    width = f["eyes"][0]["span"]
    radius = max(2, round(width * 0.09))

    def signal(pic, feat):
        light = lum(pic)
        red = (pic[..., 0].astype(float) - pic[..., 1]) / 255
        return np.maximum(boxmean(light, radius) - light, red - boxmean(red, radius))

    obs = signal(rgb, f)
    old = signal(base, bf)
    new = signal(goal, gf)
    skin = skin_pixels(rgb)
    supported = (
        grow(skin, 2) & cheek & ~mouth & ~grow(f["opening"] | f["liner"] | f["brow"], 3)
    )
    requested = np.zeros_like(cheek)
    for e in edits:
        if e["kind"] == "skin":
            requested[e["y"], e["x"]] = True
    requested = grow(requested, radius)

    def comparable(pic, feat, signal):
        cheek, lip = frame_parts(feat)
        region = (
            cheek
            & ~lip
            & ~grow(feat["opening"] | feat["brow"] | feat["liner"], 2)
            & grow(skin_pixels(pic), 2)
        )
        candidates = []
        for sy, sx in clusters(region & (signal > 0.055)):
            if (
                1 <= len(sx) <= 0.07 * width**2
                and max(np.ptp(sx), np.ptp(sy)) < 0.45 * width
            ):
                candidates.append((sx.mean(), sy.mean(), len(sx)))
        return candidates

    sources = comparable(base, bf, old)
    targets = comparable(goal, gf, new)
    mouth_line = mouth_trace(rgb, f)
    if mouth_line is not None:
        supported[int(np.median(mouth_line[1])) :] = False
    allowed = np.zeros_like(cheek)
    records = []

    def compact_candidates():
        for ys, xs in clusters((obs > 0.072) & supported):
            if max(np.ptp(xs), np.ptp(ys)) <= 0.45 * width:
                yield ys, xs
                continue
            # A thin shadow can bridge a compact mark to the hairline. Separate
            # stronger cores at the component's own median contrast.
            sy, sx = ys.min(), xs.min()
            core = np.zeros((np.ptp(ys) + 1, np.ptp(xs) + 1), bool)
            core[ys - sy, xs - sx] = obs[ys, xs] > np.median(obs[ys, xs])
            for y, x in clusters(core):
                yield y + sy, x + sx

    for ys, xs in compact_candidates():
        if (
            not 1 <= len(xs) <= 0.045 * width**2
            or max(np.ptp(xs), np.ptp(ys)) > 0.45 * width
        ):
            continue
        x, y = np.rint(transform(np.array([xs.mean(), ys.mean()]))).astype(int)
        if (
            x < radius
            or y < radius
            or x + radius >= goal.shape[1]
            or y + radius >= len(goal)
        ):
            continue
        near = np.s_[y - radius : y + radius + 1, x - radius : x + radius + 1]

        # Registration has finite uncertainty. Keep a corresponding blush or pigment line.
        def matches(components):
            return any(
                np.hypot(u - x, v - y) <= radius
                and 0.12 * len(xs) <= area <= 8 * len(xs)
                for u, v, area in components
            )

        original = matches(sources)
        desired = matches(targets)
        # A blemish is enclosed by skin. Shadows connected to hair and eyelids are ambiguous.
        sy, sx = max(0, ys.min() - radius), max(0, xs.min() - radius)
        window = np.s_[sy : ys.max() + radius + 1, sx : xs.max() + radius + 1]
        blob = np.zeros_like(skin[window])
        blob[ys - sy, xs - sx] = True
        ring = grow(blob, max(2, radius // 2)) & ~blob
        enclosed = ring.any() and skin[window][ring].mean() > 0.80
        asked = bool(requested[near].any())
        keep = enclosed and not desired and (asked or (len(xs) > 1 and not original))
        records.append(
            dict(
                center=[float(xs.mean()), float(ys.mean())],
                pixels=len(xs),
                requested=asked,
                status="후보"
                if keep
                else "그림 특징 보호"
                if original or desired
                else "사람 확인",
            )
        )
        if keep:
            allowed[ys, xs] = True
    mask = grow(allowed, 2) & supported
    return mask, inpaint(rgb, mask, skin & ~mask), records


def stripe(rgb, f):
    """Local bright ridge on the outer, upper sclera of the right eye."""
    eye = f["eyes"][-1]
    bins = height_bins(f)
    xs = np.arange(rgb.shape[1])[None, :]
    area = (
        (bins >= 0) & (bins < 3) & (xs >= np.median(eye["xs"])) & (xs <= eye["xs"][-1])
    )
    radius = max(2, round(0.10 * eye["span"]))
    white = f["white"]
    light = lum(rgb)
    mean = boxmean(light * white, radius) / np.maximum(boxmean(white, radius), 1e-9)
    residual = np.maximum(0, light - mean)
    if not area.any():
        raise ValueError("오른눈 위쪽 흰자 표본 부족")
    return float(np.percentile(residual[area], 98)), area, residual
