# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Orthographic design coordinates to final world space. Lengths use the fitted head radius."""

import numpy as np
from . import chain


def sphere(points, head=False):
    co = np.asarray(points, float)
    hp = co[co[:, 2] > co[:, 2].max() - (0.55 if head else 0.13) * np.ptp(co[:, 2])]
    hp = hp[hp[:, 1] < np.median(hp[:, 1])]
    matrix = np.c_[2 * hp, np.ones(len(hp))]
    sol, _, rank, _ = np.linalg.lstsq(matrix, np.square(hp).sum(1), rcond=None)
    if rank < 4:
        raise ValueError("머리통 구 표본 부족")
    return sol[:3], float(np.sqrt(sol[3] + sol[:3] @ sol[:3]))


def validate(old, radius, new, new_radius):
    center_error = float(np.linalg.norm(np.subtract(old, new)) / radius)
    radius_error = float(abs(new_radius / radius - 1))
    if radius_error > 0.02 or center_error > 0.1:
        raise ValueError(
            f"구 교차 검증 실패: 반경 {radius_error:.3%}, 중심 {center_error:.3%}"
        )
    margin = 100 * (0.02 - radius_error)
    return {
        "center_error": center_error,
        "radius_error": radius_error,
        "radius_margin_pp": margin,
        "radius_warning": margin <= 0.1 + 1e-10,
    }


def transform(body, head, body_box, head_box, reg, shift):
    bf = chain.MeshFrame.from_vertices(body, body_box)
    hf = chain.MeshFrame.from_vertices(head, head_box)
    scale = float(bf.scale[0] * reg["k"] / hf.scale[0])
    x, z = bf.pixel_to_mesh(
        hf.mesh_to_pixel((0, 0)) * reg["k"] + [reg["tx"], reg["ty"]] - np.asarray(shift)
    )
    old, r = sphere(body)
    hc, hr = sphere(head, True)
    translation = np.array([x, old[1] - scale * hc[1], z])
    return scale, translation, validate(old, r, hc * scale + translation, hr * scale)


def removal(points, center, radius, hair, tail):
    delta = points - center
    lateral = np.linalg.norm(delta[:, :2], axis=1)
    return (
        (np.linalg.norm(delta, axis=1) < 1.25 * radius)
        | tail
        | ((delta[:, 2] > -0.85 * radius) & (lateral < 0.65 * radius))
        | (hair & (delta[:, 2] > -1.035 * radius) & (lateral < 2.22 * radius))
    )


def lengths(radius, head_height):
    return {
        "clearance": radius / 54,
        "decal_offset": max(radius / 54, 0.003 * head_height),
        "ray_margin": 0.02 * head_height,
        "back_margin": radius * 8 / 54,
    }


def silhouette_shift(reference, rendered, limit=20):
    from PIL import ImageChops, ImageStat

    a, b = (
        im.convert("RGBA").getchannel("A").point(lambda x: 255 if x > 127 else 0)
        for im in (reference, rendered)
    )
    if a.size != b.size:
        raise ValueError("실루엣 크기 불일치")

    def score(dx, dy):
        shifted = ImageChops.offset(b, dx, dy)
        common = ImageStat.Stat(ImageChops.darker(a, shifted)).sum[0]
        union = ImageStat.Stat(ImageChops.lighter(a, shifted)).sum[0]
        return common / max(1, union), -abs(dx) - abs(dy), dx, dy

    _, _, x, y = max(
        score(i, j) for i in range(-limit, limit + 1, 2) for j in range(-limit, limit + 1, 2)
    )
    _, _, x, y = max(score(i, j) for i in range(x - 1, x + 2) for j in range(y - 1, y + 2))
    return [x, y]


def face_band(design, bare, boxes, support=None):
    from PIL import Image, ImageFilter
    from .face import RULES

    a, b = (np.asarray(im.convert("RGB"), dtype=np.int16) for im in (design, bare))
    strength = np.abs(a - b).max(-1) / 255
    gate = np.zeros(strength.shape, bool)
    for x0, y0, x1, y1 in boxes:
        gate[max(0, y0) : y1 + 1, max(0, x0) : x1 + 1] = True
    outside = int(((strength > RULES["eye_diff"]) & ~gate).sum())
    # Estimate the common redraw cast outside the feature regions.
    bias = np.median((a - b)[~gate], axis=0)
    corrected = np.abs(a - b - bias).max(-1) / 255
    if support is not None:
        gate &= np.asarray(support, dtype=bool)
    alpha = np.uint8(
        255
        * np.clip((corrected - RULES["alpha_floor"]) / (RULES["alpha_top"] - RULES["alpha_floor"]), 0, 1)
        * gate
    )
    alpha = (
        Image.fromarray(alpha)
        .filter(ImageFilter.MaxFilter(RULES["lash_max"]))
        .filter(ImageFilter.GaussianBlur(RULES["blur"]))
    )
    out = design.convert("RGBA")
    out.putalpha(Image.fromarray(np.asarray(alpha) * gate))
    return out, {
        "outside_changed": outside,
        "outside_alpha": int(np.count_nonzero(np.asarray(out)[~gate, 3])),
        "bias_rgb": bias.tolist(),
    }


