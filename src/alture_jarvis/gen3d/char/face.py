# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Difference masks, measured brow edits and eyelid decals in original-picture pixels."""
from collections import deque
from dataclasses import dataclass
from math import cos, radians, sin

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .chain import align

# 대표 결정 12-04.
DEFAULTS = {"brow": "mid", "crease": "mid"}
PRESETS = {
    "orig": (0, 0, None, 1, 0), "weak": (3, .08, .70, .80, .35),
    "mid": (6, .14, .55, .65, .50), "strong": (9, .20, .40, .55, .65),
}
KNOBS = ("rot", "spread", "gap", "thick", "gray")
OFFSETS = {"none": 0., "narrow": .055, "mid": .075, "wide": .095}
RULES = {"eye_diff": .18, "face_band": (.25, .65), "eye_grow": 9, "eye_shrink": 5,
         "max_shift": 2, "outside_error": .02, "max_eye_width": .48, "brow_diff": .10,
         "lid_luminance": .35, "lid_start_px": 8, "center_columns": (.2, .8),
         "alpha_floor": .04, "alpha_top": .18, "lash_max": 5, "blur": 2.5,
         "gate_width": 31, "padding": 16, "supersample": 4,
         "max_brow_color_bias": 8/255, "brow_band_1024": (140, 25),
         "brow_alpha_floor": .03, "brow_alpha_span": .20, "brow_mark": .3,
         "fit_residual_px": 3, "min_eye_width": 3}


def mask_image(mask):
    return Image.fromarray(np.uint8(mask) * 255)


def _grow(mask, width):
    # A rectangular maximum separates into a horizontal and a vertical pass.
    result = mask
    r = width // 2
    for axis in (0, 1):
        pads = [(0, 0), (0, 0)]
        pads[axis] = (r, r)
        padded = np.pad(result, pads, mode="edge")
        result = np.lib.stride_tricks.sliding_window_view(padded, width, axis=axis).max(-1)
    return result


def _box(mask):
    yy, xx = np.nonzero(mask)
    if not len(xx):
        raise ValueError("눈 또는 눈썹 차이가 없다")
    return [int(xx.min()), int(yy.min()), int(xx.max()), int(yy.max())]


def _sides(mask):
    split = mask.shape[1] // 2
    xs = np.arange(mask.shape[1])
    return {"l": mask & (xs < split), "r": mask & (xs >= split)}


def _pair(original, edited):
    dx, dy, _ = align(original, edited)
    if max(abs(dx), abs(dy)) > RULES["max_shift"]:
        raise ValueError(f"정렬 이동 한도 초과 ({dx}, {dy})")
    base = ImageChops.offset(edited.convert("RGB"), dx, dy)
    diff = (np.asarray(original.convert("RGB"), dtype=np.int16) - np.asarray(base)) / 255.
    return base, diff, [dx, dy]


def _outside(diff, boxes, *, brow=False):
    outside = np.ones(diff.shape[:2], bool)
    for x0, y0, x1, y1 in boxes:
        outside[y0:y1+1, x0:x1+1] = False
    samples = diff[outside]
    raw = float(np.abs(samples).mean())
    bias = np.median(samples, axis=0) if brow else np.zeros(3)
    residual = float(np.abs(samples-bias).mean())
    if raw > RULES["outside_error"] and (residual > RULES["outside_error"] or
                                         np.abs(bias).max() > RULES["max_brow_color_bias"]):
        raise ValueError(f"정렬 후 편집 영역 밖 차이 {raw:.4f} (보정 후 {residual:.4f})")
    return {"raw": raw, "bias_rgb": bias.tolist(), "residual": residual}


@dataclass
class EyePair:
    boxes: dict
    mask: np.ndarray
    diff: np.ndarray
    shift: list
    outside: dict


