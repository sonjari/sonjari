# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Picture coordinates use a top-left origin. Mesh coordinates are front-view X/Z."""
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageChops, ImageStat


def align(original, edited, radius=12):
    a, b = original.convert("RGB"), edited.convert("RGB")
    if a.size != b.size or radius < 0:
        raise ValueError("정렬할 그림의 크기 또는 범위 오류")

    def score(dx, dy):
        diff = ImageChops.difference(a, ImageChops.offset(b, dx, dy))
        error = sum(ImageStat.Stat(diff).mean) / (3 * 255)
        return error, abs(dx) + abs(dy), dx, dy

    coarse = range(-radius, radius + 1, 2)
    best = min(score(x, y) for y in coarse for x in coarse)
    _, _, x, y = best
    best = min(score(dx, dy) for dy in range(max(-radius, y-2), min(radius, y+2)+1)
               for dx in range(max(-radius, x-2), min(radius, x+2)+1))
    error, _, dx, dy = best
    return dx, dy, error


def alpha_box(image, threshold=.9):
    y, x = np.nonzero(np.asarray(image.convert("RGBA"))[..., 3] > threshold * 255)
    if not len(x):
        raise ValueError("빈 알파 상자")
    return [int(x.min()), int(x.max()), int(y.min()), int(y.max())]


def cut_to_picture(xy, mapping):
    return np.asarray(xy) * mapping["s"] + [mapping["tx"], mapping["ty"]]


def picture_to_cut(xy, mapping):
    return (np.asarray(xy) - [mapping["tx"], mapping["ty"]]) / mapping["s"]


def cut_map(cut, original):
    c = np.asarray(cut.convert("RGBA"))
    ref = np.asarray(original.convert("RGB"), dtype=np.int16)
    box = alpha_box(cut)
    y, x = np.where(c[..., 3] > .9 * 255)
    idx = np.random.default_rng(0).choice(len(x), min(2000, len(x)), replace=False)
    x, y = x[idx], y[idx]
    color = c[y, x, :3].astype(np.int16)
    h, w = ref.shape[:2]
    best = (float("inf"), 1., 0, 0)

    def scan(scales, dxs, dys):
        nonlocal best
        for scale in scales:
            for dx in dxs:
                xx = np.rint(x * scale + dx).astype(int)
                valid_x = (xx >= 0) & (xx < w)
                for dy in dys:
                    yy = np.rint(y * scale + dy).astype(int)
                    valid = valid_x & (yy >= 0) & (yy < h)
                    if valid.mean() < .95:
                        continue
                    err = np.abs(ref[yy[valid], xx[valid]] - color[valid]).mean() / 255
                    if err < best[0]:
                        best = float(err), scale, dx, dy

    scan(np.arange(.90, 1.10, .005), range(-60, 61, 4), range(-60, 61, 4))
    _, s, tx, ty = best
    scan(np.arange(s-.006, s+.007, .001), range(tx-4, tx+5), range(ty-4, ty+5))
    err, s, tx, ty = best
    if not np.isfinite(err):
        raise ValueError("컷아웃과 원본이 겹치지 않는다")
    return {"cut_size": list(cut.size), "cut_bbox": box, "err": err,
            "orig_from_cut": {"s": round(float(s), 6), "tx": tx, "ty": ty}}


@dataclass(frozen=True)
class MeshFrame:
    pixel_center: np.ndarray
    mesh_center: np.ndarray
    scale: np.ndarray

    @classmethod
    def from_vertices(cls, vertices, box):
        pts = np.asarray(vertices, dtype=float)
        if pts.ndim != 2 or pts.shape[1] != 3 or not len(pts) or not np.isfinite(pts).all():
            raise ValueError("유효한 XYZ 꼭짓점 배열 필요")
        xmin, xmax, ymin, ymax = box
        lo, hi = pts.min(0), pts.max(0)
        if ymax <= ymin or hi[2] <= lo[2]:
            raise ValueError("상자 높이가 0")
        unit = (hi[2] - lo[2]) / (ymax - ymin)
        return cls(np.array([xmin+xmax, ymin+ymax]) / 2, (lo+hi)[[0, 2]] / 2,
                   np.array([unit, -unit]))

    def pixel_to_mesh(self, xy):
        return self.mesh_center + (xy - self.pixel_center) * self.scale

    def mesh_to_pixel(self, xz):
        return self.pixel_center + (xz - self.mesh_center) / self.scale