def decal_grid(box, frame, mapping, alpha, scale, translation, step=3):
    x0, y0, x1, y1 = box
    xs = np.linspace(x0, x1, max(2, int((x1 - x0) / step) + 1))
    ys = np.linspace(y0, y1, max(2, int((y1 - y0) / step) + 1))
    xx, yy = np.meshgrid(xs, ys)
    # Keep every cell containing visible texels, including hairline lashes between grid nodes.
    h, w = alpha.shape
    faces = []
    for j in range(len(ys) - 1):
        for i in range(len(xs) - 1):
            patch = alpha[
                max(0, int(ys[j])) : int(np.ceil(ys[j + 1])) + 1,
                max(0, int(xs[i])) : int(np.ceil(xs[i + 1])) + 1,
            ]
            if patch.size and patch.max() > 2:
                a = j * len(xs) + i
                faces.append((a, a + len(xs), a + len(xs) + 1, a + 1))
    if not faces:
        raise ValueError("보이는 데칼 화소 없음")
    ids, inds = np.unique(faces, return_inverse=True)
    pixels = np.column_stack((xx.ravel()[ids], yy.ravel()[ids]))
    xz = (
        frame.pixel_to_mesh(chain.picture_to_cut(pixels, mapping)) * scale
        + np.asarray(translation)[[0, 2]]
    )
    return {
        "xz": xz,
        "uv": np.column_stack(((pixels[:, 0] + 0.5) / w, 1 - (pixels[:, 1] + 0.5) / h)),
        "faces": inds.reshape(-1, 4),
    }


def inspection_boxes(center, radius, target, span, size=320, jaw=None, head=None):
    """Project the old skull including the jaw, independently of the replacement silhouette."""
    delta = np.asarray(center) - target
    boxes = {}
    for angle in (0, 45, 90, 180):
        theta = np.deg2rad(angle)
        horizontal = delta[:2] @ [np.cos(theta), np.sin(theta)]
        mid = size * (np.array([horizontal, -delta[2]]) / span + 0.5)
        extent = size * radius / span
        bounds = np.r_[mid - extent, mid + extent]
        if jaw is not None:
            bounds[3] = max(bounds[3], size * (0.5 - (jaw - target[2]) / span))
            if head is not None:
                cap = np.asarray(head)[np.asarray(head)[:, 2] >= jaw] - target
                u = size * (0.5 + (cap[:, :2] @ [np.cos(theta), np.sin(theta)]) / span)
                bounds[0], bounds[2] = min(bounds[0], u.min()), max(bounds[2], u.max())
                bounds[1] = min(bounds[1], size * (0.5 - cap[:, 2].max() / span))
        boxes[str(angle)] = np.round(bounds).astype(int).clip(0, size).tolist()
    return boxes


def body_pixels(image, box):
    rgb = np.asarray(image.convert("RGBA"), int)
    x0, y0, x1, y1 = box
    r, g, b, a = rgb[y0:y1, x0:x1].T
    return int(((r > 1.5 * g) & (r > 1.5 * b) & (a >= 128)).sum())


def jaw_row(skin):
    # The first sustained narrowing below the widest cheek separates jaw and neck.
    rows = np.count_nonzero(skin, axis=1)
    peak = int(np.argmax(rows))
    last = int(np.flatnonzero(rows)[-1])
    neck = np.flatnonzero(rows[peak:last] < 0.55 * rows[peak])
    if not len(neck):
        raise ValueError("피부 마스크에서 턱과 목 경계를 찾지 못했다")
    return int(peak + neck[0])


def jaw_plane(points, center, radius, skin_level):
    """Locate the front-to-back step under the chin, near the skin's jaw/neck transition."""
    points = np.asarray(points)
    middle = points[np.abs(points[:, 0] - center[0]) <= 0.3 * radius]
    levels = np.linspace(skin_level + 0.35 * radius, skin_level - 0.5 * radius, 64)
    step = levels[0] - levels[1]
    profile = np.full(len(levels), np.nan)
    for i, z in enumerate(levels):
        section = middle[np.abs(middle[:, 2] - z) <= 1.5 * step, 1]
        if len(section) >= 3:
            profile[i] = np.percentile(section, 5)
    valid = np.isfinite(profile)
    if valid.sum() < 5:
        raise ValueError("턱끝과 목의 옆면 표본 부족")
    profile = np.interp(levels[::-1], levels[valid][::-1], profile[valid][::-1])[::-1]
    profile = np.median(
        np.lib.stride_tricks.sliding_window_view(np.pad(profile, 2, mode="edge"), 5), axis=1
    )
    recession = profile[3:] - profile[:-3]
    i = int(np.argmax(recession))
    if recession[i] < 0.08 * radius:
        raise ValueError("피부 아래에서 턱끝과 목의 깊이 경계를 확인할 수 없다")
    return min(skin_level, float(levels[i + 2]))


def jaw_fragments(image, box, radius_px):
    """Count isolated body-coloured islands below the jaw within the ear span."""
    from PIL import Image, ImageDraw

    rgb = np.asarray(image.convert("RGBA"), int)
    r, g, b, a = rgb.transpose(2, 0, 1)
    mask = (r > 1.5 * g) & (r > 1.5 * b) & (a >= 128)
    x0, _, x1, jaw = box
    bottom = min(image.height, int(np.ceil(jaw + 0.3 * radius_px)))
    labels = Image.fromarray(np.uint8(mask)).copy()
    ys, xs = np.nonzero(mask[jaw:bottom, x0:x1])
    count = 0
    for x, y in zip(xs + x0, ys + jaw):
        if labels.getpixel((int(x), int(y))) != 1:
            continue
        ImageDraw.floodfill(labels, (int(x), int(y)), 2)
        yy, xx = np.nonzero(np.asarray(labels) == 2)
        if (
            len(xx)
            and max(np.ptp(xx), np.ptp(yy)) < 0.25 * radius_px
            and yy.min() >= jaw
            and yy.max() < bottom
        ):
            count += len(xx)
        labels.paste(0, mask=labels.point(lambda v: 255 if v == 2 else 0))
    return int(count)