def eyes(original, erased):
    _, diff, shift = _pair(original, erased)
    strength = np.abs(diff).max(-1)
    mask = strength > RULES["eye_diff"]
    start, end = (int(mask.shape[0]*f) for f in RULES["face_band"])
    mask[:start] = False
    mask[end:] = False
    for pixels in _sides(mask).values():
        columns = np.flatnonzero(pixels.any(axis=0))
        if len(columns) < 2:
            raise ValueError("눈 차이를 뒷받침하는 열이 부족하다")
    mask = ~_grow(~_grow(mask, RULES["eye_grow"]), RULES["eye_shrink"])
    boxes = {side: _box(m) for side, m in _sides(mask).items()}
    if boxes["r"][0] <= boxes["l"][2] + 1:
        raise ValueError("눈 차이가 가운데에서 둘로 분리되지 않는다")
    for x0, y0, x1, y1 in boxes.values():
        if x1-x0 >= mask.shape[1]*RULES["max_eye_width"] or x1-x0 < RULES["min_eye_width"] or y1 <= y0:
            raise ValueError("눈 차이 상자의 폭 또는 높이 오류")
    return EyePair(boxes, mask, strength, shift, _outside(diff, boxes.values()))


def eye_alpha(strength, mask):
    gate = _grow(mask, RULES["gate_width"])
    floor = RULES["alpha_floor"]
    alpha = np.uint8(255*np.clip((strength-floor)/(RULES["alpha_top"]-floor), 0, 1)*gate)
    alpha = Image.fromarray(_grow(alpha, RULES["lash_max"])).filter(ImageFilter.GaussianBlur(RULES["blur"]))
    return Image.fromarray(np.asarray(alpha)*gate)


def eye_decals(original, eye):
    rgba = original.convert("RGBA")
    rgba.putalpha(eye_alpha(eye.diff, eye.mask))
    result = {}
    pad, zoom = RULES["padding"], RULES["supersample"]
    # Experimental decal boxes are half-open. Eye masks have inclusive endpoints.
    for side, (x0, y0, x1, y1) in eye.boxes.items():
        box = [max(0, x0-pad), max(0, y0-pad), min(rgba.width, x1+pad), min(rgba.height, y1+pad)]
        tile = rgba.crop(box)
        result[side] = (tile.resize((tile.width*zoom, tile.height*zoom), Image.Resampling.LANCZOS), box)
    return result


def _largest(mask):
    pending = set(zip(*np.nonzero(mask)))
    best = []
    while pending:
        point = min(pending)
        pending.remove(point)
        queue = deque([point])
        component = []
        while queue:
            y, x = queue.popleft()
            component.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    neighbor = (y+dy, x+dx)
                    if neighbor in pending:
                        pending.remove(neighbor)
                        queue.append(neighbor)
        if len(component) > len(best):
            best = component
    result = np.zeros_like(mask)
    if best:
        result[tuple(np.array(best).T)] = True
    return result


def _ratio(info, width):
    return {"gap_over_eye_w": [round(info[s]["gap_px"]/width, 3) for s in ("l", "r")],
            "inner_gap_over_eye_w": round((info["r"]["inner_x"]-info["l"]["inner_x"])/width, 3),
            "thick_over_eye_w": [round(info[s]["thick_px"]/width, 3) for s in ("l", "r")]}


def _width(eye):
    return np.mean([box[2]-box[0] for box in eye.boxes.values()]).item()


def _median(values):
    if not len(values):
        raise ValueError("눈썹과 윗눈꺼풀 측정 열 부족")
    return float(np.median(values))


@dataclass
class Brows:
    base: Image.Image
    layers: dict
    measure: dict
    shift: list
    outside: dict


