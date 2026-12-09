# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Pixel-aligned face parts on a static, embedded-UV Pixal head. glTF is Y-up."""

from dataclasses import dataclass
from pathlib import Path
import io
import json
import struct

import numpy as np
from PIL import Image, ImageFilter
from .. import glb
from . import carve, color, ledger, parts, texfix as fx, texsurface as ts

DEFAULT_FOV = 49.13
# Distances along the skin normal / head height. ADR-3D-2 §2C, §3.5;
# line is a tapered interval, white remains part of the head texture.
FACEPART_OFFSETS = {
    "white": 0.0,
    "brow": 0.003,
    "iris": 0.015,
    "highlight": 0.026,
    "line": (0.0, 0.005),
    "mouth": 0.003,
}
KINDS = ("white", "iris", "highlight", "line", "brow")
NAMES = tuple(side + "_" + kind for side in ("left", "right") for kind in KINDS) + (
    "mouth",
)
# Well-separated sRGB swatches for the independently rendered ownership image.
COLORS = dict(
    zip(
        NAMES,
        (
            (240, 96, 64),
            (0, 180, 220),
            (230, 210, 30),
            (60, 90, 240),
            (205, 30, 145),
            (30, 200, 85),
            (220, 115, 225),
            (120, 245, 30),
            (110, 45, 190),
            (240, 155, 30),
            (50, 130, 105),
        ),
    )
)


@dataclass(frozen=True)
class Camera:
    size: int
    fov: float = DEFAULT_FOV

    def __post_init__(self):
        if self.size < 2 or not 1 < self.fov < 175:
            raise ValueError("잘린 판 크기 또는 화각 오류")

    @property
    def dist(self):
        return 0.5 / np.tan(np.deg2rad(self.fov) / 2)

    def project(self, p):
        p = np.asarray(p)
        depth = self.dist - p[..., 2]
        if np.any(depth <= 0):
            raise ValueError("카메라 뒤로 넘어간 머리 좌표")
        xy = (
            p[..., :2] * [1, -1] * (self.size * self.dist / depth[..., None])
            + self.size / 2
        )
        # Reciprocal depth is affine on a projected triangle.
        return np.concatenate((xy, 1 / depth[..., None]), axis=-1)

    def at_depth(self, pixels, z):
        z = np.asarray(z)
        xy = (
            (np.asarray(pixels) - self.size / 2)
            * [1, -1]
            * ((self.dist - z) / (self.size * self.dist))[..., None]
        )
        return np.column_stack((xy, np.broadcast_to(z, xy.shape[:-1])))

    def lift(self, p, n, distance):
        ray = np.array([0, 0, self.dist]) - p
        facing = (ray * n).sum(1)
        if np.any(facing <= 0):
            raise ValueError("피부 뒷면 광선")
        return p + ray * (np.asarray(distance) / facing)[:, None]


def hits(cam, p, tri, corner=False):
    screen = cam.project(p)
    if not corner:
        screen[:, :2] -= 0.5
    extent = cam.size + int(corner)
    owner, bary = ts.raster(screen, tri, (extent, extent))
    valid = owner >= 0
    w = bary[valid] * screen[tri[owner[valid]], 2]
    bary[valid] = w / w.sum(1, keepdims=True)
    return owner, bary


def difference(a, b):
    if a.shape != b.shape or a.ndim != 3 or a.shape[2] != 4 or a.shape[0] != a.shape[1]:
        raise ValueError("같은 정사각 RGBA 잘린 판이 필요하다")
    if not np.array_equal(a[..., 3], b[..., 3]):
        raise ValueError("두 잘린 판의 알파 틀이 다르다")
    return (np.max(abs(a[..., :3].astype(int) - b[..., :3]), axis=2) > 10) & (
        a[..., 3] > 0
    )


def bounds(mask):
    y, x = np.where(mask)
    return (
        [int(x.min()), int(y.min()), int(x.max() + 1), int(y.max() + 1)]
        if len(x)
        else None
    )