def silhouette_registration(head, body, *, low=.15, high=.35, step=.0025, expansions=3):
    if not (0 < step <= high-low and 0 < low < high) or expansions < 0:
        raise ValueError("실루엣 배율 범위 오류")
    head_alpha = head.convert("RGBA").getchannel("A")
    body_mask = np.asarray(body.convert("RGBA"))[..., 3] > 127
    _, _, ht, hb = alpha_box(head, .5)
    _, _, bt, bb = alpha_box(body, .5)
    cutoff = int(ht + .72 * (hb - ht))
    start = max(0, bt-5)
    window = body_mask[start:bt + int(.25*(bb-bt))]
    center = np.nonzero(body_mask[bt])[0].mean()
    cache = {}

    def fit(k):
        size = tuple(max(1, round(n*k)) for n in head.size)
        cut = round(cutoff*k)
        if not cut or size[0] > window.shape[1] or cut > len(window):
            return (0., 0, 0)
        mask = (np.asarray(head_alpha.resize(size, Image.Resampling.BILINEAR)) > 127)[:cut]
        yy, xx = np.nonzero(mask)
        if not len(xx):
            return (0., 0, 0)
        origin = center - (xx.min()+xx.max())/2
        best = (0., 0, 0)
        for dy in range(-8, 9, 2):
            oy = int(bt - start + dy - yy.min())
            if oy < 0 or oy + cut > len(window):
                continue
            for dx in range(-30, 31, 2):
                ox = round(origin+dx)
                if ox < 0 or ox + size[0] > window.shape[1]:
                    continue
                region = window[oy:oy+cut, ox:ox+size[0]]
                score = (region & mask).sum() / (region | mask).sum()
                if score > best[0]:
                    best = float(score), ox, oy+start
        return best

    for attempt in range(expansions+1):
        grid = np.round(np.arange(low, high + step*.01, step), 9)
        for k in grid:
            if k not in cache:
                cache[k] = fit(k)
        k = max(grid, key=lambda n: cache[n][0])
        score, tx, ty = cache[k]
        if score and k not in (grid[0], grid[-1]):
            return {"k": float(k), "tx": tx, "ty": ty, "iou": score, "head_cutoff_row": cutoff}
        span = high-low
        if not score or k == grid[0]:
            low = max(step, low-span)
        if not score or k == grid[-1]:
            high += span
    raise ValueError("실루엣 배율 탐색 경계 또는 겹침 없음")


def _face_component(mask):
    from PIL import ImageDraw

    # Visit each four-connected component once using horizontal run starts.
    padded = np.pad(mask, ((0, 0), (1, 1)))
    rows, starts = np.where(padded[:, 1:] & ~padded[:, :-1])
    _, stops = np.where(~padded[:, 1:] & padded[:, :-1])
    if not len(rows):
        raise ValueError("얼굴 피부 표본 없음")
    im = Image.fromarray(mask.astype("int32"), mode="I").copy()
    label = 1
    for i in np.argsort(stops - starts)[::-1]:
        seed = int(starts[i]), int(rows[i])
        if im.getpixel(seed) == 1:
            label += 1
            ImageDraw.floodfill(im, seed, label)
    labels = np.asarray(im)
    return labels == 2 + np.argmax(np.bincount(labels.ravel())[2:])


def registration_masks(head, body):
    from . import parts

    head_parts = parts.masks(head)
    if not head_parts["skin"].any():
        raise ValueError("머리 그림에 피부 표본 없음")
    ht = _face_component(head_parts["skin"])
    arr = np.asarray(head.convert("RGBA"))[..., :3]
    skin = parts._clusters(arr[ht])
    hair = parts._clusters(arr[head_parts["hair"]])
    _, _, top, bottom = alpha_box(body, 0.5)
    stop = min(body.height, top + max(1, round(0.23 * (bottom - top))))
    crop = np.asarray(body.convert("RGBA"))[:stop]
    sd = parts._distance(crop[..., :3].astype("float32"), skin)
    hd = parts._distance(crop[..., :3].astype("float32"), hair)
    fg = (crop[..., 3] > 127) & (sd <= parts.RULES["max_distance"]) & (sd < hd)
    bt = np.zeros((body.height, body.width), bool)
    bt[:stop] = _face_component(fg)
    # Learn the target's shaded cheek colours in its own head crop too.
    cy, cx = np.nonzero(bt)
    pad = round(0.55 * np.ptp(cx))
    left, right = max(0, int(cx.min() - pad)), min(body.width, int(cx.max() + pad + 1))
    lower = int(cy.max() + 1)
    local = parts.masks(body.crop((left, top, right, lower)))["skin"]
    bt[top:lower, left:right] |= local
    return ht, _face_component(bt)


