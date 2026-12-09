# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0
"""Deterministic GLB inspection and local finishing of an assembled face."""

import io
from pathlib import Path
from shutil import copyfile

import cv2
import numpy as np
from PIL import Image

from . import faceparts as fp


def level_strip(image, xy, columns, boundary):
    """Flatten a single-valued border by shearing rows. x stays in source texels."""
    shift = boundary - np.median(boundary)
    height, width = image.shape[:2]
    border = int(np.ceil(np.abs(shift).max())) + 1
    y, x = np.mgrid[: height + 2 * border, :width].astype(np.float32)
    sample_y = y - border + np.interp(x, columns, shift).astype(np.float32)
    strip = cv2.remap(
        image, x, sample_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    uv = xy.copy()
    uv[:, 1] += border - np.interp(xy[:, 0] - 0.5, columns, shift)
    slope = np.max(abs(np.diff(shift) / np.diff(columns)))
    # The shear has determinant 1. Squared largest singular value equals its condition number.
    ratio = ((np.sqrt(slope * slope + 4) + slope) / 2) ** 2
    return uv / [width, len(strip)], strip, float(ratio)


def lower_contour(mask):
    """Trace the lower rim from column-centre samples, leaving the upper silhouette alone."""
    cols = np.flatnonzero(mask.any(axis=0))
    if len(cols) < 12 or not np.all(np.diff(cols) == 1):
        return None
    y = np.arange(len(mask))[:, None]
    bottom = np.max(np.where(mask[:, cols], y + 1, 0), axis=0).astype(float)
    sigma = max(1.15, len(cols) * 0.042)
    smooth = cv2.GaussianBlur(bottom[None, :], (0, 0), sigma)[0]
    smooth = bottom + np.clip(smooth - bottom, -1.3, 1.3)
    field = np.where(mask, 1.0, -1.0)
    # Adjust only near the lower border, protecting upper openings and islands.
    local = smooth - y - 0.5
    existing = bottom - y - 0.5
    field[:, cols] = np.where(abs(existing) <= 1.5, local, field[:, cols])
    return field, cols, smooth


def ellipsoid_normals(positions, original, centre, radii, weights):
    """Blend towards the gradient of an ellipsoid in the GLB coordinate frame."""
    weights = np.asarray(weights)
    target = (positions - centre) / np.square(radii)
    target /= np.maximum(np.linalg.norm(target, axis=1, keepdims=True), 1e-10)
    unit = original * (1 - weights[:, None]) + target * weights[:, None]
    lengths = np.linalg.norm(unit, axis=1, keepdims=True)
    return np.where(
        (weights[:, None] > 0) & (lengths > 1e-10),
        unit / np.maximum(lengths, 1e-10),
        original,
    )


def density(positions, uv, triangles, texture_size):
    """Area-weighted texel density. GLB coordinates refer to metres."""
    xyz = positions[triangles]
    tex = (uv * texture_size)[triangles]
    e, f = xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]
    p, q = tex[:, 1] - tex[:, 0], tex[:, 2] - tex[:, 0]
    world = np.linalg.norm(np.cross(e, f), axis=1) * 0.5
    image = abs(p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]) * 0.5
    usable = (world > 1e-14) & (image > 1e-10)
    w, t = world[usable], image[usable]
    values = np.sqrt(t / w)
    return dict(
        triangles=int(usable.sum()),
        degenerate=int((~usable).sum()),
        area_m2=float(w.sum()),
        area_weighted_px_per_m=float(np.average(values, weights=w)) if len(w) else None,
        p10_p50_p90=np.quantile(values, [0.1, 0.5, 0.9]).tolist() if len(w) else None,
    )