def _glints(rgb, eye, disk, changed):
    """Compact neutral peaks on or touching the disk; shade is measured locally."""
    y, x = np.where(disk)
    result = np.zeros_like(disk)
    if not len(x):
        return result
    radius = max(2, round(eye["height"] * 0.18))
    top = max(0, y.min() - 2 * radius)
    bottom = min(len(rgb), y.max() + 2 * radius + 1)
    left = max(0, x.min() - 2 * radius)
    right = min(rgb.shape[1], x.max() + 2 * radius + 1)
    sl = np.s_[top:bottom, left:right]
    color = rgb[sl].astype(float)
    intensity = fx.lum(rgb[sl])
    grey = Image.fromarray(np.rint(intensity * 255).astype(np.uint8))
    opening = grey.filter(ImageFilter.MinFilter(2 * radius + 1)).filter(
        ImageFilter.MaxFilter(2 * radius + 1)
    )
    chroma = color - color.mean(2, keepdims=True)
    pigment = np.median(chroma[disk[sl]], axis=0)
    length = np.linalg.norm(pigment)
    neutral = np.ptp(color, axis=2) < 50
    if length > 7:
        neutral &= chroma @ (pigment / length) < max(5, 0.42 * length)
    peaks = (
        neutral & (intensity > 0.44) & (intensity - np.asarray(opening) / 255 > 0.12)
    )
    near = fx.grow(disk[sl], radius)
    for yy, xx in fx.clusters(peaks):
        if (
            not near[yy, xx].any()
            or len(xx) > max(5, 0.09 * len(x))
            or max(np.ptp(xx), np.ptp(yy)) > 3.7 * max(1, min(np.ptp(xx), np.ptp(yy)))
        ):
            continue
        cy, cx = np.median(yy), np.median(xx)
        angles = np.arange(8) * np.pi / 4
        sy = (
            np.rint(cy + (np.ptp(yy) / 2 + 2) * np.sin(angles))
            .astype(int)
            .clip(0, len(intensity) - 1)
        )
        sx = (
            np.rint(cx + (np.ptp(xx) / 2 + 2) * np.cos(angles))
            .astype(int)
            .clip(0, intensity.shape[1] - 1)
        )
        island = np.zeros_like(intensity, bool)
        island[yy, xx] = True
        ring = fx.grow(island, max(2, radius // 2)) & ~island
        if (
            not ring.any()
            or np.quantile(intensity[yy, xx], 0.90)
            <= np.quantile(intensity[ring], 0.92) + 0.03
        ):
            continue
        if (
            np.count_nonzero(intensity[sy, sx] < np.median(intensity[yy, xx]) - 0.09)
            >= 5
        ):
            result[top + yy, left + xx] = True
    return result & changed


def _component_eyes(rgb, changed):
    """Recover a pair from changed lobes flanking a darker disk, regardless of frame or hue."""
    light = fx.lum(rgb)
    neutral = (np.ptp(rgb, axis=2) < 40) & (light > 0.55)
    candidates = []
    for y, x in fx.clusters(changed):
        w, h = np.ptp(x) + 1, np.ptp(y) + 1
        if not 1.15 * h < w < 7 * h or len(x) < 24:
            continue
        local = np.zeros((h, w), bool)
        local[y - y.min(), x - x.min()] = True
        sl = np.s_[y.min() : y.max() + 1, x.min() : x.max() + 1]
        pale = neutral[sl] & local
        lobes = sorted(fx.clusters(pale), key=lambda p: len(p[0]), reverse=True)[:2]
        if len(lobes) != 2 or min(len(v) for v, u in lobes) < 0.035 * len(x):
            continue
        lobes.sort(key=lambda p: p[1].mean())
        l, r = lobes
        if r[1].mean() - l[1].mean() < 0.3 * w:
            continue
        left = np.quantile(l[1], 0.93)
        right = np.quantile(r[1], 0.07)
        if right - left < 0.09 * w:
            continue
        opening = np.zeros_like(local)
        for col in range(w):
            yy = np.where(pale[:, col])[0]
            if len(yy):
                opening[yy[0] : yy[-1] + 1, col] = True
        traced = np.flatnonzero(
            opening.any(0) & ((np.arange(w) < left - 1) | (np.arange(w) > right + 1))
        )
        if len(traced) < 3:
            continue
        cols = np.arange(traced[0], traced[-1] + 1)
        top = np.rint(
            np.interp(cols, traced, [np.where(opening[:, c])[0][0] for c in traced])
        ).astype(int)
        bottom = np.rint(
            np.interp(cols, traced, [np.where(opening[:, c])[0][-1] for c in traced])
        ).astype(int)
        for c, t, d in zip(cols, top, bottom):
            opening[t : d + 1, c] = True
        disk = (
            opening & ~pale & (np.arange(w) >= left - 1) & (np.arange(w) <= right + 1)
        )
        if disk.sum() < 0.03 * len(x):
            continue
        candidates.append(
            (
                len(x),
                x.mean(),
                y.mean(),
                w,
                h,
                sl,
                opening,
                disk,
                local,
                cols + x.min(),
                top + y.min(),
                bottom + y.min(),
            )
        )
    pairs = []
    for i, a in enumerate(candidates):
        for b in candidates[i + 1 :]:
            if (
                abs(a[2] - b[2]) < max(a[4], b[4])
                and abs(a[1] - b[1]) > max(a[3], b[3])
                and min(a[3], b[3]) > 0.55 * max(a[3], b[3])
            ):
                pairs.append((min(a[0], b[0]), a, b))
    if not pairs:
        return None
    _, a, b = max(pairs, key=lambda pair: pair[0])
    f = {
        key: np.zeros_like(changed)
        for key in ("opening", "iris", "brow", "liner", "lower")
    }
    f["eyes"] = []
    for _, _, _, w, h, sl, opening, disk, local, x, t, d in sorted(
        (a, b), key=lambda c: c[1]
    ):
        f["opening"][sl] |= opening
        f["iris"][sl] |= disk
        f["liner"][sl] |= local & ~opening
        zone = np.zeros_like(changed)
        zone[max(0, min(t) - 2 * h) : sl[0].start, x.min() : x.max() + 1] = True
        for by, bx in fx.clusters(zone & changed):
            if np.ptp(bx) > 2 * np.ptp(by) and np.ptp(bx) > 0.25 * w:
                f["brow"][by, bx] = True
        f["eyes"].append(dict(xs=x, top=t, bottom=d, span=float(w), height=float(h)))
    return f


def _lower_stroke(rgb, bare, eye, area):
    """Recover sclera clipped by the iris tracing ROI and the full lower ink valley."""
    white = np.zeros_like(area)
    stroke = np.zeros_like(area)
    for x, bottom in zip(eye["xs"], eye["bottom"]):
        y = np.arange(
            bottom + 1, min(len(rgb), bottom + 2 + round(0.55 * eye["height"]))
        )
        if not len(y):
            continue
        colors = rgb[y, x].astype(float)
        light = fx.lum(rgb[y, x])
        surround = fx.lum(bare[y, x])
        pale = (
            (np.ptp(colors, axis=1) < 42)
            & (colors[:, 0] - colors[:, 2] < 31)
            & (light > 0.46)
        )
        stops = np.flatnonzero(~pale)
        end = stops[0] if len(stops) else len(y)
        white[y[:end], x] = area[y[:end], x]
        # Follow an actual darker stroke, not an extrapolation across a gap.
        valley = area[y, x] & (surround - light > 0.075) & (light < 0.54)
        valley[:end] = False
        for run in np.split(
            np.flatnonzero(valley),
            np.flatnonzero(np.diff(np.flatnonzero(valley)) > 1) + 1,
        ):
            if len(run) and run[0] - end <= max(2, 0.12 * eye["height"]):
                stroke[y[run], x] = True
    return white, stroke


def lid_ink(rgb, candidate, span):
    """Keep a dark ridge bounded by lighter pixels on opposite sides in the artwork."""
    y, x = np.where(candidate)
    out = np.zeros_like(candidate)
    if not len(x):
        return out
    light = fx.lum(rgb)
    h, w = light.shape
    center = light[y, x]
    evidence = np.zeros(len(x))
    for radius in sorted(
        {max(1, round(span * f)) for f in (0.012, 0.025, 0.045, 0.07)}
    ):
        for dy, dx in ((radius, 0), (0, radius), (radius, radius), (radius, -radius)):
            a = light[(y - dy).clip(0, h - 1), (x - dx).clip(0, w - 1)]
            b = light[(y + dy).clip(0, h - 1), (x + dx).clip(0, w - 1)]
            evidence = np.maximum(evidence, np.minimum(a, b) - center)
    # The darkest core may meet an equally dark pupil on the eye side.
    out[y, x] = (evidence > 0.047) | (center < 0.145)
    # A narrow tail can fade without leaving a measurable ridge. Remove a
    # weak connected region only when it has a broad interior of its own.
    weak = candidate & ~out
    kernel = 2 * max(1, round(span * 0.02)) + 1
    core = np.asarray(Image.fromarray(weak).filter(ImageFilter.MinFilter(kernel)))
    for yy, xx in fx.clusters(weak):
        if not core[yy, xx].any():
            out[yy, xx] = True
    return out


def _redrawn_features(rgb, bare, diff, feat, masks):
    """Recover detached brows, pale lobes and iris pigment beyond the opening tracer."""
    light = fx.lum(rgb)
    contrast = fx.lum(bare) - light
    yy, xx = np.ogrid[: len(rgb), : rgb.shape[1]]
    for side, eye in zip(("left", "right"), feat["eyes"]):
        white, iris, glint, line, brow = (masks[side + "_" + k] for k in KINDS)
        if not iris.any():
            continue
        x0 = eye["xs"][0]
        x1 = eye["xs"][-1]
        span = eye["span"]
        cy = np.median(np.where(iris)[0])
        zone = (
            (xx >= x0 - 0.32 * span)
            & (xx <= x1 + 0.32 * span)
            & (yy > cy - 1.25 * span)
            & (yy < cy + 0.52 * span)
        )
        ink = zone & diff & (contrast > 0.20) & (light < 0.44)
        brows = []
        for minimum in (0.20, 0.30, 0.40):
            brows = [
                (y, x)
                for y, x in fx.clusters(ink & (contrast >= minimum))
                if np.ptp(x) > 0.62 * span
                and y.mean() < cy - 0.43 * span
                and y.max() < cy - 0.17 * span
                and np.ptp(x) > 1.9 * np.ptp(y)
            ]
            if brows:
                break
        if not brows:
            continue
        by, bx = max(brows, key=lambda pair: len(pair[0]))
        brow[:] = False
        brow[by, bx] = True
        brow |= fx.grow(brow, 2) & diff & (contrast > 0.12)
        basin = zone & (yy > by.max() - span * 0.08) & ~brow & diff
        # Both pale lobes must connect to the traced sclera. This stops a
        # nearby forehead highlight from becoming part of the opening.
        pale = basin & (np.ptp(rgb, axis=2) < 45) & (light > 0.36)
        for y, x in fx.clusters(pale):
            if white[y, x].any():
                white[y, x] = True
        r, g, b = rgb.astype(int).transpose(2, 0, 1)
        colour = (b > r + 10) & (b > g + 6)
        if np.count_nonzero(iris & colour) > 0.2 * iris.sum():
            for y, x in fx.clusters(basin & colour):
                if np.count_nonzero(iris[y, x]) > iris.sum() * 0.1:
                    for col in np.unique(x):
                        rows = y[x == col]
                        iris[rows.min() : rows.max() + 1, col] = True
            # Preserve neutral specular islands enclosed by the restored iris.
            for y, x in fx.clusters(
                basin & (light > 0.72) & (np.ptp(rgb, axis=2) < 55)
            ):
                if len(x) < 0.14 * iris.sum() and np.mean(fx.grow(iris, 2)[y, x]) > 0.9:
                    glint[y, x] = True
        iris &= diff & ~glint
        white &= ~(iris | glint | brow)
        for y, x in fx.clusters(basin & (contrast > 0.14) & (light < 0.52)):
            if line[y, x].any() or iris[y, x].any():
                line[y, x] = True
        line &= ~(white | iris | glint | brow)
        # At the eye boundary, identical dark pigment in the iris can hide
        # one side of a genuine stroke. Only prune detached diffuse shading.
        contact = fx.grow(white | iris | glint, max(1, round(span * 0.04)))
        line &= contact | lid_ink(rgb, line, span)
    if masks["mouth"].any():
        return
    points = fx.eye_points(feat)
    cx, cy = points.mean(0)
    width = np.mean([e["span"] for e in feat["eyes"]])
    midline = (
        (abs(xx - cx) < 1.1 * width) & (yy > cy + 0.8 * width) & (yy < cy + 2.6 * width)
    )
    lips = [
        (y, x)
        for y, x in fx.clusters(midline & diff & (contrast > 0.13) & (light < 0.56))
        if np.ptp(x) > 0.44 * width
        and np.ptp(x) > 3 * np.ptp(y)
        and abs(x.mean() - cx) < 0.27 * width
    ]
    if lips:
        y, x = max(lips, key=lambda pair: np.ptp(pair[1]))
        masks["mouth"][y, x] = True


def _drawing_difference(a, b, whole):
    return (
        (
            np.any(np.abs(a[..., :3].astype(int) - b[..., :3]) > 10, axis=2)
            & (a[..., 3] > 127)
            & (b[..., 3] > 127)
        )
        if whole
        else difference(a, b)
    )


class FaceEvidenceError(ValueError):
    """The supplied pair cannot support a faceparts result."""


def separate(a, b, *, whole=False, repair_skin=False):
    diff = _drawing_difference(a, b, whole)
    masks = {k: np.zeros_like(diff) for k in NAMES}
    if not diff.any():
        return masks, diff, []
    rgb = a[..., :3]
    try:
        f = fx.features(rgb, drawing=True)
    except ValueError:
        f = None
        if whole:
            # Use the existing pigment tracer on blue-dominant irises. Only the
            # analysis copy changes channels; the exported pigment is the source.
            r, g, blue = rgb.astype(int).transpose(2, 0, 1)
            blue_seed = (blue > g + 7) & (blue > r + 10) & diff
            probe = rgb.copy()
            probe[blue_seed] = rgb[blue_seed][:, [0, 2, 1]]
            try:
                f = fx.features(probe, drawing=True)
            except ValueError:
                pass
        if f is None:
            f = _component_eyes(rgb, diff)
    if f is not None:
        cols = np.arange(diff.shape[1])
        mid = np.mean([e["xs"].mean() for e in f["eyes"]])
        light = fx.lum(rgb)
        for side, e in zip(("left", "right"), f["eyes"]):
            side_mask = (cols < mid) if side == "left" else (cols >= mid)
            area = side_mask & diff
            disk = f["iris"] & area
            # Isolated bright, neutral islands enclosed by the pigmented disk.
            highlight = _glints(rgb, e, disk, area)
            masks[side + "_highlight"] = highlight
            masks[side + "_iris"] = disk & ~highlight
            extra_white, lower = _lower_stroke(rgb, b[..., :3], e, area)
            white = ((area & f["opening"]) | extra_white) & ~(disk | highlight)
            masks[side + "_white"] = white
            brow = area & f["brow"] & ~(f["opening"] | highlight)
            masks[side + "_brow"] = brow
            # A skin shade changed by the inpaint does not constitute a stroke.
            dark = light < fx.lum(b[..., :3]) - 0.055
            upper = fx.grow(f["liner"], max(1, round(e["height"] * 0.045))) & (
                light < 0.52
            )
            masks[side + "_line"] = (
                area
                & (upper | f["liner"] | f["lower"] | lower)
                & dark
                & ~(brow | white | disk | highlight)
            )
        mouth = fx.mouth_trace(rgb, f)
        if mouth is not None:
            path = np.zeros_like(diff)
            path[mouth[1], mouth[0]] = True
            radius = max(1, round(f["eyes"][0]["height"] * 0.10))
            masks["mouth"] = (
                diff & fx.grow(path, radius) & (light < fx.lum(b[..., :3]) - 0.045)
            )
    if whole and f is not None:
        _redrawn_features(rgb, b[..., :3], diff, f, masks)
    missing_eye = not all(
        masks[side + "_" + kind].any()
        for side in ("left", "right")
        for kind in ("white", "iris")
    )
    if repair_skin or (whole and missing_eye):
        from . import faceskin

        trial = masks.copy()
        try:
            faceskin.validate_eyes(trial, a, b)
            if whole and any(
                trial[side + "_iris"].sum() < 10 for side in ("left", "right")
            ):
                raise ValueError("눈 복원에 필요한 좌우 홍채 증거 부족")
        except ValueError:
            recovered = faceskin.recover_pair(a, b) if whole else None
            if recovered is not None:
                masks.update(recovered)
            elif repair_skin:
                raise
        else:
            masks = trial
    return _component_receipt(diff, masks)


def _component_receipt(diff, masks):
    used = np.logical_or.reduce(list(masks.values()))
    other = diff & ~used
    components = []
    for y, x in fx.clusters(diff):
        counts = {
            k: int(mask[y, x].sum()) for k, mask in masks.items() if mask[y, x].any()
        }
        components.append(
            dict(
                box=[int(x.min()), int(y.min()), int(x.max() + 1), int(y.max() + 1)],
                pixels=len(x),
                parts=counts,
                other=int(other[y, x].sum()),
            )
        )
    return masks, other, components


def pair_audit(a, b, masks):
    """Count even a one-byte change away from the detected feature neighbourhoods."""
    changed = np.any(a != b, axis=2)
    near = np.zeros_like(changed)
    groups = [[side + "_" + kind for kind in KINDS] for side in ("left", "right")]
    for keys in [*groups, ["mouth"]]:
        box = bounds(np.logical_or.reduce([masks[key] for key in keys]))
        if box:
            x, y, right, bottom = box
            pad = max(2, round((right - x) / 3))
            near[max(0, y - pad) : bottom + pad, max(0, x - pad) : right + pad] = True
    outside = changed & ~near
    return dict(
        byte_changed_pixels=int(changed.sum()),
        outside_changed=int(outside.sum()),
        outside_box=bounds(outside),
    )


def skin_paint(a, b, masks):
    """Reconstruct the exposed white beneath a moving iris using same-row sclera."""
    rgb = b[..., :3].copy()
    patch = np.zeros(a.shape[:2], bool)
    for side in ("left", "right"):
        white = masks[side + "_white"]
        disk = masks[side + "_iris"] | masks[side + "_highlight"]
        if disk.any() and not white.any():
            raise ValueError("눈동자 둘레 흰자 표본 없음")
        rows = np.flatnonzero(white.any(1))
        rgb[white] = a[white, :3]
        for y in np.flatnonzero(disk.any(1)):
            row = rows[np.argmin(abs(rows - y))]
            x = np.flatnonzero(white[row])
            dst = np.flatnonzero(disk[y])
            for ch in range(3):
                rgb[y, dst, ch] = np.rint(np.interp(dst, x, a[row, x, ch]))
        patch |= white | disk
    # A painted test head also has brow, lip and liner underneath the plates.
    patch |= np.logical_or.reduce(list(masks.values()))
    return rgb, patch


def iou(a, b):
    union = (a | b).sum()
    return float((a & b).sum() / union) if union else None


def visible_skin(valid, connected, hair, z, baseline, tolerance):
    # An attached recessed eye socket is expected. A nearer nose or fringe
    # cannot be treated as a socket even if its texture has a skin colour.
    residual = z - baseline
    return (
        valid
        & connected
        & ~hair
        & (residual <= tolerance)
        & (residual >= -3 * tolerance)
    )


def _pixels(texture, uv):
    h, w = texture.shape[:2]
    pos = uv * [w, h] - 0.5
    a, b = np.floor(pos).astype(int).T
    u, v = (pos - np.floor(pos)).T
    val = sum(
        texture[(b + j) % h, (a + i) % w, :3] * weight[:, None]
        for i, j, weight in (
            (0, 0, (1 - u) * (1 - v)),
            (1, 0, u * (1 - v)),
            (0, 1, (1 - u) * v),
            (1, 1, u * v),
        )
    )
    return np.rint(val).clip(0, 255).astype(np.uint8)


def _connected_hair(rgb, fg):
    img = Image.fromarray(rgb).convert("RGBA")
    img.putalpha(Image.fromarray(fg))
    labels = parts.masks(img)
    out = np.zeros_like(fg)
    if not fg.any():
        return out, labels["skin"]
    # A uniformly skin-coloured bald surface has no distinct crown pigment.
    if (
        not labels["skin"].any()
        and np.all(np.ptp(rgb[fg], axis=0) < 3)
        and fx.skin_pixels(rgb)[fg].all()
    ):
        return out, fg.copy()
    top = np.where(fg)[0].min() + np.ptp(np.where(fg)[0]) * parts.RULES["crown_height"]
    for y, x in fx.clusters(labels["hair"]):
        if y.min() <= top:
            out[y, x] = True
    return out, labels["skin"]


def _reference(z, skin, patch, region, height):
    """Robust local skin graph. The painted feature and obstructing surfaces cannot seed it."""
    y, x = np.where(region)
    base = np.full(z.shape, np.nan)
    if not len(x):
        return base, np.nan
    cx, cy = x.mean(), y.mean()
    radius = max(4.0, float(np.ptp(x)), float(np.ptp(y)))
    yy, xx = np.ogrid[: z.shape[0], : z.shape[1]]
    candidates = (
        skin
        & ~patch
        & (((xx - cx) / radius) ** 2 + ((yy - cy) / radius) ** 2 < 1.45**2)
    )
    v, u = np.where(candidates)
    if len(v) < 12:
        return base, np.nan
    skip = max(1, len(v) // 5000)
    v, u = v[::skip], u[::skip]

    def terms(x, y):
        x = (x - cx) / radius
        y = (y - cy) / radius
        return np.stack((np.ones_like(x), x, y, x * x, x * y, y * y), axis=-1)

    A = terms(u, v)
    w = np.ones(len(u))
    for _ in range(5):
        root = np.sqrt(w)
        fit, _, rank, _ = np.linalg.lstsq(A * root[:, None], z[v, u] * root, rcond=1e-7)
        if rank != 6:
            return base, np.nan
        err = np.abs(z[v, u] - A @ fit)
        mad = max(0.001 * height, float(np.median(err)))
        w = 1 / (1 + (err / (2 * mad)) ** 2)
    base[y, x] = terms(x, y) @ fit
    return base, min(0.045 * height, max(0.018 * height, 4 * mad))


def _surface(material, cam, masks, b, *, whole=False):
    from .carve_stage import _face_grow

    mesh = material.mesh
    p = mesh.positions
    tri = mesh.faces
    unique, inv = np.unique(p, axis=0, return_inverse=True)
    welded = inv.ravel()[tri]
    normals = np.zeros_like(unique)
    face = np.cross(p[tri[:, 1]] - p[tri[:, 0]], p[tri[:, 2]] - p[tri[:, 0]])
    for col in welded.T:
        np.add.at(normals, col, face)
    normals = carve._unit_vectors(normals)[inv.ravel()]
    owner, weight = hits(cam, p, tri)
    valid = owner >= 0
    ids = tri[owner[valid]]
    w = weight[valid, :, None]
    depth = np.zeros(valid.shape)
    depth[valid] = (p[ids, 2] * weight[valid]).sum(1)
    rgb = np.zeros((*valid.shape, 3), np.uint8)
    rgb[valid] = _pixels(material.base, (mesh.uv[ids] * w).sum(1))
    hair, skin = _connected_hair(rgb, valid)
    src_hair, _ = _connected_hair(b[..., :3], b[..., 3] > 0)
    if whole:
        # A removed eye and the skin directly below it supply independent local
        # samples even on a red-haired character with warm cheek shadows.
        for side in ("left", "right"):
            opening = masks[side + "_white"] | masks[side + "_iris"]
            box = bounds(opening)
            if not box:
                continue
            x0, y0, x1, y1 = box
            h = y1 - y0
            cheek = b[y1 : min(len(b), y1 + h // 2 + 1), x0:x1, :3].reshape(-1, 3)
            if not len(cheek):
                continue
            samples = np.median(b[opening, :3], axis=0)
            cheek_ref = np.median(cheek, axis=0)

            # Two colours must support skin on both the drawing and the first mesh hit.
            def corroborated(c):
                delta = c - samples
                cheek_delta = c - cheek_ref
                return (
                    (np.ptp(delta, axis=2) < 32)
                    & (np.ptp(cheek_delta, axis=2) < 38)
                    & (abs(delta.mean(2)) < 67)
                    & (abs(cheek_delta.mean(2)) < 76)
                )

            agree = np.zeros_like(valid)
            w = x1 - x0
            region = np.s_[
                max(0, y0 - w) : min(len(b), y1 + h),
                max(0, x0 - w // 2) : min(len(b), x1 + w // 2),
            ]
            agree[region] = (
                corroborated(rgb[region])
                & corroborated(b[region][..., :3])
                & valid[region]
            )
            hair &= ~agree
            src_hair &= ~agree
            skin |= agree
    observed_hair = hair
    hair = src_hair.copy()
    patch = np.logical_or.reduce(list(masks.values()))
    baseline = np.full_like(depth, np.nan)
    tolerance = np.zeros_like(depth)
    H = float(np.ptp(p[:, 1]))
    for region in (
        np.logical_or.reduce([masks["left_" + k] for k in KINDS]),
        np.logical_or.reduce([masks["right_" + k] for k in KINDS]),
        masks["mouth"],
    ):
        ref, tol = _reference(
            depth, skin & valid & ~(hair | observed_hair), patch, region, H
        )
        baseline[region] = ref[region]
        tolerance[region] = tol
    _, _, pairs = carve.form_edges(welded)
    # White sclera on the painted fixture shares the crown palette. A frontal
    # screen connection through the temple is not a bridge between mesh sheets.
    # Inside an erased zone only extend crown pigment on its own surface, or
    # reject a layer demonstrably in front of the surrounding skin.
    count = np.bincount(owner[valid], minlength=len(tri))

    def majority(pixels):
        votes = np.bincount(owner[valid & pixels], minlength=len(tri))
        return (votes > 0) & (votes >= 0.5 * count)

    crown = majority(src_hair & observed_hair & ~patch)
    candidates = majority(observed_hair)
    socket = majority(patch & (depth < baseline - 0.008 * H) & ~src_hair)
    grow_hair = _face_grow(
        crown.astype(np.uint8), p[tri].mean(1), pairs, 0.08 * H, ~candidates | socket
    )
    hair |= observed_hair & (
        (~patch) | (grow_hair[owner.clip(0)] == 1) | (depth > baseline + tolerance)
    )
    hc = np.bincount(owner[valid & hair], minlength=len(tri))
    sc = np.bincount(owner[valid & ~hair & skin & ~patch], minlength=len(tri))
    count = np.bincount(owner[valid], minlength=len(tri))
    blocked = (hc > 0) & (hc >= 0.5 * count)
    seeds = (sc > 0).astype(np.uint8)
    seeds[blocked] = 0
    # A connected path from visible skin is needed even if two sheets touch
    # in projection. The graph crosses welded manifold edges only.
    labels = _face_grow(seeds, p[tri].mean(1), pairs, 0.18 * H, blocked)
    connected = labels[owner.clip(0)] == 1
    usable = visible_skin(valid, connected, hair, depth, baseline, tolerance)
    corners, weights = hits(cam, p, tri, corner=True)
    cids = tri[corners.clip(0)]
    points = (p[cids] * weights[..., None]).sum(2)
    normal = carve._unit_vectors((normals[cids] * weights[..., None]).sum(2))
    facing = (
        normal * carve._unit_vectors(np.array([0.0, 0.0, cam.dist]) - points)
    ).sum(2)
    good = (corners >= 0) & (labels[corners.clip(0)] == 1) & (facing > 0.25)
    # Do not bridge a depth discontinuity with a quad, even if its centre is valid.
    for j, i in ((0, 0), (0, 1), (1, 0), (1, 1)):
        edge = points[j : j + cam.size, i : i + cam.size, 2]
        usable &= good[j : j + cam.size, i : i + cam.size] & (
            abs(edge - depth) < 0.012 * H
        )
    return dict(
        keep=usable,
        valid=valid,
        hair=hair,
        connected=connected,
        depth=depth,
        baseline=baseline,
        tolerance=tolerance,
        points=points,
        normals=normal,
        corner_skin=good,
        labels=labels,
        owner=owner,
        height=H,
    )


def _paint_atlas(material, cam, surface, mask, paint, ids_image):
    mesh = material.mesh
    base = material.base.copy()
    id_atlas = np.zeros_like(base)
    visible = mask & surface["keep"]
    if not visible.any():
        return base, id_atlas, 0
    # Pull colour for every UV texel covered by a visible triangle. A screen
    # pixel splat would leave the old iris in the gaps of a high-resolution atlas.
    candidate = np.unique(surface["owner"][fx.grow(visible, 2) & surface["valid"]])
    candidate = candidate[surface["labels"][candidate] == 1]
    h, w = base.shape[:2]
    uv = mesh.uv * [w, h] - 0.5
    owner, bary = ts.raster(
        np.column_stack((uv, np.zeros(len(uv)))), mesh.faces[candidate], (h, w)
    )
    y, x = np.where(owner >= 0)
    idx = mesh.faces[candidate[owner[y, x]]]
    world = (mesh.positions[idx] * bary[y, x, :, None]).sum(1)
    xy = np.floor(cam.project(world)[:, :2]).astype(int)
    sx, sy = xy.T
    in_frame = (sx >= 0) & (sy >= 0) & (sx < cam.size) & (sy < cam.size)
    sx = sx.clip(0, cam.size - 1)
    sy = sy.clip(0, cam.size - 1)
    keep = (
        in_frame
        & visible[sy, sx]
        & (abs(surface["depth"][sy, sx] - world[:, 2]) < 0.004 * surface["height"])
    )
    y, x, sy, sx = (v[keep] for v in (y, x, sy, sx))
    base[y, x] = paint[sy, sx]
    id_atlas[y, x] = ids_image[sy, sx]
    return base, id_atlas, len(x)


REDRAW_OFFSETS = {**FACEPART_OFFSETS, "iris": 0.001, "highlight": 0.0018}


def plate(cam, surface, key, allowed, extent, offsets=None):
    y, x = np.where(allowed)
    # Row-major quad grid with shared corners; glTF serialises each quad as two triangles.
    corners = np.stack(
        (
            y * (cam.size + 1) + x,
            y * (cam.size + 1) + x + 1,
            (y + 1) * (cam.size + 1) + x,
            (y + 1) * (cam.size + 1) + x + 1,
        ),
        axis=1,
    )
    flat, inv = np.unique(corners, return_inverse=True)
    q = inv.reshape(-1, 4)
    cy, cx = np.divmod(flat, cam.size + 1)
    kind = key.split("_")[-1]
    lo = (FACEPART_OFFSETS if offsets is None else offsets)[kind]
    if kind == "line":
        left, right = extent
        phase = ((cx - left) / max(1, right - left)).clip(0, 1)
        if key.startswith("left"):
            phase = 1 - phase
        # The small positive floor prevents coplanar depth ties.
        lo = lo[0] + (lo[1] - lo[0]) * (0.08 + 0.92 * phase**2)
    points, normals = surface["points"][cy, cx], surface["normals"][cy, cx]
    if key in surface.get("groove_shift", {}):
        from .facesocket import bend_plate

        points, normals = bend_plate(cam, surface, key, cy, cx, points, normals)
    p = cam.lift(points, normals, np.asarray(lo) * surface["height"])
    faces = np.vstack((q[:, [0, 2, 1]], q[:, [1, 2, 3]]))
    return p, faces, np.column_stack((cx, cy)) / cam.size


def _png(arr):
    f = io.BytesIO()
    Image.fromarray(arr).save(f, format="PNG")
    return f.getvalue()


class _Output:
    def __init__(self, path):
        self.doc, data = glb._chunks(Path(path).read_bytes())
        self.binary = bytearray(data)
        self.doc.setdefault("extensionsUsed", [])
        if "KHR_materials_unlit" not in self.doc["extensionsUsed"]:
            self.doc["extensionsUsed"].append("KHR_materials_unlit")
        self.sampler = len(self.doc.setdefault("samplers", []))
        self.doc["samplers"].append(
            dict(magFilter=9729, minFilter=9729, wrapS=33071, wrapT=33071)
        )

    def view(self, blob):
        b = self.binary
        b.extend(bytes(-len(b) % 4))
        offset = len(b)
        b.extend(blob)
        views = self.doc["bufferViews"]
        views.append(dict(buffer=0, byteOffset=offset, byteLength=len(blob)))
        return len(views) - 1

    def replace_skin_colour(self, material, base):
        prim = self.doc["meshes"][0]["primitives"][0]
        slot = self.doc["materials"][prim["material"]]["pbrMetallicRoughness"][
            "baseColorTexture"
        ]
        original = self.doc["textures"][slot["index"]]
        # The embedded source may use EXT_texture_webp with no core source.
        # The replacement is PNG. Preserve the sampler on its new core texture.
        texture = {"sampler": original["sampler"]} if "sampler" in original else {}
        pixels = material.images["baseColorTexture"].copy()
        pixels[..., :3] = base
        self.doc["images"].append(
            dict(bufferView=self.view(_png(pixels)), mimeType="image/png")
        )
        texture["source"] = len(self.doc["images"]) - 1
        self.doc["textures"].append(texture)
        slot["index"] = len(self.doc["textures"]) - 1

    def accessor(self, arr, kind, dtype, component):
        arr = np.asarray(arr, dtype=dtype)
        acc = dict(
            bufferView=self.view(arr.tobytes()),
            componentType=component,
            count=len(arr),
            type=kind,
        )
        if kind == "VEC3":
            acc.update(min=arr.min(0).tolist(), max=arr.max(0).tolist())
        self.doc["accessors"].append(acc)
        return len(self.doc["accessors"]) - 1

    def add(self, name, geometry, rgba):
        doc = self.doc
        p, faces, uv = geometry
        pi = self.accessor(p, "VEC3", "<f4", 5126)
        ti = self.accessor(uv, "VEC2", "<f4", 5126)
        ix = self.accessor(faces.ravel(), "SCALAR", "<u4", 5125)
        doc["images"].append(
            dict(bufferView=self.view(_png(rgba)), mimeType="image/png", name=name)
        )
        doc["textures"].append(
            dict(source=len(doc["images"]) - 1, sampler=self.sampler)
        )
        doc["materials"].append(
            dict(
                name=name,
                doubleSided=True,
                alphaMode="BLEND",
                extensions={"KHR_materials_unlit": {}},
                pbrMetallicRoughness=dict(
                    baseColorTexture=dict(index=len(doc["textures"]) - 1),
                    roughnessFactor=1,
                    metallicFactor=0,
                ),
            )
        )
        doc["meshes"].append(
            dict(
                name=name,
                primitives=[
                    dict(
                        attributes={"POSITION": pi, "TEXCOORD_0": ti},
                        indices=ix,
                        material=len(doc["materials"]) - 1,
                        mode=4,
                    )
                ],
            )
        )
        doc["nodes"].append(dict(mesh=len(doc["meshes"]) - 1, name=name))
        doc["scenes"][doc.get("scene", 0)]["nodes"].append(len(doc["nodes"]) - 1)

    def save(self, path):
        self.doc["buffers"][0]["byteLength"] = len(self.binary)
        self.binary.extend(bytes(-len(self.binary) % 4))
        j = json.dumps(self.doc, ensure_ascii=False, separators=(",", ":")).encode()
        j += b" " * (-len(j) % 4)
        body = (
            struct.pack("<II", len(j), 0x4E4F534A)
            + j
            + struct.pack("<II", len(self.binary), 0x004E4942)
            + self.binary
        )
        Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)


def _alpha(mask):
    # Coverage at the coarser texture boundary. Keep a one-pixel lash readable.
    hard = Image.fromarray(mask.astype(np.uint8) * 255)
    soft = np.array(hard.filter(ImageFilter.GaussianBlur(0.65)))
    return np.where(mask, 216 + np.rint(soft.astype(float) * 39 / 255), 0).astype(
        np.uint8
    )


def redraw_alignment(a, b):
    if (
        a.shape != b.shape
        or a.ndim != 3
        or a.shape[-1] != 4
        or a.shape[0] != a.shape[1]
    ):
        raise ValueError("Whole redraws need a common square camera grid")
    ma, mb = a[..., 3] > 127, b[..., 3] > 127
    overlap = iou(ma, mb)
    if overlap is None or overlap < 0.97:
        raise ValueError("Whole redraw silhouette IoU below 0.97")
    # Subpixel translation of silhouette boundaries by phase correlation, CPU.
    cross = np.fft.rfft2(mb) * np.conj(np.fft.rfft2(ma))
    corr = np.fft.irfft2(cross / np.maximum(abs(cross), 1e-9), s=ma.shape, axes=(0, 1))
    iy, ix = np.unravel_index(np.argmax(corr), corr.shape)

    def peak(k, line):
        l, c, r = line[(k - 1) % len(line)], line[k], line[(k + 1) % len(line)]
        sub = 0.5 * (l - r) / (l - 2 * c + r) if l + r < 2 * c else 0.0
        return float((k if k <= len(line) // 2 else k - len(line)) + sub)

    shift = [peak(ix, corr[iy, :]), peak(iy, corr[:, ix])]
    if max(map(abs, shift)) >= 1:
        raise ValueError(f"Whole redraw shift reaches one pixel: {shift}")
    return dict(silhouette_iou=overlap, shift=list(shift))


def edge_matte(rgb, background, mask):
    """Unmix skin/iris edges where a background is known, then pad the UV filter."""
    rgba = np.dstack((rgb.copy(), _alpha(mask)))
    stats = _unmix_rim(rgba, rgb, background, mask)
    h, w = mask.shape
    offsets = ((-1, 0), (0, -1), (0, 1), (1, 0), (-1, -1), (-1, 1), (1, -1), (1, 1))
    # Each accepted pixel already has a quad with its exact silhouette.
    # Pad one texel for bilinear sampling to avoid applying coverage twice.
    halo = fx.grow(mask, 1) & ~mask
    hy, hx = np.where(halo)
    filled = np.zeros(len(hy), bool)
    for j, i in offsets:
        cy = (hy + j).clip(0, h - 1)
        cx = (hx + i).clip(0, w - 1)
        take = ~filled & mask[cy, cx]
        rgba[hy[take], hx[take]] = rgba[cy[take], cx[take]]
        filled |= take
        if filled.all():
            break
    return rgba, stats


def _unmix_rim(rgba, rgb, background, mask):
    core = np.asarray(Image.fromarray(mask).filter(ImageFilter.MinFilter(3)), bool)
    rim = mask & ~core
    y, x = np.where(rim)
    stats = dict(pixels=len(x), sampled=0, corrected=0, before=None, after=None)
    if not len(x) or not core.any():
        return stats
    offsets = [
        (j, i) for j in range(-3, 4) for i in range(-3, 4) if 0 < i * i + j * j <= 10
    ]
    offsets.sort(key=lambda d: d[0] ** 2 + d[1] ** 2)
    h, w = mask.shape
    dy, dx = np.array(offsets).T
    sy = (y[:, None] + dy).clip(0, h - 1)
    sx = (x[:, None] + dx).clip(0, w - 1)
    valid = core[sy, sx]
    found = valid.any(1)
    if not found.any():
        return stats
    nearest = valid.argmax(1)
    ix = np.flatnonzero(found)
    foreground = rgb[sy[ix, nearest[ix]], sx[ix, nearest[ix]]].astype(float)
    y, x = y[ix], x[ix]
    c = rgb[y, x].astype(float)
    gap = float(np.abs(c - foreground).mean())
    stats.update(sampled=len(x), before=gap, after=gap)
    if background is None:
        # A reflection's brightness falloff belongs to the source artwork.
        return stats
    back = background[y, x].astype(float)
    # glTF decodes baseColor RGB to linear light before blending straight alpha.
    background_linear = color.linear(back / 255)
    axis = color.linear(foreground / 255) - background_linear
    den = (axis * axis).sum(1)
    alpha = ((color.linear(c / 255) - background_linear) * axis).sum(1) / np.maximum(
        den, 1e-12
    )
    predicted = 255 * color.srgb(background_linear + alpha[:, None] * axis)
    residual = np.linalg.norm(c - predicted, axis=1)
    contrast = np.linalg.norm(foreground - back, axis=1)
    qualified = (
        (contrast > 24)
        & (alpha > 0.08)
        & (alpha < 0.97)
        & (residual < np.minimum(14, 0.14 * contrast))
    )
    yy, xx = y[qualified], x[qualified]
    rgba[yy, xx, :3] = foreground[qualified]
    rgba[yy, xx, 3] = np.rint(255 * alpha[qualified]).astype(np.uint8)
    stats.update(
        corrected=len(xx), after=float(np.abs(rgba[y, x, :3] - foreground).mean())
    )
    return stats


def build(
    original,
    faceless,
    model,
    out,
    fov=DEFAULT_FOV,
    *,
    whole=False,
    align_groove=False,
    coverage_model=None,
    strokes=None,
    repair_skin=False,
):
    """Write deterministic meshes, source masks and the atlas used by the ID pass."""
    out = Path(out)
    with Image.open(original) as im:
        a = np.array(im.convert("RGBA"))
    with Image.open(faceless) as im:
        b = np.array(im.convert("RGBA"))
    alignment = redraw_alignment(a, b) if whole else None
    if repair_skin:
        masks, other, components = separate(a, b, whole=whole, repair_skin=True)
    else:
        masks, other, components = separate(a, b, whole=True) if whole else separate(a, b)
    cam = Camera(len(a), fov)
    material = ts.Material(model)
    paint, patch = skin_paint(a, b, masks)
    id_image = np.zeros_like(paint)
    # The skin bake keeps its verified input. The plate ownership image, counts
    # and first-hit receipt must describe the visible drawing used for the plates.
    plate_masks = masks.copy()
    if strokes is not None:
        from . import facestrokes

        for side in ("left", "right"):
            key = side + "_brow"
            opening = (
                masks[side + "_white"]
                | masks[side + "_iris"]
                | masks[side + "_highlight"]
            )
            plate_masks[key] = facestrokes.brow_seed(
                a[..., :3], b[..., :3], masks[key], opening
            )
        if any(not np.array_equal(plate_masks[key], masks[key]) for key in plate_masks):
            _, other, components = _component_receipt(
                _drawing_difference(a, b, whole), plate_masks
            )
    target_ids = np.zeros_like(other, np.uint8)
    for i, (key, mask) in enumerate(plate_masks.items(), 1):
        target_ids[mask] = i
    Image.fromarray(target_ids).save(out / "source_ids.png")
    Image.fromarray(other).save(out / "other.png")
    table = {
        key: dict(pixels=int(mask.sum()), box=bounds(mask))
        for key, mask in plate_masks.items()
    }
    receipt = dict(
        fov=fov,
        size=cam.size,
        offsets=REDRAW_OFFSETS if whole else FACEPART_OFFSETS,
        parts=table,
        pair=pair_audit(a, b, plate_masks),
        other=int(other.sum()),
        components=components,
        changed_pixels=int((other | np.logical_or.reduce(list(plate_masks.values()))).sum()),
    )
    if whole:
        receipt["redraw_alignment"] = alignment
    if not patch.any():
        import shutil

        shutil.copyfile(model, out / "faceparts.glb")
        Image.fromarray(np.zeros_like(material.base)).save(out / "skin_ids.png")
        for row in table.values():
            row.update(discarded=0, quad_count=0)
        receipt.update(atlas_texels=0, plate_count=0)
        return receipt
    # Shading must not change the hair/skin classifier or the visible quads.
    surface_material = (
        ts.Material(coverage_model) if coverage_model is not None else material
    )
    surface = (
        _surface(surface_material, cam, masks, b, whole=True)
        if whole
        else _surface(material, cam, masks, b)
    )
    (out / "skin_faces.bin").write_bytes(np.packbits(surface["labels"] == 1).tobytes())
    if align_groove:
        from . import facesocket

        surface["groove_shift"] = {}
        for key, opening, line in facesocket.eyes(masks):
            if line.any():
                skin = surface["valid"] & surface["connected"] & ~surface["hair"]
                trace = facesocket.tracks(
                    surface["depth"], skin, line, opening, surface["height"], cam
                )
                surface["groove_shift"][key] = facesocket.shift_field(
                    trace, line.shape, np.ptp(np.where(line)[1]) + 1
                )
    for side in ("left", "right"):
        white = (
            masks[side + "_white"] | masks[side + "_iris"] | masks[side + "_highlight"]
        )
        id_image[white] = COLORS[side + "_white"]
    base, id_atlas, count = _paint_atlas(material, cam, surface, patch, paint, id_image)
    Image.fromarray(id_atlas).save(out / "skin_ids.png")
    # Draw the ownership decision on the input for first-hit inspection.
    vis = a.copy()
    vis[patch & surface["keep"], :3] = [65, 200, 125]
    vis[patch & ~surface["keep"], :3] = [250, 77, 51]
    Image.fromarray(vis).save(out / "first_hit.png")
    doc = _Output(model)
    if count and not repair_skin:
        doc.replace_skin_colour(material, base)
    if repair_skin:
        from . import faceskin

        receipt["skin_repair"] = faceskin.install(doc, material, cam, surface, masks, a, b, out)
    n = 0
    for key, mask in plate_masks.items():
        keep = mask & surface["keep"]
        row = table[key]
        row.update(discarded=int((mask & ~keep).sum()), quad_count=0)
        rejected = mask & ~keep
        reasons = {}
        for name, reason in (
            ("no_hit", ~surface["valid"]),
            ("hair", surface["hair"]),
            ("disconnected", ~surface["connected"]),
            (
                "depth",
                ~visible_skin(
                    surface["valid"],
                    surface["connected"],
                    surface["hair"],
                    surface["depth"],
                    surface["baseline"],
                    surface["tolerance"],
                ),
            ),
        ):
            reasons[name] = int((rejected & reason).sum())
            rejected &= ~reason
        reasons["corner_or_grazing"] = int(rejected.sum())
        row["discard_reasons"] = reasons
        if strokes is not None and key.endswith(("_line", "_brow")) and mask.any():
            from . import facestrokes

            visible = surface["valid"] & surface["connected"] & ~surface["hair"]
            # Exclude sheets sharply in front of the local skin and abrupt depth steps.
            base_depth = surface["baseline"]
            visible &= ~np.isfinite(base_depth) | (
                surface["depth"] <= base_depth + surface["tolerance"]
            )
            side = key.split("_")[0]
            opening = (
                masks[side + "_white"]
                | masks[side + "_iris"]
                | masks[side + "_highlight"]
            )
            support = mask
            if key.endswith("_brow"):
                support = facestrokes.brow_support(a[..., :3], mask, visible)
            tex, paths = facestrokes.draw_part(
                key,
                a[..., :3],
                support,
                visible,
                opening,
                {**strokes, "width": 1.0},  # Apply the requested width once at the final contour.
                surface.get("groove_shift", {}).get(key),
            )
            row["strokes"] = paths
            row["source_blocked"] = int((mask & ~visible).sum())
            row["discarded"] = row["source_blocked"]
            row["discard_reasons"] = {"first_skin_or_depth": row["source_blocked"]}
            if support.any():
                plate_data = facestrokes.contour_part(
                    cam,
                    surface,
                    key,
                    a[..., :3],
                    b[..., :3],
                    support,
                    visible,
                    opening,
                    tex,
                    strokes,
                )
                if plate_data is not None:
                    geometry, colour = plate_data
                    doc.add(key, geometry, colour)
                    row["triangle_count"] = len(geometry[1])
                    n += 1
            continue
        if key.endswith("_white") or not keep.any():
            continue
        tex = a.copy()
        # Continue underlying iris pigment under a separate movable highlight.
        if key.endswith("_iris"):
            hi = masks[key.replace("_iris", "_highlight")] & surface["keep"]
            if hi.any():
                tex[..., :3] = fx.inpaint(tex[..., :3], hi, keep)
                keep = keep | hi
        if whole:
            background = None if key.endswith("_highlight") else paint
            tex, row["edge"] = edge_matte(tex[..., :3], background, keep)
        else:
            tex[..., 3] = _alpha(keep)
        box = bounds(mask)
        extent = (box[0], box[2])
        geom = (
            plate(cam, surface, key, keep, extent, REDRAW_OFFSETS)
            if whole
            else plate(cam, surface, key, keep, extent)
        )
        doc.add(key, geom, tex)
        row["quad_count"] = int(keep.sum())
        n += 1
    doc.save(out / "faceparts.glb")
    receipt.update(atlas_texels=count, plate_count=n)
    return receipt


def read_plates(path):
    doc, blob = glb._chunks(Path(path).read_bytes())
    result = {}
    for node in doc["nodes"]:
        name = node.get("name")
        if name not in NAMES or "mesh" not in node:
            continue
        prim = doc["meshes"][node["mesh"]]["primitives"][0]
        mat = doc["materials"][prim["material"]]
        if "KHR_materials_unlit" not in mat.get("extensions", {}):
            raise ValueError("exported face part lost KHR_materials_unlit")
        result[name] = (
            glb._accessor(doc, blob, prim["attributes"]["POSITION"]).astype(float),
            glb._accessor(doc, blob, prim["indices"]).reshape(-1, 3),
        )
    return result


def _depth_layers(screen, tri, mask):
    """Intersections grouped by pixel, nearest first. screen.z increases towards camera."""
    if not mask.any():
        return []
    x0, y0, x1, y1 = bounds(mask)
    w = x1 - x0
    h = y1 - y0
    xyz = screen - [x0 + 0.5, y0 + 0.5, 0]
    coord = xyz[tri]
    lo = np.ceil(coord[:, :, :2].min(1)).astype(int).clip([0, 0], [w, h])
    hi = np.floor(coord[:, :, :2].max(1)).astype(int).clip([-1, -1], [w - 1, h - 1])
    sel = np.flatnonzero(((hi - lo) >= 0).all(1))
    blocks = []
    for chunk in np.array_split(sel, max(1, len(sel) // 512)):
        if not len(chunk):
            continue
        spans = hi[chunk] - lo[chunk] + 1
        counts = spans.prod(1)
        i = np.repeat(np.arange(len(chunk)), counts)
        off = np.arange(len(i)) - np.repeat(counts.cumsum() - counts, counts)
        x = lo[chunk[i], 0] + off % spans[i, 0]
        y = lo[chunk[i], 1] + off // spans[i, 0]
        relevant = mask[y + y0, x + x0]
        i = i[relevant]
        x = x[relevant]
        y = y[relevant]
        a, b, c = coord[chunk[i]].transpose(1, 0, 2)
        dx, dy = (b - a)[:, :2].T
        ex, ey = (c - a)[:, :2].T
        det = dx * ey - dy * ex
        good = abs(det) > 1e-12
        den = np.where(good, det, 1.0)
        u = ((x - a[:, 0]) * ey - (y - a[:, 1]) * ex) / den
        v = (dx * (y - a[:, 1]) - dy * (x - a[:, 0])) / den
        good &= (u >= -1e-8) & (v >= -1e-8) & (u + v <= 1 + 1e-8)
        depth = a[:, 2] + u * (b[:, 2] - a[:, 2]) + v * (c[:, 2] - a[:, 2])
        blocks.append(
            (
                (y[good] + y0) * mask.shape[1] + x[good] + x0,
                depth[good],
                det[good] < 0,
                chunk[i[good]],
            )
        )
    return blocks


def shell_crossings(pixels, depth, enter, skin):
    """Separate head occlusion from penetration of a labelled skin shell."""
    order = np.lexsort((depth, pixels))
    hidden, first = np.unique(pixels[order], return_index=True)
    closest = order[first]
    return hidden, hidden[(enter & skin)[closest]]


def side_depths(model, exported, cam, rows):
    """Distinguish a buried plate from one merely hidden behind a nearer sheet."""
    head = glb.read_glb(model)
    p = head.positions
    tri = head.faces
    plates = read_plates(exported)
    labels = np.zeros(len(tri), bool)
    if plates:
        packed = Path(exported).with_name("skin_faces.bin").read_bytes()
        labels = np.unpackbits(np.frombuffer(packed, np.uint8))[: len(tri)].astype(bool)
    with Image.open(Path(exported).with_name("skin_ids.png")) as im:
        whites = np.array(im.convert("RGB"))
    island_file = Path(exported).with_name("skin_island_uv.npz")
    island_uv = None
    if island_file.is_file():
        with np.load(island_file) as mapping:
            selected = mapping["faces"]
            rect = mapping["rect"]
        island_uv = (cam.project(p)[:, :2] - rect[:2]) / (rect[2:] - rect[:2])
        with Image.open(Path(exported).with_name("skin_island_ids.png")) as im:
            whites = np.array(im.convert("RGB"))
    lo, hi = head.bbox
    ctr = (lo + hi) / 2
    span = max(hi - lo) * 1.1
    for label, angle in (
        ("front", None),
        ("ortho0", 0),
        ("ortho40", 40),
        ("ortho320", 320),
    ):

        def project(points):
            if angle is None:
                return cam.project(points)
            theta = np.deg2rad(angle)
            x, y, z = (points - ctr).T
            return np.column_stack(
                (
                    (x * np.cos(theta) - z * np.sin(theta)) * cam.size / span
                    + cam.size / 2,
                    -y * cam.size / span + cam.size / 2,
                    x * np.sin(theta) + z * np.cos(theta),
                )
            )

        shape = (cam.size, cam.size)
        mask = np.zeros(shape, bool)
        depths = {}
        for key, (pos, t) in plates.items():
            screen = project(pos) - [0.5, 0.5, 0]
            owner, ws = ts.raster(screen, t, shape)
            active = owner >= 0
            depths[key] = (
                np.flatnonzero(active),
                (screen[t[owner[active]], 2] * ws[active]).sum(1),
            )
            mask |= active
        head_screen = project(p)
        chunks = _depth_layers(head_screen, tri, mask)
        # What part of the painted head is immediately behind a visible iris?
        # Use the stored UV atlas from the source camera for every independent view.
        owns = np.zeros(mask.shape, np.uint8)
        if mask.any():
            face, weights = ts.raster(head_screen - [0.5, 0.5, 0], tri, shape)
            hit = (face >= 0) & mask
            nodes = tri[face[hit]]
            w = weights[hit]
            if angle is None:
                w = w * head_screen[nodes, 2]
                w = w / w.sum(1, keepdims=True)
            uv = ((head.uv if island_uv is None else island_uv)[nodes] * w[:, :, None]).sum(1)
            size = np.array(whites.shape[1::-1])
            texel = np.floor(uv * size).astype(int) % size
            vals = whites[texel[:, 1], texel[:, 0]]
            if island_uv is not None:
                vals[~selected[face[hit]]]=0
            for index, side in enumerate(("left", "right"), 1):
                owns[hit] |= (
                    np.all(vals == COLORS[side + "_white"], axis=1).astype(np.uint8)
                    * index
                )
        if chunks:
            pix, depth, enter, triangle = (
                np.concatenate(group) for group in zip(*chunks)
            )
        else:
            pix = np.empty(0, int)
            depth = np.empty(0)
            enter = np.empty(0, bool)
            triangle = np.empty(0, int)
        for key, row in rows.items():
            buried = occluded = 0
            n = 0
            if key in depths:
                idx, d = depths[key]
                n = len(idx)
                field = np.full(mask.size, np.inf)
                field[idx] = d
                in_front = depth > field[pix] + 1e-6
                # Nearest shell crossing on the camera side of the plate.
                pp = pix[in_front]
                dd = depth[in_front]
                hidden, inside = shell_crossings(
                    pp, dd, enter[in_front], labels[triangle[in_front]]
                )
                if key.endswith(("_iris", "_highlight")):
                    visible = idx[~np.isin(idx, hidden)]
                    side = 1 if key.startswith("left") else 2
                    row.setdefault("outside_opening", {})[label] = int(
                        (owns.ravel()[visible] != side).sum()
                    )
                occluded = len(hidden)
                buried = len(inside)
            row.setdefault("buried", {})[label] = (
                buried if not key.endswith("_white") else None
            )
            row.setdefault("hidden_by_head", {})[label] = (
                occluded if not key.endswith("_white") else None
            )
            row.setdefault("projected", {})[label] = (
                n if not key.endswith("_white") else None
            )


def quality(rows, other):
    """Provisional acceptance limits. Report missing visible coverage, even on an occluded face."""
    for row in rows.values():
        if not row["pixels"]:
            row["verdict"] = "unexpected" if row["render_pixels"] else "absent"
            continue
        passed = (
            row["iou"] >= 0.80
            and row["mean_rgb_error"] <= 0.06
            and not any(row["buried"].values())
        )
        row["verdict"] = "pass" if passed else "review"
    return dict(
        minimum_iou=0.80,
        maximum_rgb_error=0.06,
        maximum_buried=0,
        accepted=all(r["verdict"] in ("pass", "absent") for r in rows.values())
        and (not other or any(r["pixels"] for r in rows.values())),
    )


def assess(out, original, model, receipt, validation_fov):
    out = Path(out)
    with Image.open(original) as f:
        ref = np.array(f.convert("RGB"))
    with Image.open(out / "pixal.png") as f:
        render = np.array(f.convert("RGB"))
    with Image.open(out / "source_ids.png") as f:
        target = np.array(f)
    err = np.abs(render.astype(float) - ref) / 255
    for i, key in enumerate(NAMES, 1):
        channel = (i - 1) % 3
        if channel == 0:
            with Image.open(out / ("coverage_%d.png" % (i - 1))) as f:
                coverage = np.array(f.convert("RGB"))
        # PNGs store Standard sRGB: linear half coverage maps to 188.
        source = target == i
        pred = coverage[..., channel] >= 188
        row = receipt["parts"][key]
        row.update(
            iou=iou(source, pred),
            render_pixels=int(pred.sum()),
            mean_rgb_error=float(err[source].mean()) if source.any() else None,
        )
    side_depths(
        model, out / "faceparts.glb", Camera(len(ref), validation_fov), receipt["parts"]
    )
    receipt["quality"] = quality(receipt["parts"], receipt["other"])
    receipt["quality"]["pair_review"] = "redraw_alignment" not in receipt and bool(
        receipt["pair"]["outside_changed"]
    )
    receipt["quality"]["accepted"] &= not receipt["quality"]["pair_review"]
    receipt.update(
        validation_fov=validation_fov, renderer="Cycles CPU / Standard / unlit"
    )
    sheet = Image.new("RGB", (2 * len(ref), len(ref)))
    sheet.paste(Image.fromarray(ref))
    sheet.paste(Image.fromarray(render), (len(ref), 0))
    sheet.save(out / "compare.png")
    mask = (target > 0) & (target <= 10)
    if mask.any():
        x0, y0, x1, y1 = bounds(mask)
        crop = (
            max(0, x0 - 6),
            max(0, y0 - 6),
            min(len(ref), x1 + 6),
            min(len(ref), y1 + 6),
        )
        w = crop[2] - crop[0]
        h = crop[3] - crop[1]
        zoom = Image.new("RGB", (2 * w, h))
        zoom.paste(Image.fromarray(ref).crop(crop))
        zoom.paste(Image.fromarray(render).crop(crop), (w, 0))
        zoom.resize((4 * w, 2 * h), Image.Resampling.NEAREST).save(out / "eyes.png")
    ledger.write_json(out / "parts.json", receipt)
    return receipt


def read_backprojected_head(head, slot):
    """Read the CPU backprojector's opaque emission-only glTF as equivalent unlit albedo."""
    doc, _ = glb._chunks(Path(head).read_bytes())
    if not any("emissiveTexture" in mat for mat in doc["materials"]):
        return head
    writer = _Output(head)
    for mat in writer.doc["materials"]:
        pbr = mat["pbrMetallicRoughness"]
        if (
            "baseColorTexture" in pbr
            or not np.allclose(pbr.get("baseColorFactor", [1] * 4), [0, 0, 0, 1])
            or not np.allclose(mat.get("emissiveFactor", [0] * 3), 1)
            or mat.get("extensions")
            or "emissiveTexture" not in mat
        ):
            raise ValueError("Cannot flatten a mixed emissive/PBR head")
        pbr.pop("baseColorFactor")
        pbr["baseColorTexture"] = mat.pop("emissiveTexture")
        mat.pop("emissiveFactor")
        mat["extensions"] = {"KHR_materials_unlit": {}}
    # Backprojection stores bake weights in vertex colours. glTF emission
    # ignores COLOR_0; an unlit base colour would instead multiply by it.
    for mesh in writer.doc["meshes"]:
        for prim in mesh["primitives"]:
            prim["attributes"].pop("COLOR_0", None)
    out = slot / "backprojected_albedo.glb"
    writer.save(out)
    return out


def stage(job):
    original = job.asset(job.options.get("original", "cut_original"))
    faceless = job.asset(job.options.get("faceless", "cut_faceless"))
    head = job.asset(job.options.get("model", "head"))
    fov = float(job.options.get("fov", DEFAULT_FOV))
    validation = float(job.data.get("chain", {}).get("pixal_fov", DEFAULT_FOV))
    whole = job.data.get("chain", {}).get("faceparts_input") == "whole_redraw"
    if whole:
        head = read_backprojected_head(head, job.slot)
    variant = job.options.get("socket", job.data.get("chain", {}).get("socket"))
    strokes = job.options.get("strokes", job.data.get("chain", {}).get("strokes"))
    # 12-06 저녁 대표 「피부 보정 기본으로 켜라」: 원본 · 민얼굴이 같은 틀(whole)이면 기본 켬.
    # 기본으로 켠 것이 근거 부족으로 못 하면 보정 없이 계속 가고 까닭을 영수증에 남긴다(일부러 켠 것은 지금처럼 멈춤).
    explicit = job.options.get("skin_repair", job.data.get("chain", {}).get("skin_repair"))
    repair = whole if explicit is None else bool(explicit)
    if repair and not whole:
        raise ValueError("피부 보정은 같은 틀의 원본과 민얼굴이 필요하다")
    if strokes is not None and variant is None:
        variant = {"route": "align", "depth": 0, "lighting": "unlit"}
    if variant is not None:
        from . import facesocket

        with Image.open(original) as image:
            cam = Camera(image.width, fov)
        head, edits = facesocket.prepare(
            head,
            original,
            faceless,
            cam,
            job.slot,
            variant["route"],
            variant["depth"],
            variant["lighting"],
        )
        def run(flag):
            return build(
                original,
                faceless,
                head,
                job.slot,
                fov,
                whole=True,
                align_groove=edits["route"] == "align",
                strokes=strokes,
                repair_skin=flag,
                coverage_model=job.slot / "socket_unlit.glb"
                if edits["lighting"] == "toon"
                else None,
            )

    else:

        def run(flag):
            return build(original, faceless, head, job.slot, fov, whole=whole, repair_skin=flag)

    try:
        receipt = run(repair)
    except ValueError as exc:
        if explicit is not None or not repair:
            raise
        receipt = run(False)
        receipt["skin_repair_skipped"] = str(exc)
    if variant is not None:
        receipt["socket"] = edits
    if receipt["plate_count"] == 0 or (
        whole
        and not all(
            receipt["parts"][side + "_" + kind]["pixels"]
            for side in ("left", "right")
            for kind in ("white", "iris")
        )
    ):
        raise FaceEvidenceError(
            "얼굴 부품 근거 부족 · 같은 틀의 정면 원본과 민얼굴에서 좌우 흰자·홍채가 모두 지워진 쌍을 넣어 주세요."
        )
    finish = job.options.get(
        "face_finish", job.data.get("chain", {}).get("face_finish", True)
    )
    normals = job.options.get(
        "face_normals", job.data.get("chain", {}).get("face_normals")
    )
    if finish or normals:
        from . import facefinish

        model = job.slot / "faceparts.glb"
        receipt["face_finish"] = facefinish.apply(
            model, model, reference=faceless, face_normals=bool(normals), iris_finish=bool(finish)
        )
    from . import faceaudit

    model = job.slot / "faceparts.glb"
    if model.is_file():
        evidence = job.slot / "skin_regions.npz"
        audit = faceaudit.process(model, original, faceless, evidence, validation)
        receipt["angular_audit"] = audit
        turn = job.options.get(
            "turntable", job.data.get("chain", {}).get("turntable", False)
        )
        export = faceaudit.Model(model)
        reference = faceaudit.Reference(
            original, faceless, evidence, export, validation
        )
        nearest = faceaudit.contact_file(
            export, reference, job.slot / "turntable_contacts.npz"
        )
        distance = job.host(
            "turntable",
            input=model,
            output=job.slot / "turntable",
            contacts=nearest,
            frames=faceaudit.frame_manifest(reference) if turn else [],
        )
        audit["closest_skin"] = distance["closest_skin"]
        audit["beauty_frames"] = distance.get("frames", 0)
        if turn:
            audit["beauty_manifest"] = [
                {**frame, "file": "turntable/" + frame["name"] + ".png"}
                for frame in faceaudit.frame_manifest(reference)
            ]
            for frame in (job.slot / "turntable").glob("*.png"):
                with Image.open(frame) as image:
                    pixels = np.asarray(image).copy()
                Image.fromarray(pixels).save(frame)
        ledger.write_json(job.slot / "angular_audit.json", audit)
    with Image.open(job.slot / "skin_ids.png") as image:
        atlas = np.array(image.convert("RGB"))
    for i, key in enumerate(NAMES):
        if key.endswith("_white"):
            diag = np.zeros_like(atlas)
            diag[..., i % 3] = np.all(atlas == COLORS[key], axis=2) * 255
            Image.fromarray(diag).save(
                job.slot / ("skin_coverage_%d.png" % (i - i % 3))
            )
    job.host(
        "faceparts",
        input=job.slot / "faceparts.glb",
        output=job.slot,
        size=receipt["size"],
        reference_fov=validation,
        colors=COLORS,
    )
    if variant is not None:
        # Blender adds the wall clock and elapsed time to PNG text chunks.
        for path in job.slot.glob("*.png"):
            with Image.open(path) as im:
                pixels = np.array(im)
            Image.fromarray(pixels).save(path)
        receipt["socket"].update(
            facesocket.measure(job.slot, original, head, Camera(cam.size, validation))
        )
    return assess(job.slot, original, head, receipt, validation)
