# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Frontal, orthographic landmarks. Coordinates and full-body height must share a pixel frame."""

import numpy as np


def measure(eyes, brows, cheeks, height, *, occluded=False, hair_mask=None):
    hidden = set()
    if eyes is not None and hair_mask is not None:
        for side, (x0, y0, x1, y1) in enumerate(np.rint(eyes).astype(int)):
            patch = hair_mask[max(0, y0) : y1 + 1, max(0, x0) : x1 + 1]
            # A fringe crossing the interior of either eye invalidates its outline.
            if not patch.size:
                occluded = True
                break
            columns = patch.mean(axis=0) > 0.65
            edge = max(1, round(0.15 * len(columns)))
            if columns[edge:-edge].sum() >= max(1, 0.10 * len(columns)):
                occluded = True
            if columns.any():
                hidden.update(("eye_centers", "eye_width", "eye_height", "eye_aspect"))
            inner = columns[-edge:] if side == 0 else columns[:edge]
            if inner.any():
                hidden.add("eye_inner")
    if occluded or eyes is None or brows is None or height <= 0:
        return {"status": "못 잼", "why": "가림 또는 데칼 좌표 없음"}
    e, b = np.asarray(eyes, float), np.asarray(brows, float)
    if e.shape != (2, 4) or b.shape != (2, 4) or not (e[:, 2:] > e[:, :2]).all():
        raise ValueError("눈·눈썹 상자 오류")
    widths = e[:, 2] - e[:, 0]
    heights = e[:, 3] - e[:, 1]
    values = {
        "eye_centers": float(np.diff(e[:, [0, 2]].mean(1))[0]),
        "eye_inner": e[1, 0] - e[0, 2],
        "brow_inner": b[1, 0] - b[0, 2],
        "eye_width": widths.mean(),
        "eye_height": heights.mean(),
    }
    if cheeks is not None:
        values["cheek_width"] = cheeks[1] - cheeks[0]
    return {
        "status": "측정",
        "height": height,
        "hidden": sorted(hidden),
        "h_percent": {k: 100 * float(v) / height for k, v in values.items() if k not in hidden},
        "eye_aspect": None if "eye_aspect" in hidden else float(np.mean(heights / widths)),
    }


def compare(a, b):
    if any(r["status"] != "측정" for r in (a, b)):
        return {"status": "못 잼"}
    return {
        k: 100 * (b["h_percent"][k] / v - 1)
        for k, v in a["h_percent"].items()
        if k in b["h_percent"] and v
    }


def cheeks(mask, eye_boxes):
    eyes = np.asarray(eye_boxes)
    y = int(round(eyes[:, 3].max() + 0.6 * np.mean(eyes[:, 3] - eyes[:, 1])))
    mid = int(round(eyes[:, [0, 2]].mean()))
    if not 0 <= y < len(mask) or not 0 <= mid < mask.shape[1] or not mask[y, mid]:
        return None
    row = mask[y]
    left = np.flatnonzero(~row[:mid])
    right = np.flatnonzero(~row[mid:])
    return [
        int(left[-1] + 1) if len(left) else 0,
        int(mid + right[0] - 1) if len(right) else len(row) - 1,
    ]


def render_boxes(boxes, picture_frame, mesh_frame, target_xz, span, size):
    from .chain import picture_to_cut

    boxes = np.array(boxes).reshape(-1, 2)
    xz = mesh_frame.pixel_to_mesh(picture_to_cut(boxes, picture_frame))
    return ((xz - target_xz) * [size / span, -size / span] + size / 2).reshape(-1, 4)


def inspect_decal(slot, face_dir, ref, bare, frame, target, span, mp, orig_h, obs_h):
    """Project recorded feature boxes into the bare head camera and check actual ray hits."""
    import json
    from PIL import Image, ImageDraw
    from . import color, face, ledger

    obs = Image.open(slot / "decal_head.png").convert("RGBA")
    raw = json.loads((face_dir / "metrics.json").read_text("utf8"))
    dst = color.classes(Image.open(slot / "bare_front.png").convert("RGBA"))

    def project(boxes):
        return render_boxes(boxes, mp, frame, target, span, obs.width)

    eye = list(raw["eye_boxes"].values())
    orig_brow = [raw["brow_measure"][k]["box"] for k in ("l", "r")]
    mid_brow = [
        np.asarray(Image.open(face_dir / ("brow_" + s + ".png")).convert("RGBA"))[..., 3]
        for s in ("l", "r")
    ]
    mid_brow = [face._box(m > 255 * face.RULES["brow_mark"]) for m in mid_brow]
    # Validate the render projection against the actual vertices cast by Blender.
    for i in range(2):
        data = np.load(slot / f"decal_head_surface_{i}.npz")
        uv = data["uv"]
        xy = np.stack((uv[:, 0] * ref.width - 0.5, (1 - uv[:, 1]) * ref.height - 0.5), axis=1)
        px = (data["world"][:, [0, 2]] - target) * [obs.width / span, -obs.width / span] + obs.width / 2
        predicted = project(np.repeat(xy, 2, axis=0).reshape(-1, 4)).reshape(-1, 2)[::2]
        if abs(predicted - px).max() > 0.5:
            raise ValueError("데칼 좌표와 실제 표면 투영이 다르다")
    source_classes = color.classes(bare)
    # Transfer the bare cutout's region map to the original picture to avoid background sampling.
    mapping = (1 / mp["s"], 0, -mp["tx"] / mp["s"], 0, 1 / mp["s"], -mp["ty"] / mp["s"])
    src = (
        np.asarray(
            Image.fromarray(source_classes + 1).transform(
                ref.size, Image.Transform.AFFINE, mapping, resample=Image.Resampling.NEAREST
            )
        ).astype(int)
        - 1
    )
    results = []
    for name, img, mask, e, b, h in [
        ("original", ref, src, eye, orig_brow, orig_h),
        ("render", obs, dst, project(eye), project(mid_brow), obs_h),
    ]:
        result = measure(e, b, cheeks(mask == 0, e), h, hair_mask=mask == 1)
        overlay = np.asarray(img.convert("RGB")).copy()
        tint = np.array([[255, 155, 100], [70, 105, 255], [160, 160, 160], [0, 0, 0]])
        overlay = np.uint8(overlay * 0.70 + tint[mask] * 0.30)
        check = Image.fromarray(overlay)
        draw = ImageDraw.Draw(check)
        for box in list(e) + list(b):
            draw.rectangle(tuple(np.asarray(box).tolist()), outline=(255, 255, 0), width=1)
        check.save(slot / (name + "_gauge.png"))
        top = int(np.flatnonzero((mask >= 0).any(1))[0])
        check.crop((0, top, check.width, min(check.height, top + round(0.20 * h)))).save(
            slot / (name + "_top20.png")
        )
        results.append(result)
    a, b = results
    diff = compare(a, b)
    ledger.write_json(slot / "face_ratios.json", {"original": a, "render": b, "relative_percent": diff})