def _rim_error(pos, triangles, window):
    """Render the geometry in a common fourfold orthographic crop."""
    origin, scale, shape, columns = window
    screen = np.column_stack((pos[:, 0] - origin[0], origin[1] - pos[:, 1], pos[:, 2]))
    screen[:, :2] = screen[:, :2] * scale - 0.5
    owner, _ = fp.ts.raster(screen, triangles, shape)
    selected = owner[:, columns] >= 0
    edge = np.where(selected, np.arange(shape[0])[:, None], -1).max(0).astype(float)
    if np.any(edge < 0):
        return None
    smooth = cv2.GaussianBlur(edge[None, :], (0, 0), 4)[0]
    residual = (edge - smooth) / np.sqrt(1 + np.gradient(smooth) ** 2)
    return (
        float(np.sqrt(np.mean(residual[10:-10] ** 2))) if len(residual) > 24 else None
    )


def lower_rms(mask):
    """RMS normal distance to a smoothed curve on the central 40% of a rendered lower rim."""
    cols = np.flatnonzero(mask.any(axis=0))
    cols = cols[round(len(cols) * 0.30) : round(len(cols) * 0.70)]
    if len(cols) <= 24:
        return None
    y = np.arange(len(mask))[:, None]
    edge = np.where(mask[:, cols], y, -1).max(axis=0).astype(float)
    smooth = cv2.GaussianBlur(edge[None, :], (0, 0), 4)[0]
    delta = (edge - smooth) / np.sqrt(1 + np.gradient(smooth) ** 2)
    return float(np.sqrt(np.mean(delta[12:-12] ** 2)))


def _close_mask(pos, faces, camera):
    centre, scale = camera
    screen = np.column_stack(
        (
            (pos[:, 0] - centre[0]) * scale + 639.5,
            (centre[1] - pos[:, 1]) * scale + 229.5,
            pos[:, 2],
        )
    )
    x, y = np.floor(screen[:, :2].min(axis=0)).astype(int) - 1
    w, h = np.ceil(screen[:, :2].max(axis=0)).astype(int) - [x, y] + 2
    owner, _ = fp.ts.raster(screen - [x, y, 0], faces, (h, w))
    return owner >= 0


def _rim_band(main, cols):
    y = np.arange(len(main))[:, None]
    # A narrower central arc may be visible between two occlusions.
    for margin in (0.19, 0.24, 0.30):
        start = cols[round(len(cols) * margin)]
        end = cols[round(len(cols) * (1 - margin))]
        selected = main[:, start:end]
        bottom = np.max(np.where(selected, y + 1, 0), axis=0)
        rows = np.flatnonzero(selected.all(axis=1) & (y[:, 0] < bottom.min() - 1))
        if not len(rows):
            continue
        join = int(rows[-1])
        holes = int(((y >= join) & (y < bottom) & ~selected).sum())
        if holes <= main.sum() * 0.015:
            return start, end, join, bottom, holes
    return None