def head_registration(head, body, *, low=0.15, high=0.35, step=0.0025, expansions=3, masks=None):
    if not (0 < step <= high - low and 0 < low < high) or expansions < 0:
        raise ValueError("피부 배율 범위 오류")
    if masks is None:
        colors = np.asarray(head.convert("RGBA"))
        samples = colors[colors[..., 3] > 127, :3]
        if len(samples) and np.all(samples == samples[0]):
            legacy = silhouette_registration(
                head, body, low=low, high=high, step=step, expansions=expansions
            )
            return {**legacy, "method": "alpha_only", "skin_iou": None, "silhouette_iou": legacy["iou"]}
        masks = registration_masks(head, body)
    a, b = (np.asarray(m, dtype=bool) for m in masks)
    if a.shape != head.size[::-1] or b.shape != body.size[::-1] or not a.any() or not b.any():
        raise ValueError("등록할 피부 마스크가 비었거나 그림 크기와 다르다")
    sy, sx = np.nonzero(b)
    box = (int(sx.min()), int(sy.min()), int(sx.max() + 1), int(sy.max() + 1))
    target = b[box[1] : box[3], box[0] : box[2]]
    mask_image = Image.fromarray(a.astype("uint8") * 255)
    cache = {}
    body_alpha = np.asarray(body.convert("RGBA"))[..., 3]
    binary = not np.any((body_alpha > 0) & (body_alpha < 255))
    sampler = Image.Resampling.NEAREST if binary else Image.Resampling.BILINEAR
    below = body_alpha[box[3] : box[3] + 2, box[0] : box[2]]

    def fit(k):
        size = tuple(max(1, round(n * k)) for n in head.size)
        scaled = mask_image.resize(size, sampler).point(lambda v: 255 if v >= 128 else 0)
        roi = scaled.getbbox()
        if roi is None:
            return 0.0, 0, 0
        patch = np.asarray(scaled.crop(roi)) > 0
        shape = tuple(int(x + y - 1) for x, y in zip(target.shape, patch.shape))
        corr = np.fft.irfft2(
            np.fft.rfft2(target, s=shape, axes=(0, 1))
            * np.fft.rfft2(patch[::-1, ::-1], s=shape, axes=(0, 1)),
            s=shape,
            axes=(0, 1),
        )
        overlap = np.rint(corr).clip(min=0)
        # The torso often covers the lower neck. Count projected skin only above the
        # collar where the target has opaque pixels directly beneath its last skin row.
        visible = np.full(shape[0], patch.sum())
        if below.size and (below > 127).mean() > 0.5:
            last = np.clip(shape[0] - np.arange(shape[0]), 0, len(patch))
            visible = np.r_[0, np.cumsum(patch.sum(1))][last]
        scores = overlap / np.maximum(1, visible[:, None] + len(sy) - overlap)
        y, x = np.unravel_index(np.argmax(scores), shape)
        return (
            float(scores[y, x]),
            int(box[0] + x - patch.shape[1] + 1 - roi[0]),
            int(box[1] + y - patch.shape[0] + 1 - roi[1]),
        )

    for attempt in range(expansions + 1):
        grid = np.round(np.arange(low, high + step * 0.01, step), 9)
        for k in grid:
            if k not in cache:
                cache[k] = fit(k)
        k = max(grid, key=lambda n: cache[n][0])
        score, tx, ty = cache[k]
        if score and k not in (grid[0], grid[-1]):
            fine = np.round(np.linspace(k - step, k + step, 21), 9)
            for f in fine:
                if f not in cache:
                    cache[f] = fit(f)
            k = max(fine, key=lambda f: (cache[f][0], -abs(f - k)))
            score, tx, ty = cache[k]
            cut = round(alpha_box(head, 0.5)[2] + 0.72 * np.ptp(alpha_box(head, 0.5)[2:]))
            stop = max(1, min(body.height, round(cut * k) + ty))
            canvas = Image.new("L", (body.width, stop))
            scale = tuple(max(1, round(n * k)) for n in head.size)
            canvas.paste(
                head.convert("RGBA").getchannel("A").resize(scale, Image.Resampling.BILINEAR), (tx, ty)
            )
            ha = np.asarray(canvas) > 127
            ba = np.asarray(body.convert("RGBA"))[:stop, :, 3] > 127
            return {
                "k": scale[1] / head.height,
                "tx": tx,
                "ty": ty,
                "method": "skin",
                "skin_iou": score,
                "iou": score,
                "silhouette_iou": float((ba & ha).sum() / max(1, (ba | ha).sum())),
                "head_cutoff_row": cut,
            }
        span = high - low
        if k == grid[0]:
            low = max(step, low - span)
        if k == grid[-1]:
            high += span
    raise ValueError("피부 배율 탐색 경계 또는 겹침 없음")
