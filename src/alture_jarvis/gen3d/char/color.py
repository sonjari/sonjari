# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Per-part monotone tone curves. All curve inputs are linear RGB in [0, 1]."""

import numpy as np


def linear(srgb):
    x = np.asarray(srgb, float)
    return np.clip(np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4), 0, 1)


def srgb(rgb):
    x = np.clip(rgb, 0, 1)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)


def lab(rgb):
    xyz = np.asarray(rgb) @ np.array(
        [
            [0.4124564, 0.2126729, 0.0193339],
            [0.3575761, 0.7151522, 0.1191920],
            [0.1804375, 0.0721750, 0.9503041],
        ]
    )
    xyz = xyz / [0.95047, 1.0, 1.08883]
    d = 6 / 29
    f = np.where(xyz > d**3, np.cbrt(xyz), xyz / (3 * d * d) + 4 / 29)
    x, y, z = np.moveaxis(f, -1, 0)
    return np.stack((116 * y - 16, 500 * (x - y), 200 * (y - z)), axis=-1)


def delta(a, b):
    return np.linalg.norm(lab(a) - lab(b), axis=-1)


def correct(
    texture, labels, rendered, render_labels, reference, ref_labels, strength=1.0, *, sampled=None
):
    if not 0 <= strength <= 1:
        raise ValueError("보정 세기는 0~1")
    out = np.array(texture, dtype=float)
    if out.shape[:-1] != labels.shape or out.shape[-1] != 3:
        raise ValueError("텍셀과 부위 크기 불일치")
    curves = {}
    for part in np.unique(labels):
        mask = labels == part
        a, b = rendered[render_labels == part], reference[ref_labels == part]
        if part < 0 or not len(a) or not len(b):
            continue
        qa, qb = [np.percentile(v, [5, 25, 50, 75, 95], axis=0) for v in (a, b)]
        if sampled is not None:
            # Estimate the reference light's response from the visible atlas samples.
            tx = np.percentile(sampled[render_labels == part], [5, 25, 50, 75, 95], axis=0)
            qb = np.clip(tx * qb / np.maximum(qa, 1e-6), 0, 1)
            qb = np.maximum.accumulate(qb, axis=0)
            qa = tx
        values = out[mask].copy()
        for ch in range(3):
            x, inv = np.unique(qa[:, ch], return_inverse=True)
            y = np.bincount(inv, weights=qb[:, ch]) / np.bincount(inv)
            if x[0] > 0:
                x, y = np.r_[0.0, x], np.r_[0.0, y]
            if x[-1] < 1:
                x, y = np.r_[x, 1.0], np.r_[y, 1.0]
            mapped = np.interp(values[:, ch], x, y)
            values[:, ch] += strength * (mapped - values[:, ch])
        out[mask] = values
        curves[int(part)] = {"from": qa.tolist(), "to": qb.tolist()}
    active = labels >= 0
    newly_clipped = ((out >= 1 - 1e-8) & (texture < 1 - 1e-8)) | ((out <= 1e-8) & (texture > 1e-8))
    clipped = float(newly_clipped[active].any(-1).mean()) if active.any() else 0.0
    return out, {"clipped": clipped, "clipping_warning": clipped > 0.01, "curves": curves}


def classes(reference):
    from .parts import masks

    result = np.full((reference.height, reference.width), -1, dtype=np.int8)
    for i, (name, m) in enumerate(masks(reference).items()):
        result[m] = i
    return result


def classify_atlas(texture, observed, labels):
    from .parts import _clusters, _distance

    distances = []
    for part in range(3):
        centers = _clusters(observed[labels == part] * 255)
        distances.append(_distance(texture * 255, centers))
    distances = np.stack(distances, axis=-1)
    result = np.argmin(distances, axis=-1).astype(np.int8)
    result[distances.min(-1) > 54] = -1
    return result


def errors(rendered, reference, labels):
    return {
        str(i): float(
            delta(np.median(rendered[labels == i], axis=0), np.median(reference[labels == i], axis=0))
        )
        for i in range(3)
        if (labels == i).any()
    }


def ranked_palette(samples, count=12):
    """Ordered reference swatches in linear RGB. The first reserved swatch is black."""
    values = np.asarray(samples, float).reshape(-1, 3)
    if not len(values):
        raise ValueError("팔레트 표본 없음")
    order = np.argsort(values @ [0.2126, 0.7152, 0.0722], kind="stable")
    groups = np.array_split(order, min(count, len(values)))
    return np.vstack(([0.0, 0.0, 0.0], [np.median(values[g], axis=0) for g in groups]))


def by_rank(values, sampled, palette):
    weights = np.array([0.2126, 0.7152, 0.0722])
    lum = np.sort(sampled @ weights)
    level = values @ weights
    # Mid-ranks also give a meaningful rank for a flat region.
    rank = (
        np.searchsorted(lum, level, "left") + np.searchsorted(lum, level, "right")
    ) / (2 * len(lum))
    centers = (np.arange(len(palette) - 1) + 0.5) / (len(palette) - 1)
    return np.column_stack(
        [np.interp(rank, centers, channel) for channel in palette[1:].T]
    )


def pigment(rgb):
    """Keep black pupil/lashes, neutral whites and specular dots during an iris edit (sRGB)."""
    return (np.ptp(rgb, axis=-1) > 0.045) & (rgb.max(-1) > 0.14) & (rgb.min(-1) < 0.85)