def iris_candidate(pos, faces, uv, rgba, *, camera=None):
    """Replace just the lower band of a projected grid with a continuous curved band."""
    tex_size = np.array(rgba.shape[1::-1])
    xy = uv * tex_size
    rounded = np.rint(xy).astype(int)
    if np.max(abs(xy - rounded)) > 0.002:
        return None, {"reason": "already_continuous_or_non_grid"}
    if np.any(np.ptp(rounded[faces], axis=1) != 1):
        return None, {"reason": "non_pixel_carrier"}
    lower = rounded.min(axis=0) - 3
    upper = rounded.max(axis=0) + 3
    x0, y0 = lower
    x1, y1 = upper
    if min(lower) < 0 or np.any(upper > tex_size):
        return None, {"reason": "atlas_border"}
    grid = rounded - lower
    cells = grid[faces].min(axis=1)
    width, height = upper - lower
    mask = np.zeros((height, width), bool)
    mask[cells[:, 1], cells[:, 0]] = True
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    if count < 2:
        return None, {"reason": "empty_carrier"}
    main = labels == (1 + np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    contour = lower_contour(main)
    if contour is None:
        return None, {"reason": "no_single_lower_rim"}
    _, cols, smooth = contour
    band = _rim_band(main, cols)
    if band is None:
        return None, {"reason": "fragmented_or_occluded_rim"}
    l, r, join, bottom, holes = band
    section = np.arange(l, r)
    sample_x = np.arange(2 * l, 2 * r + 1, dtype=float) / 2
    sample_y = np.interp(sample_x, cols + 0.5, smooth)
    sample_y[0], sample_y[-1] = bottom[0], bottom[-1]
    sample_y = np.maximum(sample_y, join + 0.5)
    # Every triangle is within a source column. Keeping the shear affine in
    # that column prevents an interior half-column knot folding narrow faces.
    sample_y[1::2] = (sample_y[:-1:2] + sample_y[2::2]) * 0.5
    if np.max(abs(sample_y[1:-1:2] - bottom)) > 2.25:
        return None, {"reason": "insufficient_contour_evidence"}
    if (
        abs(np.trapezoid(sample_y - join, sample_x) - mask[join:, section].sum())
        > mask.sum() * 0.02
    ):
        return None, {"reason": "coverage_change"}
    # Bilinear interpolation of the original carrier. Extend only to the new
    # edge from the nearest measured corner when the smooth contour steps out.
    yy, xx = np.indices((height + 1, width + 1))
    uv_points = np.stack((xx, yy), axis=-1)
    values = np.full((height + 1, width + 1, 3), np.nan, dtype=float)
    values[grid[:, 1], grid[:, 0]] = pos
    missing = np.isnan(values[..., 0])
    valid_ids = np.flatnonzero(~missing)
    _, labels = cv2.distanceTransformWithLabels(
        missing.astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )
    donors = np.empty(labels.max() + 1, dtype=int)
    donors[labels.ravel()[valid_ids]] = valid_ids
    donor_xy = uv_points.reshape(-1, 2)[donors[labels]]
    nearest = values[donor_xy[..., 1], donor_xy[..., 0]]
    secure = missing & (yy > donor_xy[..., 1]) & (donor_xy[..., 1] > 0)
    iy, ix = donor_xy[secure][:, ::-1].T
    nearest[secure] += (
        values[iy, ix]
        - np.where(np.isfinite(values[iy - 1, ix]), values[iy - 1, ix], values[iy, ix])
    ) * (yy[secure] - iy)[:, None]
    # All columns on the join retain the original grid vertices. A fan in each
    # half-cell covers the new strip without triangles crossing the old seam.
    xy_top = np.column_stack((np.arange(l, r + 1), np.full(r - l + 1, join)))
    xy_bottom = np.column_stack((sample_x, sample_y))
    old_upper = (cells[:, 0] < l) | (cells[:, 0] >= r) | (cells[:, 1] < join)
    i = np.arange(r - l)
    # Limit strip triangles to roughly one original grid row so curved carrier
    # depth remains faithful at oblique views.
    bands = max(2, round(float(np.median(sample_y - join))))
    inner = [xy_top]
    for j in range(1, bands):
        bottom_even = xy_bottom[::2]
        inner.append(xy_top + (bottom_even - xy_top) * j / bands)
    coords = np.concatenate((*inner, xy_bottom)).astype(np.float32)
    pos_tail = np.column_stack(
        [
            cv2.remap(
                nearest[..., k].astype(np.float32),
                coords[:, 0:1],
                coords[:, 1:2],
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            ).ravel()
            for k in range(3)
        ]
    )
    row = r - l + 1
    rows = np.arange(bands - 1)[:, None] * row + i
    retopo = [
        np.stack((rows, rows + row, rows + 1), axis=-1).reshape(-1, 3),
        np.stack((rows + 1, rows + row, rows + row + 1), axis=-1).reshape(-1, 3),
    ]
    top = (bands - 1) * row + i
    a = bands * row + 2 * i
    retopo.extend(
        (
            np.stack((top, a, a + 1), 1),
            np.stack((top, a + 1, top + 1), 1),
            np.stack((top + 1, a + 1, a + 2), 1),
        )
    )
    candidate = np.concatenate((pos, pos_tail))
    tri = np.concatenate((faces[old_upper], np.concatenate(retopo) + len(pos)))
    render_scale = 72 / max(1e-9, np.ptp(pos[:, 0]))
    lo, hi = pos.min(axis=0), pos.max(axis=0)
    zoom = 4 * render_scale
    margin = 4 / zoom
    window = (
        [lo[0] - margin, hi[1] + margin],
        zoom,
        (round(np.ptp(pos[:, 1]) * zoom) + 10, 300),
        np.arange(round(288 * 0.30) + 4, round(288 * 0.70) + 4),
    )
    before, after = _rim_error(pos, faces, window), _rim_error(candidate, tri, window)
    detail = {
        "rms": [before, after],
        "triangles": [len(faces), len(tri)],
        "small_holes": holes,
    }
    if before is None or after is None or after >= before - 0.025:
        return None, dict(detail, reason="lower_rim_did_not_improve")
    if camera is not None:
        original_rim = lower_rms(_close_mask(pos, faces, camera))
        revised_rim = lower_rms(_close_mask(candidate, tri, camera))
        detail["overview_rms"] = [original_rim, revised_rim]
        if original_rim is None or revised_rim is None or revised_rim >= original_rim:
            return None, dict(detail, reason="overview_rim_did_not_improve")
    local_uv = np.concatenate((grid, coords)).astype(float)
    pixels = rgba[y0:y1, x0:x1].copy()
    # Old half-alpha coverage is carried in geometry here. Pad pigment from
    # the nearest observed ink to avoid transparent black at the new edge.
    _, source = cv2.distanceTransformWithLabels(
        (~mask).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )
    lut = np.zeros((source.max() + 1, 3), np.uint8)
    lut[source[mask]] = pixels[mask, :3]
    pixels[~mask, :3] = lut[source[~mask]]
    # Keep the original opacity where the silhouette was left alone.
    moved_rows, moved_columns = np.indices(mask.shape)
    repaint = (moved_columns >= l - 1) & (moved_columns <= r) & (moved_rows >= join - 1)
    pixels[repaint, 3] = 255
    # Only flatten the useful lower trace. Clamp its end slopes to protect UVs.
    stripe_x = sample_x - 0.5
    mapped, strip, distortion = level_strip(pixels, local_uv, stripe_x, sample_y)
    source_tri = local_uv[tri]
    dest_tri = (mapped * strip.shape[1::-1])[tri]
    source_dirs = source_tri[:, 1:] - source_tri[:, :1]
    dest_dirs = dest_tri[:, 1:] - dest_tri[:, :1]
    if np.any(np.abs(np.linalg.det(source_dirs)) < 1e-8):
        return None, dict(detail, reason="degenerate_source_uv")
    jacobians = np.linalg.solve(source_dirs, dest_dirs)
    singular = np.linalg.svd(jacobians, compute_uv=False)
    folds = int((np.linalg.det(jacobians) <= 0).sum())
    low, high = float(singular.min()), float(singular.max())
    detail["uv_max_to_min_stretch"] = high / max(low, 1e-10)
    detail["uv_stretch_min_max"] = [low, high]
    detail["uv_folded_triangles"] = folds
    if folds or max(distortion, detail["uv_max_to_min_stretch"]) > 4.0:
        return None, dict(detail, reason="uv_stretch")
    return (candidate, tri, mapped, strip), detail


def rim_profile(mask, hidden=None):
    """Measure the connected exterior by arc length, with local occlusions excluded."""
    contours, _ = cv2.findContours(
        mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
    )
    if not contours:
        return dict(rms=None, excluded_fraction=0.0, samples=0)
    border = max(contours, key=cv2.contourArea)[:, 0].astype(float)
    loop = np.vstack((border, border[:1]))
    arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(loop, axis=0), axis=1))]
    if arc[-1] < 24:
        return dict(rms=None, excluded_fraction=0.0, samples=0)
    steps = np.arange(round(arc[-1])) * arc[-1] / round(arc[-1])
    profile = np.column_stack([np.interp(steps, arc, loop[:, ax]) for ax in (0, 1)])
    pad = 14
    curve = cv2.GaussianBlur(
        np.pad(profile, ((pad, pad), (0, 0)), mode="wrap"), (1, 0), sigmaX=0, sigmaY=4
    )[pad:-pad]
    tangent = np.roll(curve, -1, axis=0) - np.roll(curve, 1, axis=0)
    normal = tangent[:, ::-1] * [-1, 1]
    residual = ((profile - curve) * normal).sum(1) / np.maximum(
        0.001, np.linalg.norm(normal, axis=1)
    )
    sample = np.rint(profile).astype(int)
    visible = (
        np.ones(len(profile), bool)
        if hidden is None
        else ~hidden[sample[:, 1], sample[:, 0]]
    )
    cx, cy = (profile.min(0) + profile.max(0)) * 0.5
    dx, dy = ((profile - [cx, cy]) / np.maximum(1, np.ptp(profile, axis=0))).T

    def rms(use):
        return float(np.sqrt(np.mean(residual[use] ** 2))) if use.any() else None

    return dict(
        rms=rms(visible),
        sides_rms=rms(visible & (abs(dx) >= abs(dy))),
        upper_rms=rms(visible & (dy < -abs(dx))),
        lower_rms=rms(visible & (dy > abs(dx))),
        excluded_fraction=float(1 - visible.mean()),
        samples=int(visible.sum()),
    )