def brows(original, erased, eye):
    base, diff, shift = _pair(original, erased)
    strength = np.abs(diff).max(-1)
    top = min(b[1] for b in eye.boxes.values())
    mask = (strength > RULES["brow_diff"]) & ~_grow(eye.mask, 7)
    # Reference band scales with canvas height (1024px in the original).
    above, below = RULES["brow_band_1024"]
    mask[:max(0, top-round(above*base.height/1024))] = False
    mask[top+max(1, round(below*base.height/1024)):] = False
    mask = np.asarray(mask_image(mask).filter(ImageFilter.MedianFilter(3))) > 127
    layers, info = {}, {}
    rgb = np.asarray(original.convert("RGB")) / 255.
    for s, m in _sides(mask).items():
        x0, y0, x1, y1 = _box(m)
        ex, _, end, _ = eye.boxes[s]
        center = (ex+end)//2
        cols = range(max(0, center-8), min(base.width, center+9))
        et = int(_median([np.flatnonzero(eye.mask[:, c])[0] for c in cols if eye.mask[:, c].any()]))
        bb = int(_median([np.flatnonzero(m[:, c])[-1] for c in cols if m[:, c].any()]))
        thickness = m.sum(0)
        info[s] = {"box": [x0,y0,x1,y1], "px": int(m.sum()), "eye_top": et, "brow_bottom": bb,
                   "gap_px": et-bb, "thick_px": _median(thickness[thickness>0]),
                   "inner_x": x1 if s == "l" else x0, "eye_w": end-ex,
                   "color_srgb": rgb[m].mean(0).round(3).tolist()}
        component = _largest(m)
        alpha = np.clip((strength-RULES["brow_alpha_floor"])/RULES["brow_alpha_span"], 0, 1) * _grow(component, 5)
        layers[s] = alpha, component
    err = _outside(diff, [info[s]["box"] for s in layers], brow=True)
    info["ratio"] = _ratio(info, _width(eye))
    return Brows(base, layers, info, shift, err)


def lid_points(lum, box, fractions):
    x0, y0, x1, y1 = box
    start = max(0, y0-RULES["lid_start_px"])
    points = []
    for x in range(*(int(x0+f*(x1-x0)) for f in fractions)):
        dark = np.flatnonzero(lum[start:y1, x] < RULES["lid_luminance"])
        if len(dark):
            points.append((x, start+int(dark[0])))
    return points


def _gap(alpha, points):
    gaps = []
    for x, top in points:
        rows = np.flatnonzero(alpha[:, x] > RULES["brow_mark"])
        if len(rows):
            gaps.append(top-rows[-1])
    return _median(gaps)


def gauge_preview(preview, erased_brows, eye, layers):
    """Mark the actual columns used for the gap gauge on the edited picture."""
    lum = (np.asarray(erased_brows) / 255.) @ [.2126, .7152, .0722]
    marked = preview.copy()
    draw = ImageDraw.Draw(marked)
    for side, box in eye.boxes.items():
        alpha = np.asarray(layers[side].getchannel("A"))
        for x, y in lid_points(lum, box, RULES["center_columns"])[::3]:
            draw.line((x, y-1, x, y+1), fill="#00ff00")
            brow = np.flatnonzero(alpha[:, x] > 255*RULES["brow_mark"])
            if len(brow):
                bottom = int(brow[-1])
                draw.line((x, bottom-1, x, bottom+1), fill="#ff3030")
    return marked


def settings(options):
    preset = options.get("brow", DEFAULTS["brow"])
    if preset not in PRESETS:
        raise ValueError("눈썹 프리셋 오류")
    knobs = dict(zip(KNOBS, PRESETS[preset]))
    bounds = {"rot": (-45, 45), "spread": (-.5, .5), "gap": (0, 3), "thick": (.1, 3), "gray": (0, 1)}
    for name, (low, high) in bounds.items():
        if name in options:
            v = float(options[name])
            if not low <= v <= high:
                raise ValueError(f"{name} 범위 {low}~{high}")
            knobs[name] = v
    return knobs


