# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)

"""Separate a turnaround sheet and score signed orthographic views in a common frame."""

import numpy as np
from PIL import Image, ImageDraw


def foreground(pic):
    a = np.asarray(pic.convert("RGBA"))
    if np.any(a[..., 3] < 128):
        return a[..., 3] > 127
    rgb = a[..., :3].astype(float)
    bg = np.median(np.concatenate((rgb[0], rgb[-1])), axis=0)
    return np.abs(rgb - bg).sum(-1) > 31


def _pieces(mask):
    im = Image.fromarray(mask.astype("int32"), mode="I").copy()
    y, x = np.where(mask & ~np.pad(mask[:, :-1], ((0, 0), (1, 0))))
    label = 1
    for yy, xx in zip(y, x):
        if im.getpixel((int(xx), int(yy))) == 1:
            label += 1
            ImageDraw.floodfill(im, (int(xx), int(yy)), label)
    return np.asarray(im)


def split_sheet(image):
    mask = foreground(image)
    labels = _pieces(mask)
    h, w = mask.shape
    y, x = np.nonzero(mask)
    if not len(x):
        raise ValueError("설정화에 인물이 없다")
    ids = labels[y, x]
    hi = int(ids.max() + 1)
    boxes = np.tile([w, h, 0, 0], (hi, 1))
    for axis, vals in enumerate((x, y)):
        np.minimum.at(boxes[:, axis], ids, vals)
        np.maximum.at(boxes[:, axis + 2], ids, vals + 1)
    width, height = (boxes[:, 2:] - boxes[:, :2]).T
    counts = np.bincount(ids, minlength=hi)
    people = np.flatnonzero((height >= 0.48 * h) & (width >= 0.08 * height) & (counts >= 0.026 * height**2))
    clean = np.isin(labels, people)
    if not clean.any():
        raise ValueError("설정화에 인물 없음")
    colors = np.asarray(image.convert("RGBA")).copy()
    y = np.nonzero(clean)[0]
    leg = clean[round(y.min() + 0.60 * np.ptp(y)) : y.max() + 1].any(0)
    starts = np.flatnonzero(leg & ~np.r_[False, leg[:-1]])
    ends = np.flatnonzero(leg & ~np.r_[leg[1:], False]) + 1
    groups = []
    for l, r in zip(starts, ends):
        if groups and l - groups[-1][1] < 0.04 * w:
            groups[-1][1] = r
        else:
            groups.append([l, r])
    if len(people) == 4 and len(groups) <= 4:
        centers = sorted((boxes[i, 0] + boxes[i, 2]) // 2 for i in people)
    elif len(groups) == 4 and len(people) < 4:
        centers = [(l + r) // 2 for l, r in groups]
    else:
        raise ValueError(f"설정화 인물 수 확인 필요 (덩어리 {len(people)}, 다리 묶음 {len(groups)})")
    col = clean.sum(0)
    cuts = [0] + [int(l + np.argmin(col[l:r])) for l, r in zip(centers, centers[1:])] + [w]
    crops, result = [], []
    for left, right in zip(cuts, cuts[1:]):
        m = clean[:, left:right]
        yy, xx = np.nonzero(m)
        if not len(xx):
            raise ValueError("빈 인물 칸")
        box = [int(xx.min() + left), int(yy.min()), int(xx.max() + left + 1), int(yy.max() + 1)]
        a, b, c, d = box
        rgba = colors[b:d, a:c].copy()
        rgba[..., 3] = 255 * clean[b:d, a:c]
        side = round(max(d - b, c - a) * 1.1)
        canvas = Image.new("RGBA", (side, side))
        canvas.paste(Image.fromarray(rgba), ((side - c + a) // 2, (side - d + b) // 2))
        crops.append(canvas)
        result.append(box)
    return crops, result


def normalized(mask, size=192):
    im = Image.fromarray(np.uint8(mask) * 255)
    box = im.getbbox()
    if box is None:
        raise ValueError("빈 실루엣")
    im = im.crop(box)
    k = (size - 8) / max(im.size)
    im = im.resize(tuple(max(1, round(n * k)) for n in im.size), Image.Resampling.NEAREST)
    out = Image.new("L", (size, size))
    out.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    return np.asarray(out) > 127


def silhouette(mesh, angle, size=320):
    # glTF +Y is up, +Z faces the front camera. Scan-convert projected triangles
    # a row at a time; both depth and occluded triangles are immaterial to a silhouette.
    v = mesh.positions
    t = np.deg2rad(angle)
    xy = np.column_stack((v[:, 0] * np.cos(t) - v[:, 2] * np.sin(t), -v[:, 1]))
    lo, hi = xy.min(0), xy.max(0)
    xy = (xy - (lo + hi) / 2) * (size / 1.1) / max(hi - lo) + size / 2
    tri = xy[mesh.faces]
    a, b = tri, np.roll(tri, 1, axis=1)
    ymin = np.ceil(tri[:, :, 1].min(1) - 0.5).astype(int)
    ymax = np.floor(tri[:, :, 1].max(1) - 0.5).astype(int)
    diff = np.zeros((size, size + 1), int)
    for offset in range(1 + max(0, int((ymax - ymin).max()))):
        valid = np.flatnonzero(ymin + offset <= ymax)
        row = ymin[valid] + offset
        aa, bb = a[valid], b[valid]
        dy = bb[:, :, 1] - aa[:, :, 1]
        frac = np.divide(row[:, None] + 0.5 - aa[:, :, 1], dy, out=np.full_like(dy, np.nan), where=dy != 0)
        crosses = (frac >= 0) & (frac <= 1)
        x = aa[:, :, 0] + frac * (bb[:, :, 0] - aa[:, :, 0])
        hit = crosses.any(1)
        left = np.ceil(np.where(crosses, x, np.inf).min(1)[hit] - 0.5).astype(int)
        right = np.floor(np.where(crosses, x, -np.inf).max(1)[hit] - 0.5).astype(int) + 1
        np.add.at(diff, (row[hit], left), 1)
        np.add.at(diff, (row[hit], right), -1)
    return diff.cumsum(1)[:, :size] > 0


def angle_score(mask, render):
    target = normalized(mask)
    target_fft = np.fft.rfft2(target)
    offsets = np.arange(-4, 5)
    scores = {}

    def score(deg):
        key = (int(deg) + 180) % 360 - 180
        if key not in scores:
            rendered = render(key)
            m = normalized(rendered)
            correlation = np.fft.irfft2(target_fft * np.conj(np.fft.rfft2(m)), s=m.shape, axes=(0, 1))
            overlap = round(correlation[np.ix_(offsets, offsets)].max())
            scores[key] = float(overlap / (m.sum() + target.sum() - overlap))
            if rendered.shape == mask.shape:
                scores[key] = max(scores[key], float((rendered & mask).sum() / (rendered | mask).sum()))
        return scores[key]

    return score


def find_angle(mask, render, low=-90, high=90, step=10):
    score = angle_score(mask, render)
    if step < 1 or high <= low:
        raise ValueError("각도 범위 오류")
    # A local interior peak can hide the back view. Cover one full period.
    while True:
        angles = list(range(low, high + 1, step))
        best = max(angles, key=score)
        if high - low >= 360:
            break
        span = high - low
        low, high = low - max(step, span // 2), high + max(step, span // 2)
    best = max(range(best - step, best + step + 1), key=score)
    return {"angle": (best + 180) % 360 - 180, "iou": score(best)}


def turnaround_angles(crops, front, render):
    """Choose distinct front, oblique, side and rear hypotheses without using sheet order."""
    from itertools import permutations

    indices = [i for i in range(4) if i != front]
    choices = {}
    for i in indices:
        score = angle_score(foreground(crops[i]), render)
        # Search a complete circle. A peak at +/-180 has neighbours on both sides.
        peaks = [a for a in range(-180, 180, 5) if score(a) >= max(score(a - 5), score(a + 5))]
        for a in peaks:
            best = max(range(a - 4, a + 5), key=score)
            angle = (best + 180) % 360 - 180
            role = min((0, 45, 90, 180), key=lambda r: abs(abs(angle) - r))
            key = i, role
            if key not in choices or choices[key]["iou"] < score(best):
                choices[key] = {"angle": angle, "iou": score(best), "role": role}
    assignments = [[(i, r) for i, r in zip(indices, order)] for order in permutations((45, 90, 180))]
    complete = [p for p in assignments if all(key in choices for key in p)]
    if not complete:
        raise ValueError("실루엣에서 서로 다른 3/4·옆·뒤의 최고점을 가를 수 없다")

    def total(assignment):
        return sum(choices[key]["iou"] for key in assignment)

    ranked = sorted(complete, key=total, reverse=True)
    if len(ranked) > 1 and abs(total(ranked[0]) - total(ranked[1])) < 0.002:
        raise ValueError("방향 조합의 실루엣 점수가 같아 고를 수 없다")
    selected = ranked[0]
    result = [None] * 4
    result[front] = {"angle": 0, "anchor": True, "role": 0}
    for i, r in selected:
        result[i] = choices[i, r]
    return result


def leave_one_out(views, bake, evaluate, single):
    if len(views) != 4:
        raise ValueError("네 방향이 필요하다")
    rows = []
    for i, held in enumerate(views):
        model = bake(views[:i] + views[i + 1 :])
        rows.append({"held": i, "single": evaluate(single, held), "three": evaluate(model, held)})
    return rows


def validate_edit(original, edited, region):
    if original.size != edited.size or region.shape != (original.height, original.width):
        raise ValueError("정렬할 그림 또는 영역 크기 불일치")
    a = np.asarray(original.convert("RGB"), float)
    other = np.asarray(edited.convert("RGB"), float)
    # Search every integer shift. An odd translation can be invisible to a
    # two-pixel coarse grid when the picture contains fine lines.
    cross = sum(np.fft.rfft2(x) * np.conj(np.fft.rfft2(y)) for x, y in zip(a.T, other.T))
    corr = np.fft.irfft2(cross, s=a.shape[:2][::-1], axes=(0, 1))
    shifts = range(-12, 13)
    dx, dy = max(
        ((x, y) for x in shifts for y in shifts),
        key=lambda p: (corr[p[0] % original.width, p[1] % original.height], -abs(p[0]) - abs(p[1])),
    )
    if max(abs(dx), abs(dy)) > 2:
        raise ValueError(f"그림 이동 초과 {(dx, dy)}")
    b = np.roll(other, (dy, dx), axis=(0, 1))
    delta = np.abs(a - b) / 255
    if not region.any() or region.all() or not np.any(delta[region] > 0.08):
        raise ValueError("고친 자리 차이 없음")
    outside = float(delta[~region].mean())
    if outside > 0.02:
        raise ValueError(f"고친 자리 밖 차이 {outside:.4f}")
    return {"shift": [dx, dy], "outside": outside}