def eye_camera(positions):
    points = np.concatenate(positions)
    center = (points.min(axis=0) + points.max(axis=0)) * 0.5
    width = np.ptp(points[:, 0]) * 1.48
    center[1] += width * 0.043
    return center, 1280 / width


def iris_view(pos, triangles, uv, texture, camera, blockers=(), *, scale=1, frame=None):
    """CPU raster in the calibrated orthographic close-up, with first-surface depth."""
    center, zoom = camera

    def project(p):
        xy = (p[:, :2] - center[:2]) * [zoom, -zoom] + [640, 230]
        return np.column_stack((xy * scale, p[:, 2]))

    points = project(pos)
    if frame is None:
        lo = np.floor(points[:, :2].min(0)).astype(int) - max(8, 4 * scale)
        hi = np.ceil(points[:, :2].max(0)).astype(int) + max(8, 4 * scale)
        frame = (lo, tuple((hi - lo)[::-1]))
    lo, shape = frame
    origin = np.r_[lo + 0.5, 0.0]
    owner, weights = fp.ts.raster(points - origin, triangles, shape)
    inside = owner >= 0
    faces = triangles[owner[inside]]
    rgba = np.zeros(shape, bool)
    pixel = (uv[faces] * weights[inside, :, None]).sum(1) * texture.shape[1::-1] - 0.5
    cell = np.floor(pixel).astype(int)
    u, v = (pixel - cell).T
    x, y = cell.T
    h, w = texture.shape[:2]
    opacity = sum(
        texture[(y + j).clip(0, h - 1), (x + i).clip(0, w - 1), 3] * weight
        for i, j, weight in (
            (0, 0, (1 - u) * (1 - v)),
            (1, 0, u * (1 - v)),
            (0, 1, (1 - u) * v),
            (1, 1, u * v),
        )
    )
    rgba[inside] = opacity >= 128
    hidden = np.zeros(shape, bool)
    if blockers:
        depth = (pos[faces, 2] * weights[inside]).sum(1)
        for v, faces in blockers:
            owner2, bary = fp.ts.raster(project(v) - origin, faces, shape)
            selected = owner2[inside]
            competing = (v[faces[selected.clip(0)], 2] * bary[inside]).sum(1)
            hidden[inside] |= (selected >= 0) & (competing > depth + 1.0e-5)
    return rgba, inside, hidden, points[:, :2] - lo - 0.5, frame