def paint_iris(texture, mask, reference, ref_mask, strength=1.0):
    """Transfer the drawing's iris hue in luminance order, limited to mapped iris texels."""
    src = linear(reference[ref_mask & pigment(reference)])
    palette = ranked_palette(src)
    eligible = mask & pigment(texture)
    out = texture.copy()
    if eligible.any():
        old = linear(texture[eligible])
        mapped = by_rank(old, old, palette)
        out[eligible] = srgb(old + (mapped - old) * strength)
    return out, palette


def iris_regions(image, boxes=None):
    """Find two green irises within the eye band or accept two traced ellipses for other baked hues."""
    rgba = np.asarray(image.convert("RGBA"), float) / 255
    rgb = rgba[..., :3]
    r, g, b = np.moveaxis(rgb, -1, 0)
    y, x = np.indices(g.shape)
    fy, fx = np.where(rgba[..., 3] > 0.5)
    if not len(fx):
        return []
    w, h = np.ptp(fx), np.ptp(fy)
    green = (g > 1.04 * r) & (g > 1.02 * b) & (g - r > 0.015) & pigment(rgb)
    if boxes is not None and (
        np.asarray(boxes).shape != (2, 4) or not np.isfinite(boxes).all()
    ):
        raise ValueError("두 눈의 유한한 타원 상자 필요")
    regions = []
    for side, (a, z) in enumerate(((0.14, 0.48), (0.52, 0.86))):
        if boxes is None:
            search = (
                (x > fx.min() + a * w)
                & (x < fx.min() + z * w)
                & (y > fy.min() + 0.49 * h)
                & (y < fy.min() + 0.68 * h)
            )
            yy, xx = np.where(search & green)
            if len(xx) < 8:
                return []
            # Densest iris-sized neighbourhood rejects isolated green trim or hair.
            from PIL import Image, ImageFilter

            density = np.asarray(
                Image.fromarray(np.uint8(search & green) * 255).filter(
                    ImageFilter.BoxBlur(max(2, round(h * 0.016)))
                )
            )
            cy, cx = np.unravel_index(density.argmax(), density.shape)
            near = (abs(xx - cx) < 0.06 * w) & (abs(yy - cy) < 0.04 * h)
            x0, x1 = np.percentile(xx[near], [1, 99])
            y0, y1 = np.percentile(yy[near], [1, 99])
            box = [x0 - 1, y0 - 1, x1 + 1, y1 + 1]
        else:
            box = boxes[side]
        x0, y0, x1, y1 = box
        if not 0 <= x0 < x1 < image.width or not 0 <= y0 < y1 < image.height:
            raise ValueError("눈동자 상자 오류")
        ellipse = ((x - (x0 + x1) / 2) / ((x1 - x0) / 2)) ** 2 + (
            (y - (y0 + y1) / 2) / ((y1 - y0) / 2)
        ) ** 2 <= 1
        mask = ellipse & (green if boxes is None else pigment(rgb))
        if mask.sum() < 4:
            return []
        regions.append((list(map(float, box)), mask))
    return regions


def locate_baked_irises(reference, baked, regions):
    """Register each eye independently using surrounding luminance when its pigment changed."""

    def luminance(image):
        return np.asarray(image.convert("L"), float)

    a, b = luminance(reference), luminance(baked)
    boxes = []
    for box, _ in regions:
        x0, y0, x1, y1 = np.rint(box).astype(int)
        w, h = x1 - x0, y1 - y0
        x0, x1 = max(0, x0 - w // 2), min(a.shape[1], x1 + w // 2 + 1)
        y0, y1 = max(0, y0 - h // 2), min(a.shape[0], y1 + h // 2 + 1)
        patch = a[y0:y1, x0:x1]
        patch = patch - patch.mean()
        bound = max(4, round(0.06 * len(a)))
        best = (-1.0, 0, 0)
        for dy in range(max(-bound, -y0), min(bound, len(b) - y1) + 1):
            for dx in range(max(-bound, -x0), min(bound, b.shape[1] - x1) + 1):
                area = b[y0 + dy : y1 + dy, x0 + dx : x1 + dx]
                centered = area - area.mean()
                score = (patch * centered).sum() / max(
                    1, np.linalg.norm(patch) * np.linalg.norm(centered)
                )
                if score > best[0]:
                    best = (score, dx, dy)
        if best[0] < 0.45:
            return []
        boxes.append(np.asarray(box) + [best[1], best[2], best[1], best[2]])
    return iris_regions(baked, boxes)


def eye_protection(rgb, eyes):
    """Neutral sclera, pupil and dark lash pixels are not hair/skin palette samples."""
    yy, xx = np.indices(rgb.shape[:2])
    protected = np.zeros(rgb.shape[:2], bool)
    boxes = []
    neutral = (np.ptp(rgb, axis=-1) < 0.13) | (rgb.max(-1) < 0.25)
    for (a, b, c, d), iris in eyes:
        w, h = c - a, d - b
        x0, y0, x1, y1 = a - 0.85 * w, b - 0.55 * h, c + 0.85 * w, d + 0.55 * h
        boxes.append([x0, y0, x1 + 1, y1 + 1])
        inside = (xx >= x0) & (xx <= x1) & (yy >= y0) & (yy <= y1)
        protected |= iris | (inside & neutral)
    return boxes, protected