def edit_brows(original, eye, brow, knobs):
    source = np.asarray(original.convert("RGB")) / 255.
    out = np.asarray(brow.base) / 255.
    lum = out @ [.2126,.7152,.0722]
    width = _width(eye)
    decals, info = {}, {}
    for side, (alpha, mask) in brow.layers.items():
        ys, xs = np.where(mask)
        cy, cx = ys.mean(), xs.mean()
        sign = 1 if side == "l" else -1
        angle = radians(knobs["rot"]*sign)
        yy, xx = np.ogrid[:mask.shape[0], :mask.shape[1]]
        u, v = xx-cx+sign*knobs["spread"]*width, yy-cy
        sx = np.rint(u*cos(angle)-v*sin(angle)+cx).astype(int)
        sy = (u*sin(angle)+v*cos(angle))/knobs["thick"]+cy

        def warp(offset):
            y = np.rint(sy-offset).astype(int)
            valid = (sx>=0) & (sx<mask.shape[1]) & (y>=0) & (y<mask.shape[0])
            x = sx.clip(0, mask.shape[1]-1)
            y = y.clip(0, mask.shape[0]-1)
            return alpha[y,x]*valid, (y,x)

        al, index = warp(0)
        points = lid_points(lum, eye.boxes[side], RULES["center_columns"])
        if knobs["gap"] is not None:
            offset = _gap(al, points) - knobs["gap"] * _gap(alpha, points)
            al, index = warp(offset)
        color = source[index]*(1-knobs["gray"]) + np.array([.56,.55,.56])*knobs["gray"]
        out = out*(1-al[...,None])+color*al[...,None]
        decals[side] = Image.fromarray(np.uint8(255*np.dstack((color, al))))
        marked = al > RULES["brow_mark"]
        x0, _, x1, _ = _box(marked)
        counts = marked[:, x0:x1].sum(0)
        info[side] = {"inner_x": x1 if side=="l" else x0, "gap_px": _gap(al, points),
                      "thick_px": _median(counts[counts>0])}
    return Image.fromarray(np.uint8(255*out.clip(0,1))), decals, _ratio(info, width)


def crease(preview, erased_brows, eye, name):
    if name not in OFFSETS:
        raise ValueError("쌍꺼풀 프리셋 오류")
    layer = Image.new("RGBA", preview.size)
    info = {}
    if name == "none":
        return preview.copy(), layer, info
    lum = (np.asarray(erased_brows.convert("RGB")) / 255.) @ [.2126,.7152,.0722]
    ss = RULES["supersample"]
    for side, box in eye.boxes.items():
        x0, _, x1, _ = box
        width = x1-x0
        pts = np.array(lid_points(lum, box, (.08,.92)))
        if len(pts) < 3:
            raise ValueError("윗눈꺼풀 점 부족")
        x, y = pts.T
        fit = np.polyfit(x, y, 2)
        keep = np.abs(np.polyval(fit, x)-y) < RULES["fit_residual_px"]
        if keep.sum() < 3:
            raise ValueError("윗눈꺼풀 곡선 표본 부족")
        fit = np.polyfit(x[keep], y[keep], 2)
        xs = np.linspace(x0+.1*width, x0+.9*width, 80)
        t = ((xs-x0) if side=="r" else (x1-xs))/width
        gap = OFFSETS[name]*width
        ys = np.polyval(fit, xs)-gap*(.45+.55*np.clip(t/.6,0,1))
        opacity = np.clip((t-.12)/.25,0,1)*np.clip((.98-t)/.10,0,1)
        mask = Image.new("L", (preview.width*ss, preview.height*ss))
        draw = ImageDraw.Draw(mask)
        for i in range(len(xs)-1):
            draw.line([(xs[i]*ss,ys[i]*ss),(xs[i+1]*ss,ys[i+1]*ss)],
                      fill=int(255*(opacity[i]+opacity[i+1])/2), width=int(2.6*ss))
        alpha = np.asarray(mask.resize(preview.size, Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(.6)))
        color = np.asarray(preview.convert("RGB"))*.70*np.array([1,.93,.90])
        layer.alpha_composite(Image.fromarray(np.uint8(np.dstack((color,alpha*.85)))))
        info[side] = {"gap_px_outer": round(gap,1), "lid_pts": int(keep.sum()), "lid_fit": fit.tolist()}
    return Image.alpha_composite(preview.convert("RGBA"), layer).convert("RGB"), layer, info