def refine_perimeter(pos, faces, uv, rgba, camera, blockers=()):
    """Move only the exterior carrier vertices toward a subpixel contour."""
    _, inside, hidden, xy, frame = iris_view(
        pos, faces, uv, rgba, camera, blockers, scale=2
    )
    _, inverse = np.unique(np.round(pos, 7), axis=0, return_inverse=True)
    weld = inverse[faces]
    edges = np.sort(
        np.concatenate((weld[:, [0, 1]], weld[:, [1, 2]], weld[:, [2, 0]])), axis=1
    )
    edges, counts = np.unique(edges, axis=0, return_counts=True)
    boundary = np.isin(inverse, np.unique(edges[counts == 1]))

    def signed(mask):
        def d(m):
            return (
                cv2.distanceTransform(
                    m.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
                )
                - 0.5
            )

        return np.where(mask, d(mask), -d(~mask))

    sdf = signed(inside)
    smooth = cv2.GaussianBlur(sdf, (0, 0), 2.5)
    dy, dx = np.gradient(smooth)

    def value(img):
        return cv2.remap(
            img.astype(np.float32),
            xy[:, 0:1].astype(np.float32),
            xy[:, 1:2].astype(np.float32),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        ).ravel()

    grad = np.column_stack((value(dx), value(dy)))
    lift = (
        -(value(smooth)[:, None] / np.maximum(0.2, (grad**2).sum(1, keepdims=True)))
        * grad
    )
    lift = np.clip(lift, -2.1, 2.1)
    centre = (xy.min(0) + xy.max(0)) * 0.5
    # W14 can already improve the central lower arc. Preserve it independently.
    safe = (abs(xy[:, 0] - centre[0]) > 0.24 * np.ptp(xy[:, 0])) | (
        xy[:, 1] < centre[1]
    )
    safe &= boundary & (abs(value(sdf)) < 2.8)
    safe &= value(cv2.dilate(hidden.astype(np.uint8), np.ones((3, 3), np.uint8))) < 0.20
    lift[~safe] = 0
    base = iris_view(pos, faces, uv, rgba, camera, blockers)
    start = rim_profile(base[0], base[2])
    lower = lower_rms(base[1])
    alpha_lower = lower_rms(base[0])
    audit = dict(before=start, after=start, lower=[lower, lower], moved=0)
    if start["rms"] is None or lower is None or alpha_lower is None:
        return None, audit
    tri = xy[faces]
    area = np.linalg.det(tri[:, 1:] - tri[:, :1])
    for factor in (1.0, 0.75, 0.5):
        move = factor * lift
        for _ in range(3):
            projected = (xy + move)[faces]
            new_area = np.linalg.det(projected[:, 1:] - projected[:, :1])
            wrong = (area * new_area <= 0) & (abs(area) > 1.0e-5)
            if not wrong.any():
                break
            # Cut back only vertices of folded triangles.
            move[np.unique(faces[wrong])] *= 0.24
        else:
            continue
        xyz = pos.copy()
        xyz[:, :2] += move / (2 * camera[1]) * [1, -1]
        now, geom, hidden, _, _ = iris_view(
            xyz, faces, uv, rgba, camera, blockers, frame=base[-1]
        )
        measured = rim_profile(now, hidden)
        new_lower = lower_rms(geom)
        new_alpha_lower = lower_rms(now)
        if (
            measured["rms"] is None
            or new_lower is None
            or new_alpha_lower is None
            or measured["sides_rms"] is None
        ):
            continue
        if (
            measured["rms"] >= start["rms"] - 0.004
            or new_lower > lower + 0.0005
            or new_alpha_lower > alpha_lower + 0.0005
            or measured["sides_rms"] > (start["sides_rms"] or 0)
            or abs(int(now.sum()) - int(base[0].sum())) > base[0].sum() * 0.016
            or abs(measured["excluded_fraction"] - start["excluded_fraction"]) > 0.025
        ):
            continue
        return xyz, dict(
            before=start,
            after=measured,
            lower=[lower, new_lower],
            moved=int(np.count_nonzero(np.any(move, axis=1))),
        )
    return None, audit


def _image(doc, pixels):
    tag = doc["materials"][pixels["material"]]["pbrMetallicRoughness"][
        "baseColorTexture"
    ]
    tex = doc["textures"][tag["index"]]
    return doc["images"][
        tex.get(
            "source",
            tex.get("extensions", {}).get("EXT_texture_webp", {}).get("source"),
        )
    ]


def _read_texture(writer, prim):
    view = writer.doc["bufferViews"][_image(writer.doc, prim)["bufferView"]]
    start = view.get("byteOffset", 0)
    with Image.open(
        io.BytesIO(writer.binary[start : start + view["byteLength"]])
    ) as image:
        return np.array(image.convert("RGBA"))


def _geometry(writer, prim):
    attrs = prim["attributes"]

    def get(index):
        return fp.glb._accessor(writer.doc, writer.binary, index).copy()

    return (
        get(attrs["POSITION"]),
        get(prim["indices"]).reshape(-1, 3),
        get(attrs["TEXCOORD_0"]),
    )


def _normals(writer, head, face, reference, enabled):
    """Restrict the normal blend to first-hit front skin in the inferred face oval."""
    pos, base_tri, _ = _geometry(writer, head)
    _, face_tri, _ = _geometry(writer, face)

    def get(index):
        return fp.glb._accessor(writer.doc, writer.binary, index)

    normals = get(head["attributes"]["NORMAL"]).copy()
    support = pos[np.unique(face_tri)]
    cam = fp.Camera(reference.shape[0])
    screen = cam.project(pos)
    hair, skin = fp._connected_hair(reference[..., :3], reference[..., 3] > 127)
    source = cam.project(support)[:, :2]
    eye_xy = (
        np.quantile(source, 0.07, axis=0) + np.quantile(source, 0.93, axis=0)
    ) * 0.5
    width = np.ptp(np.quantile(source[:, 0], [0.04, 0.96]))
    xy = np.floor(screen[:, :2]).astype(int).clip(0, cam.size - 1)
    face_bottom = np.flatnonzero(skin[:, int(eye_xy[0])]).max(
        initial=round(eye_xy[1] + width * 0.55)
    )
    span_y = np.clip(face_bottom - eye_xy[1], width * 0.44, width * 0.66)
    centre = eye_xy + [0, span_y * 0.25]
    radius = np.array([width * 0.58, span_y * 0.83])
    owner, _ = fp.ts.raster(
        screen - [0.5, 0.5, 0],
        np.concatenate((base_tri, face_tri)),
        (cam.size, cam.size),
    )
    on_face = (
        (owner >= 0)
        & ~hair
        & (
            (
                np.square(
                    (
                        np.stack(
                            np.meshgrid(np.arange(cam.size), np.arange(cam.size)),
                            axis=-1,
                        )
                        - centre
                    )
                    / radius
                )
            ).sum(2)
            < 1
        )
    )
    on_face &= skin | (owner >= len(base_tri))
    picked = np.unique(owner[on_face])
    all_tri = np.concatenate((base_tri, face_tri))
    vertices = np.unique(all_tri[picked])
    weight = np.zeros(len(pos))
    radial = np.linalg.norm((screen[vertices, :2] - centre) / radius, axis=1)
    window = np.clip((1 - radial) / 0.23, 0, 1)
    window *= np.clip((normals[vertices, 2] - 0.05) / 0.44, 0, 1)
    window[hair[xy[vertices, 1], xy[vertices, 0]]] = 0
    weight[vertices] = window
    # Do not change a stance or orientation: the eye region anchors the oval,
    # and the gradient points towards the camera on the measured front.
    eye_z = np.quantile(support[:, 2], 0.74)
    axes = np.array([width * 0.62, span_y * 0.94, width * 0.61]) / cam.size
    anchor = cam.at_depth(np.array([centre]), np.array([eye_z]))[0]
    anchor[2] -= axes[2]
    altered = ellipsoid_normals(pos, normals, anchor, axes, weight)
    active = weight > 0
    if enabled and active.any():
        accessor = writer.accessor(altered, "VEC3", "<f4", 5126)
        for prim in (head, face):
            prim["attributes"]["NORMAL"] = accessor
    return dict(
        enabled=enabled,
        vertices=int(active.sum()) if enabled else 0,
        mode="front skin oval",
        ellipsoid_axes_m=axes.tolist(),
    ), picked[picked < len(base_tri)]


def apply(
    source,
    target,
    *,
    reference=None,
    face_normals=False,
    perimeter=True,
    iris_finish=True,
):
    """Finish an existing face GLB; emit density and a receipt even when every candidate is kept."""
    writer = fp._Output(source)
    doc = writer.doc
    results = {}
    density_rows = {}
    dirty = False
    prims = [
        (doc["materials"][p["material"]].get("name", mesh.get("name", "mesh")), p)
        for mesh in doc["meshes"]
        for p in mesh["primitives"]
    ]
    rims = [
        _geometry(writer, p)[0]
        for name, p in prims
        if name.endswith("_iris") and "TEXCOORD_0" in p["attributes"]
    ]
    camera = (
        eye_camera(rims)
        if len(rims) == 2 and np.ptp(np.concatenate(rims)[:, 0]) > 0
        else None
    )
    receiving = {}
    if iris_finish and perimeter and camera is not None:
        for label, prim in prims:
            if label in ("Material_0", "Skin_eye_uv", "left_line", "right_line"):
                xyz, indices, _ = _geometry(writer, prim)
                receiving[label] = (xyz, indices)
    for name, prim in prims:
        if "TEXCOORD_0" not in prim["attributes"]:
            continue
        pos, tri, uv = _geometry(writer, prim)
        pixels = _read_texture(writer, prim)
        row = density(pos, uv, tri, pixels.shape[1::-1])
        density_rows[name] = {"before": row, "after": row}
        if (
            iris_finish
            and name.endswith("_iris")
            and set(prim["attributes"]) == {"POSITION", "TEXCOORD_0"}
            and "targets" not in prim
        ):
            proposal, audit = iris_candidate(pos, tri, uv, pixels, camera=camera)
            results[name] = dict(audit, applied=proposal is not None)
            xyz, faces, coords, strip = (
                proposal if proposal is not None else (pos, tri, uv, pixels)
            )
            if perimeter and camera is not None:
                side = name.split("_")[0]
                occluders = [
                    value
                    for label, value in receiving.items()
                    if not label.endswith("_line") or label.startswith(side)
                ]
                changed, ring = refine_perimeter(
                    xyz, faces, coords, strip, camera, occluders
                )
                results[name]["perimeter"] = ring
                if changed is not None:
                    xyz = changed
            if proposal is None and xyz is pos:
                continue
            prim["attributes"]["POSITION"] = writer.accessor(xyz, "VEC3", "<f4", 5126)
            prim["attributes"]["TEXCOORD_0"] = writer.accessor(
                coords, "VEC2", "<f4", 5126
            )
            prim["indices"] = writer.accessor(faces.ravel(), "SCALAR", "<u4", 5125)
            doc["images"].append(
                dict(
                    bufferView=writer.view(fp._png(strip)),
                    mimeType="image/png",
                    name=name + "_strip",
                )
            )
            doc["textures"].append(
                dict(source=len(doc["images"]) - 1, sampler=writer.sampler)
            )
            doc["materials"][prim["material"]]["pbrMetallicRoughness"][
                "baseColorTexture"
            ] = dict(index=len(doc["textures"]) - 1)
            density_rows[name]["after"] = density(
                xyz, coords, faces, strip.shape[1::-1]
            )
            dirty = True
    head = doc["meshes"][0]["primitives"]
    normal_receipt = {"enabled": False, "vertices": 0}
    if (
        len(head) == 2
        and reference is not None
        and all("NORMAL" in p["attributes"] for p in head)
    ):
        with Image.open(reference) as image:
            rgba = np.array(image.convert("RGBA"))
        normal_receipt, facial_faces = _normals(writer, *head, rgba, face_normals)
        # texel density from the actual facial triangles in each UV atlas. The
        # eye-patch version is separately listed as a complete primitive.
        native = _geometry(writer, head[0])
        native_tri = native[1]
        density_rows["front_face_native"] = density(
            native[0],
            native[2],
            native_tri[facial_faces],
            _read_texture(writer, head[0]).shape[1::-1],
        )
        dirty |= normal_receipt["vertices"] > 0
    elif face_normals:
        raise ValueError(
            "face_normals needs an aligned bare image and a separate eye skin primitive"
        )
    if dirty:
        writer.save(target)
    elif Path(source) != Path(target):
        copyfile(source, target)
    return dict(iris=results, normals=normal_receipt, density=density_rows)
