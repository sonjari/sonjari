# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)

"""Fit with explicit training and held-out drawings in the top quarter of full-body height."""

import shutil
import numpy as np
from PIL import Image
from PIL import ImageDraw
from . import carve, chain, design, parts


def labels(image):
    rgba = image.convert("RGBA")
    mask = np.asarray(rgba)[..., 3] > 127
    out = np.where(mask, carve.OTHER, carve.BACKGROUND).astype("int8")
    # Isolate the head from the arms and collar when learning cheek colours.
    h, w = mask.shape
    roi = (w // 8, 0, 7 * w // 8, round(0.84 * h))
    m = parts.masks(rgba.crop(roi))
    sub = out[: roi[3], roi[0] : roi[2]]
    for i, k in enumerate(("skin", "hair")):
        sub[m[k]] = i
    if m["skin"].any():
        # Detached skin-coloured highlights on the ponytail cannot anchor the jaw.
        sub[m["skin"] & ~chain._face_component(m["skin"])] = carve.OTHER
    return out


def camera(mesh, picture, angle):
    fg = design.foreground(picture)
    y, x = np.nonzero(fg)
    h = np.ptp(y)
    if h <= 0:
        raise ValueError("전신 그림 높이 오류")
    crown = np.where(fg[: int(y.min() + h * 0.13)].any(0))[0]
    cx = (crown.min() + crown.max()) / 2
    side = h * 0.25
    crop = (cx - side / 2, y.min(), cx + side / 2, y.min() + side)
    im = picture.convert("RGBA")
    im.putalpha(Image.fromarray(np.uint8(fg) * 255))
    ref = im.transform((320, 320), Image.Transform.EXTENT, crop, Image.Resampling.BILINEAR)
    t = np.deg2rad(angle)
    right = np.array([np.cos(t), -np.sin(t)])
    hor = mesh.positions[:, [0, 2]] @ right
    bottom, top = mesh.bbox
    unit = (top[1] - bottom[1]) / h
    midpoint = (hor.max() + hor.min()) / 2 + (cx - (x.max() + x.min()) / 2) * unit
    target = [float(midpoint * right[0]), float(-midpoint * right[1]), float(top[1] - side * unit / 2)]
    return ref, {"angle": float(angle), "span": float(side * unit), "target": target}, crop


def jaw_guide(rgb):
    from . import texfix as fx

    f = fx.features(rgb)
    trace = fx.mouth_trace(rgb, f)
    if trace is None:
        raise ValueError("입선 자동 검출 실패")
    cols, ys = trace
    cx = int(np.median(cols))
    mouth = float(np.median(ys))
    pts = fx.eye_points(f)
    eye = float(pts[:, 1].mean())
    span = np.ptp(pts[:, 0])
    length = mouth - eye
    lo, hi = (
        round(mouth + 0.23 * length),
        min(len(rgb) - 2, round(mouth + 0.94 * length)),
    )
    center = fx.lum(rgb)[:, cx - 3 : cx + 4].mean(1)
    gradient = abs(np.gradient(center))[lo:hi]
    if not len(gradient) or gradient.max() <= 1 / 255:
        raise ValueError("턱끝 명암 경계를 판독할 수 없다")
    chin = lo + np.argmax(gradient)
    levels = np.array([0.1, 0.5, 0.8])
    halves = span * 0.40 * (1 - levels) ** 1.05
    scale = 640 / len(rgb)
    middle = rgb.shape[1] / 2 - 0.5
    cvx = lambda a: (a - middle) * scale + 159.5
    cvy = lambda y: ((y + 0.5) / len(rgb) - 0.705) * 640 + 159.5
    hints = dict(
        center=float(cvx(cx)),
        eye=float(cvy(eye)),
        mouth=float(cvy(mouth)),
        chin=float(cvy(chin)),
        left=cvx(cx - halves).tolist(),
        right=cvx(cx + halves).tolist(),
    )
    h, w = rgb.shape[:2]
    crop = Image.fromarray(rgb).transform(
        (320, 320),
        Image.Transform.EXTENT,
        (w / 2 - h / 4, 0.455 * h, w / 2 + h / 4, 0.955 * h),
        Image.Resampling.BICUBIC,
    )
    measured = carve.read_profile(crop, hints)
    return {key: measured[key] for key in hints}


def automatic_profile(stage):
    from . import texsurface

    model = texsurface.Material(stage.asset("head"))
    with Image.open(stage.asset("front")) as image:
        original = np.array(image.convert("RGB"))
    cpu = texsurface.View(model.mesh, min(1024, max(original.shape[:2])))
    height, width = original.shape[:2]
    return {
        "views": [
            {
                "image": "front",
                "angle": 0,
                "ruler": [width / 2, 0, height],
                "reference": jaw_guide(original),
                "render": jaw_guide(cpu.render(model.base)),
            }
        ]
    }


def run(stage):
    from ..glb import read_glb

    profile = stage.data["chain"].get("head_profile")
    if stage.options.get("target_image"):
        if stage.options.get("model", "head") != "head":
            raise ValueError("목표 턱 그림에는 머리 모델이 필요하다")
        if not profile:
            profile = automatic_profile(stage)
            result = fit_head(stage, profile)
            result["automatic_profile"] = profile
            return result
    if profile and stage.options.get("model", "head") == "head":
        return fit_head(stage, profile)
    model_key = stage.options.get("model", "body")
    model = stage.asset(model_key)
    mesh = read_glb(model)
    specs = stage.options.get("views") or stage.data["chain"].get("carve_views", [])
    if not any(v.get("held") for v in specs) or not any(
        not v.get("held") for v in specs
    ):
        raise ValueError("맞출 그림과 빼 둔 각도 그림이 필요하다")
    slot = stage.slot
    views, refs = [], []
    from functools import lru_cache

    render_angle = lru_cache(maxsize=128)(lambda a: design.silhouette(mesh, a))
    for i, v in enumerate(specs):
        with Image.open(stage.asset(v["image"])) as im:
            picture_size = im.size
            angle = v.get("angle")
            if angle is None:
                angle = design.find_angle(design.foreground(im), render_angle)["angle"]
            if not np.isfinite(angle):
                raise ValueError("유한한 그림 각도가 필요하다")
            ref, cam, crop = camera(mesh, im, angle)
        ref.save(slot / f"ref_{i}.png")
        label = labels(ref)
        if "skin" in v:
            with Image.open(stage.asset(v["skin"])) as im:
                if im.size != picture_size:
                    raise ValueError("손 피부 마스크와 원본 그림의 크기가 다르다")
                gt = im.convert("L").transform(
                    (320, 320), Image.Transform.EXTENT, crop, Image.Resampling.NEAREST
                )
            label[label == carve.SKIN] = carve.OTHER
            label[np.asarray(gt) > 127] = carve.SKIN
        refs.append(label)
        views.append(cam)
        Image.fromarray(np.uint8((label + 1) * 72)).save(slot / f"reference_parts_{i}.png")
    training_angles = {round(v["angle"] % 360, 4) for v, s in zip(views, specs) if not s.get("held")}
    if any(round(v["angle"] % 360, 4) in training_angles for v, s in zip(views, specs) if s.get("held")):
        raise ValueError("빼 둔 각도가 맞춤 입력과 겹친다")

    def render(src, tag, **options):
        configs = [{**v, "render": str(slot / f"{tag}_{i}.png")} for i, v in enumerate(views)]
        if "delta" in options:
            options["baseline"] = slot / "mesh.npz"
        stage.host("carve", input=src, views=configs, **options)
        result = []
        for i in range(len(views)):
            with Image.open(slot / f"{tag}_{i}.png") as im:
                result.append(labels(im))
            Image.fromarray(np.uint8((result[-1] + 1) * 72)).save(slot / f"{tag}_parts_{i}.png")
        return result

    def scores(masks):
        return [carve.overlaps(m, r) for m, r in zip(masks, refs)]

    original = render(model, "before", dump=slot / "mesh.npz")
    before = scores(original)
    with np.load(slot / "mesh.npz") as geometry:
        pts, edges = geometry["world"], geometry["edges"]
    from .assemble import sphere

    _, radius = sphere(pts)

    def proposal(observations, total):
        pose = {}
        if np.any(total):
            np.save(slot / "accepted_delta.npy", total)
            pose["delta"] = slot / "accepted_delta.npy"
        rays = []
        moves = []
        missed = {}
        for i, (v, spec, ref, observed) in enumerate(zip(views, specs, refs, observations)):
            if spec.get("held"):
                continue
            if np.cos(np.deg2rad(v["angle"])) < -1e-8:
                missed[str(i)] = "후면에서 턱 경계가 가림"
                continue
            rows = np.flatnonzero((ref == carve.SKIN).sum(1) > 2)
            if not len(rows):
                missed[str(i)] = "피부 없음"
                continue
            low, high = spec.get("rows", (int(np.median(rows)), int(rows[-1]) + 1))
            if not 0 <= low < high <= observed.shape[0]:
                raise ValueError("턱을 맞출 줄 범위가 그림을 벗어났다")
            src, dst, miss = carve.boundaries(observed, ref, range(low, high))
            chin, target_chin = carve.chin_boundaries(observed, ref, range(low, high), src)
            vertical = chin[:, 1] != target_chin[:, 1]
            src = np.concatenate((src, chin[vertical]))
            dst = np.concatenate((dst, target_chin[vertical]))
            missed[str(i)] = miss
            rays.append({**v, "rays": src.tolist(), "hits": str(slot / f"hits_{i}.npy")})
            moves.append(carve.plane(dst - src, v["angle"], v["span"] / 320))
        stage.host("carve", input=model, views=rays, baseline=slot / "mesh.npz", **pose)
        seeds = np.concatenate([np.load(v["hits"]) for v in rays]) if rays else np.array([], int)
        offsets = np.concatenate(moves) if moves else np.empty((0, 3))
        valid = seeds >= 0
        return (
            carve.deform(pts + total, edges, seeds[valid], offsets[valid], radius),
            int(valid.sum()),
            missed,
        )

    delta = np.zeros_like(pts)
    observations = original
    chosen = before
    after = before
    history = []
    hits = 0
    accepted = False
    chosen_tag = "before"
    output = slot / "carved.glb"
    shutil.copyfile(model, output)
    for iteration in range(6):
        step, n, missed = proposal(observations, delta)
        hits += n
        if not np.any(step):
            break
        np.save(slot / "delta.npy", delta + step)
        tag = f"trial_{iteration + 1}"
        candidate = slot / "candidate.glb"
        trial = render(model, tag, delta=slot / "delta.npy", output=candidate)
        after = scores(trial)
        keep = all(carve.accept_holdout(chosen[i], after[i]) for i, v in enumerate(specs) if v.get("held"))
        history.append(
            {
                "step": iteration + 1,
                "held_ok": keep,
                "surface_hits": n,
                "max_move": float(np.linalg.norm(step, axis=1).max()),
                "scores": after,
            }
        )
        if not keep:
            break
        # Stop at the last supported correction when skin overlap stops improving.
        fit = [
            i
            for i, v in enumerate(specs)
            if not v.get("held") and np.cos(np.deg2rad(views[i]["angle"])) >= -1e-8
        ]
        if sum(after[i].get("skin", 0) - chosen[i].get("skin", 0) for i in fit) <= 0:
            break
        delta += step
        observations, chosen, accepted, chosen_tag = trial, after, True, tag
        shutil.copyfile(candidate, output)
    np.save(slot / "applied_delta.npy", delta)
    for i in range(len(views)):
        shutil.copyfile(slot / f"{chosen_tag}_{i}.png", slot / f"after_{i}.png")
    distances = np.linalg.norm(delta, axis=1)
    ratios = {"status": "못 잼", "why": "정면에서 확인한 눈·입·턱 좌표 없음"}
    markers = stage.data["chain"].get("carve_landmarks", {}).get(model_key)
    front = next((i for i, v in enumerate(views) if abs(v["angle"]) < 1e-5), None)
    if markers and front is not None:
        ref_pts, observed_pts = markers["reference"], markers["render"]
        final_pts = observed_pts.copy()
        if accepted:
            keys = [k for k, p in observed_pts.items() if p is not None]
            hit_file = slot / "landmark_hits.npy"
            stage.host(
                "carve",
                input=model,
                baseline=slot / "mesh.npz",
                views=[{**views[front], "rays": [observed_pts[k] for k in keys], "hits": str(hit_file)}],
            )
            for k, idx in zip(keys, np.load(hit_file)):
                final_pts[k] = (
                    (
                        np.asarray(observed_pts[k])
                        + delta[idx, [0, 2]] * [1, -1] * 320 / views[front]["span"]
                    ).tolist()
                    if idx >= 0
                    else None
                )
        ratios = {"status": "그림 위 판독 · 320화소, 전신 높이 위 25%"}
        for name, points, tag in (
            ("reference", ref_pts, "ref"),
            ("before", observed_pts, "before"),
            ("after", final_pts, "after"),
        ):
            ratios[name] = carve.face_ratios(points, 4 * 320)
            with Image.open(slot / f"{tag}_{front}.png") as im:
                marked = im.convert("RGB")
            pen = ImageDraw.Draw(marked)
            for p in points.values():
                if p is not None:
                    x, y = p
                    pen.ellipse((x - 1, y - 1, x + 1, y + 1), outline="magenta")
            marked.save(slot / f"{name}_landmarks.png")
    return {
        "accepted": accepted,
        "status": ("못 맞춤" if not hits else "적용" if accepted else "되돌림" if history else "이미 맞음"),
        "face_ratios": ratios,
        "angles": [v["angle"] for v in views],
        "unmatched_rows": missed,
        "surface_hits": hits,
        "iterations": history,
        "before": before,
        "trial": after,
        "after": chosen,
        "held": [i for i, v in enumerate(specs) if v.get("held")],
        "max_move": max((r["max_move"] for r in history), default=0.0),
        "max_applied": float(distances.max()),
        "median_move": float(np.median(distances)),
        "radius": radius,
        "reference_skin": ["손 표본" if "skin" in v else "자동 군집" for v in specs],
    }


def fit_target_jaw(
    stage,
    baseline,
    world,
    faces,
    projected,
    before,
    goal,
    specs,
    render,
    front_depth,
    unit,
    head_height,
):
    """Only publish the candidate that passes geometry and independent raster measurements."""
    slot = stage.slot
    output = slot / "carved.glb"
    shutil.copyfile(stage.asset("head"), output)
    chosen = before
    tag = "before"
    original = before[0]
    desired = np.asarray(goal["widths"])[1:]
    total = np.zeros_like(projected)
    history = []
    accepted = False
    step_cap, total_cap = 0.015 * head_height / unit, 0.05 * head_height / unit
    guides = [spec["render"] for spec in specs]

    def width_error(p):
        return np.max(abs(np.asarray(p["widths"])[1:] / desired - 1))

    def mask(path):
        with Image.open(path) as im:
            return np.asarray(im.convert("RGBA"))[:, :, 3] > 127

    originals = [mask(slot / f"before_head_{i}.png") for i in range(3)]
    original_folds = carve.fold_receipt(world, world, faces)
    fold = original_folds
    step_fraction = 1.0
    for iteration in range(1, 13):
        if width_error(chosen[0]) <= 0.02:
            break
        step = carve.jaw_field(
            projected + total, chosen[0], goal, front_depth=front_depth
        )
        step *= min(1, step_cap / max(np.linalg.norm(step, axis=1).max(), 1e-12))
        trial = carve.relax_folds(projected, faces, total + step_fraction * step)
        # A common scale preserves continuity. Per-vertex clipping adds creases.
        change = trial - total
        trial = total + change * min(
            1, step_cap / max(np.linalg.norm(change, axis=1).max(), 1e-12)
        )
        trial *= min(1, total_cap / max(np.linalg.norm(trial, axis=1).max(), 1e-12))
        delta = trial[:, [0, 2, 1]] * [unit, -unit, -unit]
        quality = carve.fold_receipt(world, world + delta, faces)
        row = {"iteration": iteration, "folds": quality, "accepted": False, "step_fraction": step_fraction}
        history.append(row)
        if not quality["accepted"]:
            break
        np.save(slot / "trial.npy", delta)
        trial_tag = f"trial_{iteration}"
        candidate = slot / "candidate.glb"
        observed = render(
            trial_tag,
            guides,
            baseline=baseline,
            delta=slot / "trial.npy",
            output=candidate,
        )
        held = []
        for i, old in enumerate(originals):
            new = mask(slot / f"{trial_tag}_head_{i}.png")
            held.append(float((old & new).sum() / max(1, (old | new).sum())))
        front = observed[0]
        cheek = abs(front["widths"][0] / original["widths"][0] - 1)
        chin = abs(front["chin"] - original["chin"])
        row.update(
            widths=front["widths"],
            chin_shift=chin,
            cheek_change=cheek,
            held_silhouette_iou=held,
            width_error=float(width_error(front)),
        )
        if (
            min(held) < 0.99
            or cheek > 0.02
            or chin > 1
        ):
            break
        if width_error(front) >= width_error(chosen[0]):
            # The raster ruler can jump across the target. Retry from the accepted pose.
            step_fraction *= 0.5
            if step_fraction < 0.125:
                break
            continue
        chosen, tag, total, fold = observed, trial_tag, trial, quality
        if width_error(front) <= 0.02:
            shutil.copyfile(candidate, output)
            row["accepted"] = accepted = True
            break
    if not accepted:
        chosen, tag = before, "before"
        total = np.zeros_like(total)
        fold = original_folds
    for i in range(len(specs)):
        shutil.copyfile(slot / f"{tag}_{i}.png", slot / f"after_{i}.png")
    move = np.linalg.norm(total, axis=1) * unit
    met = bool(width_error(chosen[0]) <= 0.02 and fold["accepted"])
    receipt = dict(
        ok=met,
        measurement="target_jaw",
        target_image=stage.options["target_image"],
        target_met=met,
        accepted=accepted,
        before=before,
        after=chosen,
        goal=goal,
        angles=[v["angle"] for v in specs],
        folds=fold,
        iterations=history,
        head_height=float(head_height),
        cheek_above_mouth_max=float(
            move[projected[:, 1] < original["mouth"]].max(initial=0)
        ),
        step_cap=float(step_cap * unit),
        total_cap=float(total_cap * unit),
        max_applied=float(move.max()),
    )
    if not met:
        receipt["error"] = "접힘·윤곽 검사를 통과한 목표 턱 판이 없다"
    return receipt


def fit_head(stage, profile):
    """Use the whole-head ruler for a baked face. Side drawings only audit the fit."""
    from ..glb import read_glb

    model = stage.asset("head")
    lo, hi = read_glb(model).bbox
    head_height = hi[1] - lo[1]
    span = 0.5 * head_height
    unit = span / 320
    middle = (hi + lo) / 2
    target = [middle[0], -middle[2], hi[1] - 0.705 * head_height]
    slot = stage.slot
    specs = profile["views"]
    target_image = stage.options.get("target_image")
    # Target jaws validate three independently rendered silhouettes, including both side angles.
    if (
        len(specs) < (1 if target_image else 2)
        or specs[0]["angle"] != 0
        or any(v["angle"] % 360 == 0 for v in specs[1:])
    ):
        raise ValueError("정면과 별도 각도의 턱 판독점 필요")
    drawing = None
    reference = []
    cameras = []
    for i, spec in enumerate(specs):
        with Image.open(stage.asset(spec["image"])) as im:
            cx, top, bottom = spec["ruler"]
            height = bottom - top
            if height <= 0:
                raise ValueError("그림 머리 높이 오류")
            crop = (
                cx - 0.25 * height,
                top + 0.455 * height,
                cx + 0.25 * height,
                top + 0.955 * height,
            )
            if i == 0 and target_image:
                with Image.open(stage.asset(target_image)) as goal_im:
                    if goal_im.size != im.size:
                        raise ValueError("목표 턱 그림과 기준 그림의 화소 틀이 다르다")
                    target_crop = goal_im.transform(
                        (320, 320),
                        Image.Transform.EXTENT,
                        crop,
                        Image.Resampling.BICUBIC,
                    )
                    target_crop.save(slot / "target_jaw.png")
                    drawing = carve.read_profile(target_crop, spec["reference"])
            ref = im.transform(
                (320, 320), Image.Transform.EXTENT, crop, Image.Resampling.BICUBIC
            )
        ref.save(slot / f"ref_{i}.png")
        reference.append(carve.read_profile(ref, spec["reference"]))
        cameras.append(dict(angle=spec["angle"], span=span, target=target))

    def render(tag, guides, **opts):
        views = [
            {**cam, "render": str(slot / f"{tag}_{i}.png")}
            for i, cam in enumerate(cameras)
        ]
        if target_image:
            head_center = [middle[0], -middle[2], middle[1]]
            for i, angle in enumerate((0, -35, -90)):
                views.append(
                    dict(
                        target=head_center,
                        span=float(max(hi - lo) * 1.1),
                        angle=angle,
                        render=str(slot / f"{tag}_head_{i}.png"),
                    )
                )
        stage.host("carve", input=model, views=views, **opts)
        profiles = []
        for i, (spec, guide) in enumerate(zip(specs, guides)):
            with Image.open(views[i]["render"]) as im:
                measured = carve.read_profile(im, guide)
                annotated = im.convert("RGB")
            pen = ImageDraw.Draw(annotated)
            for y, l, r in zip(measured["rows"], measured["left"], measured["right"]):
                pen.line((l, y, r, y), fill="cyan")
            annotated.save(slot / f"{tag}_profile_{i}.png")
            profiles.append(measured)
        return profiles

    def error(p, ref):
        return np.r_[
            np.asarray(p["widths"]) / ref["widths"] - 1, p["lower"] / ref["lower"] - 1
        ]

    baseline = slot / "mesh.npz"
    before = render("before", [v["render"] for v in specs], dump=baseline)
    with np.load(baseline) as data:
        world = data["world"]
        edges = data["edges"]
        faces = data["faces"] if target_image else None
    cx, _, cz = target
    projected = np.column_stack(
        (
            (world[:, 0] - cx) / unit + 159.5,
            (cz - world[:, 2]) / unit + 159.5,
            -world[:, 1] / unit,
        )
    )
    original = before[0]
    near = (abs(projected[:, 0] - original["center"]) < 5) & (
        abs(projected[:, 1] - original["chin"]) < 4
    )
    if not near.any():
        raise ValueError("턱끝 메쉬 표본 없음")
    front_depth = projected[near, 2].max() - 0.23 * head_height / unit
    if drawing is not None:
        goal = carve.jaw_target(original, reference[0], drawing)
        return fit_target_jaw(
            stage,
            baseline,
            world,
            faces,
            projected,
            before,
            goal,
            specs,
            render,
            front_depth,
            unit,
            head_height,
        )
    cap = 0.03 * head_height / 2 / unit
    total = np.zeros_like(projected)
    chosen = before
    tag = "before"
    output = slot / "carved.glb"
    shutil.copyfile(model, output)
    history = []
    cheek_only = False
    for iteration in range(5):
        errors = abs(error(chosen[0], reference[0]))
        if max(errors[0], errors[3]) <= 0.03:
            break
        # The two low widths are preservation constraints. Move them only to recover a loss.
        goal = dict(reference[0])
        # Aim inside the allowed interval. Avoid moving the chin past a satisfactory landmark.
        bound = reference[0]["lower"] * (
            1 + 0.009 * np.sign(chosen[0]["lower"] - reference[0]["lower"])
        )
        preserve_lower = errors[3] <= 0.015 or cheek_only
        if preserve_lower:
            bound = chosen[0]["lower"]
        goal["chin"] = (goal["mouth"] - bound * goal["eye"]) / (1 - bound)
        low = np.asarray(before[0]["widths"][1:])
        # A half-pixel bias toward the measured target compensates for raster resampling.
        restored = low + np.clip(
            np.asarray(reference[0]["widths"][1:]) - low, -0.5, 0.5
        )
        goal["widths"] = [reference[0]["widths"][0], *restored]
        step = carve.profile_delta(
            projected + total,
            chosen[0],
            goal,
            front_depth=front_depth,
            cap=cap,
            depth_band=0.035 * head_height / unit,
        )
        if preserve_lower:
            # The lower face already meets the tolerance. Feather to zero above the two control rows.
            relative_y = (projected[:, 1] + total[:, 1] - chosen[0]["mouth"]) / (
                chosen[0]["chin"] - chosen[0]["mouth"]
            )
            weight = np.clip((0.42 - relative_y) / 0.18, 0, 1)
            step *= (weight**2 * (3 - 2 * weight))[:, None]
        step = carve.smooth_face_offsets(world, edges, step)
        if not np.any(step):
            break
        trial = total + step
        limit = 0.05 * head_height / unit
        trial *= np.minimum(
            1, limit / np.maximum(np.linalg.norm(trial, axis=1), 1e-12)
        )[:, None]
        delta = (
            np.column_stack((trial[:, 0], np.zeros(len(trial)), -trial[:, 1])) * unit
        )
        delta_path = slot / "trial.npy"
        np.save(delta_path, delta)
        candidate = slot / "candidate.glb"
        trial_tag = f"trial_{iteration + 1}"
        # Keep the search bands identical for the original and every independent remeasurement.
        measured = render(
            trial_tag,
            [v["render"] for v in specs],
            baseline=baseline,
            delta=delta_path,
            output=candidate,
        )
        new = np.abs(error(measured[0], reference[0]))
        jaw_ok = np.all(new[1:3] <= np.abs(error(before[0], reference[0]))[1:3] + 1e-9)
        held_ok = all(
            carve.preserves_profile(p, b, r)
            for p, r, b in zip(measured[1:], reference[1:], before[1:])
        )
        accepted = bool(jaw_ok and held_ok and new[[0, 3]].sum() < errors[[0, 3]].sum())
        history.append(
            dict(
                iteration=iteration + 1,
                accepted=accepted,
                held_ok=bool(held_ok),
                jaw_ok=bool(jaw_ok),
                profiles=measured,
                step_max=float(np.linalg.norm(step, axis=1).max() * unit),
            )
        )
        if not accepted:
            if not preserve_lower and errors[3] <= 0.03:
                cheek_only = True
                continue
            break
        total, chosen, tag = trial, measured, trial_tag
        shutil.copyfile(candidate, output)
    for i in range(len(specs)):
        shutil.copyfile(slot / f"{tag}_{i}.png", slot / f"after_{i}.png")
    errors = abs(error(chosen[0], reference[0]))
    return dict(
        measurement="head_profile",
        accepted=tag != "before",
        target_met=bool(max(errors[0], errors[3]) <= 0.03),
        target_view="정면",
        held_views=list(range(1, len(specs))),
        reference=reference,
        before=before,
        after=chosen,
        iterations=history,
        jaw_iou_before=[carve.jaw_iou(p, r) for p, r in zip(before, reference)],
        jaw_iou_after=[carve.jaw_iou(p, r) for p, r in zip(chosen, reference)],
        angles=[s["angle"] for s in specs],
        smoothing_passes=2,
        step_cap=cap * unit,
        total_cap=0.05 * head_height,
        max_applied=float(np.linalg.norm(total, axis=1).max() * unit),
        head_height=float(head_height),
    )


def _face_grow(seeds, centers, pairs, radius, blocked):
    """Competing labels travel only across shared manifold edges, in world units."""
    import heapq

    labels = seeds.copy()
    dist = np.where(labels > 0, 0.0, np.inf)
    a, b = pairs.T
    active = ~(blocked[a] | blocked[b])
    a, b = a[active], b[active]
    cost = np.linalg.norm(centers[a] - centers[b], axis=1)
    source = np.r_[a, b]
    dest = np.r_[b, a]
    cost = np.tile(cost, 2)
    order = np.argsort(source, kind="stable")
    offsets = np.r_[0, np.cumsum(np.bincount(source, minlength=len(labels)))]
    frontier = np.unique(source[(labels[source] != 0) & (labels[dest] == 0)])
    dest = dest[order]
    cost = cost[order]
    queue = [(0.0, int(seeds[i]), int(i)) for i in frontier]
    heapq.heapify(queue)
    while queue:
        d, label, i = heapq.heappop(queue)
        if d != dist[i] or label != labels[i]:
            continue
        for j, c in zip(
            dest[offsets[i] : offsets[i + 1]], cost[offsets[i] : offsets[i + 1]]
        ):
            step = d + c
            if step < dist[j] and step <= radius:
                labels[j] = label
                dist[j] = step
                heapq.heappush(queue, (step, label, j))
    return labels


def _surface_input(material, ref):
    from . import texfix as fx, texsurface as ts

    mesh = material.mesh
    size = 1024
    p, inv = np.unique(mesh.positions, axis=0, return_inverse=True)
    inv = inv.ravel()
    tri = inv[mesh.faces]
    lo, hi = mesh.bbox
    scale = size / (hi[1] - lo[1])
    mid = (lo + hi) / 2
    camera = (p - mid) * [scale, -scale, scale] + [(size - 1) / 2, (size - 1) / 2, 0]
    owner, _ = ts.raster(camera, tri, (size, size))
    view = ts.View(mesh, size)
    pic = view.render(material.base)
    found = fx.features(pic)
    drawing = fx.features(ref, drawing=True)
    rgba = Image.fromarray(pic).convert("RGBA")
    rgba.putalpha(Image.fromarray(view.valid))
    masks = parts.masks(rgba)
    xx, yy = np.meshgrid(np.arange(size), np.arange(size))
    endpoints = fx.eye_points(found)
    span = np.ptp(endpoints[:, 0])
    cx, cy = endpoints.mean(0)
    mouth = fx.mouth_trace(pic, found)
    if mouth is None:
        raise ValueError("입 보호 경계를 읽을 수 없다")
    my = np.median(mouth[1])
    # The ellipse bounds the seed search. Surface ownership ALWAYS comes from a
    # first hit and subsequent geodesic propagation on the same mesh sheet.
    domain = ((xx - cx) / (0.68 * span)) ** 2 + (
        (yy - my) / max(1, 1.55 * (my - cy))
    ) ** 2 < 1
    hair = masks["hair"] & ~(found["liner"] | found["lower"] | found["opening"])
    skin = domain & (fx.skin_pixels(pic) | masks["skin"]) & ~hair
    eye = found["opening"]
    visible = owner >= 0
    pix = np.zeros(owner.shape, np.uint8)
    pix[visible & ~domain] = 3
    pix[hair] = 3
    pix[skin] = 1
    pix[eye] = 2
    faces = owner[visible]
    votes = np.stack(
        [
            np.bincount(faces, weights=(pix[visible] == i), minlength=len(tri))
            for i in (1, 2, 3)
        ]
    )
    seeds = (1 + votes.argmax(0)).astype(np.uint8)
    seeds[votes.max(0) == 0] = 0
    centers = p[tri].mean(1)
    h, w = material.base.shape[:2]
    uv = mesh.uv[mesh.faces].mean(1) % 1
    pigment = material.base[(uv[:, 1] * h).astype(int), (uv[:, 0] * w).astype(int)]
    crown_center = parts._clusters(
        pic[masks["hair"] & (yy < cy - found["eyes"][0]["height"])]
    )
    # Dark pigment (including liner) alone never excludes a skin fold.
    if len(crown_center):
        chroma = np.ptp(pigment.astype(float), axis=1)
        hair_color = (
            (parts._distance(pigment.astype(float), crown_center) < 24)
            & (pigment.max(1) > 66)
            & (chroma < 38)
        )
    else:
        hair_color = np.zeros(len(tri), bool)
    _, _, pairs = carve.form_edges(tri)
    blocked = (seeds == 3) | ((seeds == 0) & hair_color)
    labels = _face_grow(seeds, centers, pairs, 0.035 * (hi[1] - lo[1]), blocked)
    # Keep each eye's connected component that contains the actual pupil. For
    # skin use cheek samples; isolated pale plates cannot hitch a ride.
    parents = np.arange(len(tri))

    def root(i):
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for a, b in pairs[
        (labels[pairs[:, 0]] == labels[pairs[:, 1]])
        & np.isin(labels[pairs[:, 0]], [1, 2])
    ]:
        a = root(a)
        b = root(b)
        if a != b:
            parents[max(a, b)] = min(a, b)
    components = np.array([root(i) for i in range(len(tri))])
    cheek = (
        skin
        & (yy > cy + 0.15 * span)
        & (yy < my + 0.10 * span)
        & (abs(xx - cx) > 0.20 * span)
    )
    for label, seed in ((1, cheek), (2, found["iris"])):
        hits = owner[visible & seed]
        hits = hits[labels[hits] == label]
        if not len(hits):
            raise ValueError("얼굴 연결 성분 씨앗 부족")
        groups, counts = np.unique(components[hits], return_counts=True)
        keep = groups[counts >= max(3, 0.06 * counts.max())]
        labels[(labels == label) & ~np.isin(components, keep)] = 0
    return dict(
        p=p,
        tri=tri,
        inv=inv,
        camera=camera,
        scale=scale,
        view=view,
        owner=owner,
        features=found,
        drawing=drawing,
        pic=pic,
        labels=labels,
        skin=skin,
        opening_vertices=np.unique(tri[np.unique(owner[visible & eye])]),
        hair=hair,
        mouth=mouth,
        span=span,
        size=hi[1] - lo[1],
        width=size,
    )


def _landmarks(data):
    from . import texfix as fx

    p = data["p"]
    cam = data["camera"]
    f = data["features"]
    scale = data["scale"]
    span = data["span"]
    s = span / scale
    pts = fx.eye_points(f)
    mid = pts.mean(0)
    mx, my = map(np.median, data["mouth"])
    height = my - mid[1]
    depth = data["view"].depth

    def world(xy):
        x, y = np.rint(xy).astype(int)
        if not (
            0 <= y < len(depth) and 0 <= x < depth.shape[1] and np.isfinite(depth[y, x])
        ):
            raise ValueError("얼굴 기준점 첫 표면 없음")
        center = (p.max(0) + p.min(0)) / 2
        return (
            center
            + np.array(
                [x - (len(depth) - 1) / 2, (len(depth) - 1) / 2 - y, depth[y, x]]
            )
            / scale
        )

    skin = np.unique(data["tri"][data["labels"] == 1])
    proxy = cam[skin, :2]
    nose_area = ((proxy[:, 0] - mid[0]) / (0.16 * span)) ** 2 + (
        (proxy[:, 1] - (my - 0.44 * height)) / (0.40 * height)
    ) ** 2 < 1
    if not nose_area.any():
        raise ValueError("코끝 피부 표본 없음")
    ids = skin[nose_area]
    nose = p[ids[p[ids, 2].argmax()]]
    mouth_path = np.stack(data["mouth"], axis=1)
    mouth_pts = np.array([world(pt) for pt in mouth_path])
    left, right = f["eyes"]
    corners = np.array([world(pt) for pt in pts])
    nasal = np.array(
        [world([e["xs"][j], e["top"][j]]) for e, j in ((left, -1), (right, 0))]
    )
    chin_ids = skin[(cam[skin, 1] > my) & (abs(cam[skin, 0] - mx) < 0.25 * span)]
    chin = (
        p[chin_ids[np.argmin(p[chin_ids, 1])]] if len(chin_ids) else mouth_pts.mean(0)
    )
    # Landmark distances are used on the already segmented surface only.
    dn = np.linalg.norm((p - nose) * [1, 0.85, 0.72], axis=1)
    dm = np.full(len(p), np.inf)
    for point in mouth_pts[:: max(1, len(mouth_pts) // 20)]:
        dm = np.minimum(dm, np.linalg.norm(p - point, axis=1))
    dd = np.min([np.linalg.norm(p - a, axis=1) for a in nasal], axis=0)
    regions = np.full(len(p), "face", dtype="<U12")
    for eye in f["eyes"]:
        x = eye["xs"].mean()
        cheekbone = world([x, 0.55 * eye["bottom"].max() + 0.45 * my])
        regions[np.linalg.norm((p - cheekbone) * [1, 1, 0.6], axis=1) < 0.22 * s] = (
            "cheek"
        )
    regions[cam[:, 1] < mid[1] - height * 0.2] = "forehead"
    regions[
        (abs(cam[:, 0] - mid[0]) < span * 0.18) & (cam[:, 1] < mid[1] + height * 0.26)
    ] = "glabella"
    jaw_level = cam[:, 1] > my + height * 0.13
    regions[jaw_level & (abs(cam[:, 0] - mx) > 0.14 * span)] = "jaw"
    regions[np.linalg.norm(p - chin, axis=1) < 0.20 * s] = "chin"
    rim = np.full(len(p), np.inf)
    for e in f["eyes"]:
        for x, y in zip(e["xs"][::3], e["bottom"][::3]):
            rim = np.minimum(rim, np.linalg.norm(p - world([x, y]), axis=1))
    regions[rim < 0.083 * s] = "lower_lid"
    regions[dd < 0.122 * s] = "inner_lid"
    regions[dn < 0.145 * s] = "nose"
    regions[dm < 0.078 * s] = "mouth"
    return regions, corners, world


def _reflection(points, normal, center):
    return points - 2 * ((points - center) @ normal)[:, None] * normal


def _form_plane(p, corners, size):
    """Trimmed mirrored point correspondences, initialized by four ocular landmarks."""
    normal = carve._unit_vectors((corners[-1] - corners[0]) + (corners[2] - corners[1]))
    center = corners.mean(0)
    stride = max(1, len(p) // 4500)
    cloud = p[::stride]
    for _ in range(6):
        signed = (cloud - center) @ normal
        left = np.flatnonzero(signed < -0.01 * size)
        right = np.flatnonzero(signed > 0.01 * size)
        if min(len(left), len(right)) < 12:
            raise ValueError("대칭면 피부 짝 표본 부족")
        reflected = _reflection(cloud[left], normal, center)
        matches = []
        for block in np.array_split(reflected, max(1, len(left) // 120)):
            matches.extend(
                right[
                    np.argmin(np.square(block[:, None] - cloud[right]).sum(2), axis=1)
                ]
            )
        matches = np.array(matches)
        dist = np.linalg.norm(reflected - cloud[matches], axis=1)
        keep = dist <= np.quantile(dist, 0.7)
        a = cloud[left[keep]]
        b = cloud[matches[keep]]
        _, _, vh = np.linalg.svd(b - a, full_matrices=False)
        normal = vh[0] * np.sign(vh[0] @ normal)
        center = np.median((a + b) / 2, axis=0)
    return (
        normal,
        center,
        dict(
            pairs=len(a),
            roll_deg=float(np.degrees(np.arctan2(normal[1], normal[0]))),
            yaw_deg=float(np.degrees(np.arctan2(normal[2], normal[0]))),
            normal=normal.tolist(),
            point=center.tolist(),
            rms=float(
                np.sqrt(
                    np.mean(np.sum((_reflection(a, normal, center) - b) ** 2, axis=1))
                )
            ),
        ),
    )


def _stroke_ends(e, y, liner):
    xs = e["xs"]
    # Extend both corners only where a connected, visible stroke was sampled.
    extra = []
    for j, direction in ((0, -1), (-1, 1)):
        trail = []
        for n in range(1, round(e["span"] * 0.23) + 1):
            x = int(xs[j] + direction * n)
            if not 0 <= x < liner.shape[1]:
                break
            rows = np.flatnonzero(liner[:, x])
            near = y[j] if not trail else trail[-1][1]
            rows = rows[abs(rows - near) < max(3, 0.20 * e["height"])]
            if not len(rows):
                break
            trail.append((x, float(np.median(rows))))
        extra.append(trail)
    return extra


def _rim_plan(data, world, plane, allow):
    from . import texfix as fx

    f = data["features"]
    rings = []
    lengths = []
    ends = []
    missing = 0
    owner = data["owner"]
    skin = (owner >= 0) & (data["labels"][owner.clip(0)] == 1)
    for side, e in enumerate(f["eyes"]):
        xs = e["xs"]
        y = fx._contour(xs, e["top"], True)
        extra = _stroke_ends(e, y, f["liner"])
        coords = [*reversed(extra[0]), *zip(xs, y), *extra[1]]
        points = []
        radius = max(2, round(e["span"] * 0.055))
        for x, h in coords:
            col, row = int(x), int(round(h))
            lo = max(0, col - radius)
            low = max(0, row - radius)
            yy, xx = np.where(skin[low : row + radius + 1, lo : col + radius + 1])
            if len(xx):
                xx += lo
                yy += low
                i = np.argmin((xx - col) ** 2 + (yy - row) ** 2)
                points.append(world([xx[i], yy[i]]))
            else:
                points.append(world([x, h]))
                missing += 1
        points = np.array(points)
        arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
        lengths.append(float(arc[-1]))
        # Reach is measured along the eyelid, independent of the sampled depth jitter.
        ends.append(
            [len(k) / data["scale"] for k in (extra if side == 0 else extra[::-1])]
        )
        if side:
            points = points[::-1]
            arc = arc[-1] - arc[::-1]
        rings.append(
            np.column_stack(
                [np.interp(np.linspace(0, arc[-1], 65), arc, c) for c in points.T]
            )
        )
    reaches = [sum(t) for t in ends]
    donor = int(np.argmax(reaches))
    recipient = 1 - donor
    allow = bool(
        allow and missing == 0 and abs(reaches[0] - reaches[1]) * data["scale"] > 1
    )
    dst = rings[recipient]
    mirror = _reflection(rings[donor], *plane)
    return dict(
        enabled=allow,
        donor=donor,
        recipient=recipient,
        rim=dst,
        goal=mirror,
        lengths=lengths,
        ends=ends,
        missing=missing,
        initial_rms=float(np.sqrt(np.mean(np.sum((mirror - dst) ** 2, axis=1)))),
    )


def _rim_transfer(p, plan, size, neighbors):
    rim = plan["rim"]
    delta = plan["goal"] - rim
    import heapq

    nearest = np.array([np.argmin(np.linalg.norm(p - pt, axis=1)) for pt in rim])
    distances = np.full(len(p), np.inf)
    owner = np.zeros(len(p), int)
    queue = []
    for j, i in enumerate(nearest):
        d = float(np.linalg.norm(p[i] - rim[j]))
        if d < distances[i]:
            distances[i] = d
            owner[i] = j
            heapq.heappush(queue, (d, j, int(i)))
    radius = 0.025 * size
    while queue:
        d, j, i = heapq.heappop(queue)
        if d != distances[i] or d >= radius:
            continue
        for v in neighbors[i]:
            cost = d + np.linalg.norm(p[v] - p[i])
            if cost < radius and cost < distances[v]:
                distances[v] = cost
                owner[v] = j
                heapq.heappush(queue, (cost, j, v))
    w = np.maximum(0, 1 - (distances / radius) ** 2) ** 2
    return w[:, None] * delta[owner], nearest


def _patch_report(surf, field, new, regions, trace):
    p = surf.p
    tri = surf.tri
    old = surf.measure(p, field)
    now = surf.measure(new, field)
    stretch = carve.form_stretch(p, new, tri)
    moved = np.linalg.norm(new - p, axis=1)
    out = {}
    for name in np.unique(regions):
        pts = regions == name
        faces = pts[tri].sum(1) >= 2
        edges = pts[surf.hinges].sum(1) > 0
        area = {}
        for key, (angles, flipped, above, curvature) in (
            ("before", old),
            ("after", now),
        ):
            # The same vertices and the same pre-cut reference are compared twice.
            area[key] = dict(
                protruding=int((above & pts).sum()),
                reversed=int((faces & flipped).sum()),
                over30=int((edges & (angles > 30)).sum()),
                over45=int((edges & (angles > 45)).sum()),
                curvature_deg=float(curvature[edges].mean()) if edges.any() else None,
            )
        area.update(
            vertices=int(pts.sum()),
            detected_wing=int((field["wing"] & pts).sum()),
            moved=int(np.count_nonzero(moved[pts])),
            max_move=float(moved[pts].max(initial=0)),
            max_uv_stretch=float(stretch[pts[tri].any(1)].max(initial=1)),
        )
        out[str(name)] = area
    return dict(
        regions=out,
        steps=trace,
        moved=int(np.count_nonzero(moved)),
        protected_max=float(moved[surf.lock].max(initial=0)),
        max_uv_stretch=float(stretch.max(initial=1)),
    )


def _write_form(material, path, new, base):
    from ..glb import _node_matrix

    doc = material.doc
    nodes = doc.get("nodes", [])
    if (
        len(nodes) != 1
        or nodes[0].get("mesh") != 0
        or len(doc["meshes"]) != 1
        or len(doc["meshes"][0]["primitives"]) != 1
    ):
        raise ValueError("단일 정지 얼굴 노드와 프리미티브가 필요하다")
    prim = doc["meshes"][0]["primitives"][0]
    matrix = _node_matrix(nodes[0])
    attrs = prim["attributes"]
    if "TANGENT" in attrs:
        raise ValueError("명시적 탄젠트가 있는 얼굴의 기저 재계산이 필요하다")
    binary = bytearray(material.binary)

    def buffer(name):
        acc = doc["accessors"][attrs[name]]
        bv = doc["bufferViews"][acc["bufferView"]]
        if acc["type"] != "VEC3" or acc["componentType"] != 5126 or "sparse" in acc:
            raise ValueError("조밀한 float32 얼굴 속성이 필요하다")
        return np.ndarray(
            (acc["count"], 3),
            dtype="<f4",
            buffer=binary,
            offset=bv.get("byteOffset", 0) + acc.get("byteOffset", 0),
            strides=(bv.get("byteStride", 12), 4),
        )

    old = material.mesh.positions
    change = np.any(old != new, axis=1)
    pos = buffer("POSITION")
    local = np.linalg.inv(matrix[:3, :3])
    pos[change] = (new[change] - matrix[:3, 3]) @ local.T
    acc = doc["accessors"][attrs["POSITION"]]
    acc["min"] = pos.min(0).tolist()
    acc["max"] = pos.max(0).tolist()
    if "NORMAL" in attrs and change.any():
        tri = material.mesh.faces

        # Apply the change of geometric normal to the authored split normal.
        def smooth(points):
            verts, idx = np.unique(old, axis=0, return_inverse=True)
            idx = idx.ravel()
            q = points[tri]
            n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
            summed = np.zeros_like(verts)
            for j in idx[tri].T:
                np.add.at(summed, j, n)
            return carve._unit_vectors(summed)[idx]

        a, b = smooth(old), smooth(new)
        turn = np.cross(a, b)
        cos = (a * b).sum(1)
        update = np.linalg.norm(turn, axis=1) > 1e-10
        normal = buffer("NORMAL")
        src = carve._unit_vectors(normal[update] @ local)
        axis = turn[update]
        result = (
            src
            + np.cross(axis, src)
            + np.cross(axis, np.cross(axis, src))
            / np.maximum(1e-9, 1 + cos[update, None])
        )
        normal[update] = carve._unit_vectors(result @ matrix[:3, :3])
    material.binary = bytes(binary)
    material.save(path, base, material.orm)


def _lid_finish(material, data, ref, rf, plan, plane):
    from . import texfix as fx

    f = data["features"]
    view = data["view"]
    pic = data["pic"]
    mask, desired, _ = fx._lid_paint(pic, f, ref, rf)
    candidate = np.zeros_like(mask)
    target = np.zeros_like(pic)
    y = np.arange(len(pic))[:, None]
    for e, re in zip(f["eyes"], rf["eyes"]):
        xs = e["xs"]
        bottom = e["bottom"]
        scale = re["span"] / e["span"]
        u = np.linspace(re["xs"][0], re["xs"][-1], len(xs))
        v = np.interp(u, re["xs"], re["bottom"]) + (y - bottom) * scale
        target[:, xs] = ref[
            np.rint(v).astype(int).clip(0, len(ref) - 1), np.rint(u).astype(int)
        ]
        region = (y >= bottom - 1) & (y <= bottom + 0.25 * e["height"])
        # Retain deliberate brown pigment from the reference. Only dirty dark
        # skin lacking counterpart in the drawing is repainted.
        too_dark = (fx.lum(pic[:, xs]) < 0.7 * fx.lum(target[:, xs])) & (
            fx.lum(target[:, xs]) - fx.lum(pic[:, xs]) > 0.10
        )
        candidate[:, xs] = mask[:, xs] & region & too_dark
    before = candidate.copy()
    if candidate.any():
        # The old raster may still have dark pigment on a shared bilinear
        # footprint. Restore drawing-relative brightness using adjacent skin.
        clear = fx.inpaint(
            pic,
            candidate,
            fx.skin_pixels(pic) & ~(f["opening"] | f["liner"] | f["brow"]),
        )
        color = np.minimum(clear, target)
        desired[candidate] = np.maximum(desired[candidate], color[candidate])
    if plan["enabled"]:
        receiver = f["eyes"][plan["recipient"]]
        # Include the projected donor tip beyond the old opening. Erase any
        # unmatched receiver pigment by sampling its reflected donor skin.
        center = (data["p"].min(0) + data["p"].max(0)) / 2
        half = (len(pic) - 1) / 2
        s = data["scale"]
        shade = np.zeros_like(mask)
        for path in (plan["rim"], plan["goal"]):
            screen = (path - center) * [s, -s, s] + [half, half, 0]
            for a, b in zip(screen, screen[1:]):
                x, y = (
                    np.rint(
                        np.linspace(
                            a[:2], b[:2], max(2, int(np.linalg.norm(b[:2] - a[:2])) + 2)
                        )
                    )
                    .astype(int)
                    .T
                )
                shade[y.clip(0, len(pic) - 1), x.clip(0, len(pic) - 1)] = True
        shade = fx.grow(shade, max(2, round(receiver["height"] * 0.23)))
        ys, xs = np.where(shade & view.valid)
        # Sample only first-hit donor skin after reflection. Do not copy eyeball lighting.
        pts = center + np.column_stack((xs - half, half - ys, view.depth[ys, xs])) / s
        mir = _reflection(pts, *plane)
        screen = (mir - center) * [s, -s, s] + [half, half, 0]
        xx, yy = np.rint(screen[:, :2]).astype(int).T
        xx = xx.clip(0, pic.shape[1] - 1)
        yy = yy.clip(0, len(pic) - 1)
        donor_face = data["owner"][yy, xx]
        good = (donor_face >= 0) & (data["labels"][donor_face.clip(0)] == 1)
        good &= abs(view.depth[yy, xx] - screen[:, 2]) < 0.025 * data["size"] * s
        good &= ~(f["opening"] | data["hair"] | f["brow"])[yy, xx]
        desired[ys[good], xs[good]] = pic[yy[good], xx[good]]
        candidate[ys[good], xs[good]] = True
    owner = data["owner"]
    skin = (owner >= 0) & (data["labels"][owner.clip(0)] == 1)
    protect = f["opening"] | f["iris"] | f["white"] | f["brow"] | data["hair"] | ~skin
    candidate &= ~protect
    guard = protect | ~fx.grow(candidate, 3)
    upper = candidate & ~before
    out = (
        view.project(material.base, upper, desired, guard)
        if upper.any()
        else material.base.copy()
    )
    # Interpolate an additive correction on the lower lid: an absolute colour
    # splat can darken a light atlas neighbour even when the first hit is dark.
    delta = (desired.astype(int) - pic).clip(0, 255).astype(np.uint8)
    increment = view.project(np.zeros_like(out), candidate & before, delta, guard)
    out = (out.astype(int) + increment).clip(0, 255).astype(np.uint8)
    preview = view.render(out)
    subset = before & skin & ~protect
    if subset.any():
        keys, weights = view.footprint(material.base.shape)
        protected = guard[view.valid]
        locked = np.zeros(out.shape[:2], bool).ravel()
        locked[keys[protected][weights[protected] > 0]] = True
        # Bound the inverse filter by observed lower-ribbon pigments so a
        # dark frontal sample cannot create a white streak at an oblique angle.
        fitted = view.match_visible(
            out.copy(), subset, desired, locked, np.zeros_like(mask), bounded=True
        )
        sampled = view.render(fitted)
        if (
            np.abs(sampled[subset].astype(float) - target[subset]).mean()
            < np.abs(preview[subset].astype(float) - target[subset]).mean()
            and not ((sampled != pic).any(2) & guard).any()
        ):
            out, preview = fitted, sampled
    changed = (preview != pic).any(2)

    def loss(im):
        if not subset.any():
            return 0.0
        return float(np.maximum(0, fx.lum(target[subset]) - fx.lum(im[subset])).mean())

    ok = not (changed & guard).any() and loss(preview) <= loss(pic)
    return (out if ok else material.base), dict(
        applied=bool(ok and changed.any()),
        before=loss(pic),
        after=loss(preview) if ok else loss(pic),
        samples=int(subset.sum()),
        protected_pixels_changed=int((changed & guard).sum()) if ok else 0,
        atlas_texels=int((out != material.base).any(2).sum()) if ok else 0,
    )


def faceform(stage):
    from . import texsurface as ts

    source = (
        stage.asset(stage.options["model"])
        if "model" in stage.options
        else stage.previous("texfix") / "fixed.glb"
    )
    if "model" in stage.options and stage.options.get("source"):
        raise ValueError("모델 키와 선행 판 중 하나를 선택한다")
    with Image.open(stage.asset(stage.options.get("target_image", "approved"))) as im:
        ref = np.array(im.convert("RGB"))
    material = ts.Material(source)
    d = _surface_input(material, ref)
    p = d["p"]
    tri = d["tri"]
    labels = d["labels"]
    size = d["size"]
    regions, corners, world = _landmarks(d)
    skinids = np.unique(tri[labels == 1])
    normal, center, plane = _form_plane(p[skinids], corners, size)
    from . import texfix as fx

    drawing = d["drawing"]
    ends = []
    for side, e in enumerate(drawing["eyes"]):
        ext = _stroke_ends(e, fx._contour(e["xs"], e["top"], True), drawing["liner"])
        ends.append([len(trail) for trail in (ext if side == 0 else ext[::-1])])
    decision = carve.form_drawing(drawing["eyes"], ends)
    compatible = decision["mirror"] and plane["rms"] < 0.012 * size
    plan = _rim_plan(d, world, (normal, center), compatible)
    result = p.copy()
    reports = {}
    for label, name in ((1, "skin"), (2, "eye")):
        faces = tri[labels == label]
        ids, local = np.unique(faces, return_inverse=True)
        if not len(ids):
            raise ValueError("이어진 얼굴 부위를 찾을 수 없다")
        pts = p[ids]
        group = regions[ids].copy() if label == 1 else np.full(len(ids), "eyeball")
        lock = np.isin(group, ["nose", "mouth"])
        # Shared vertices of disconnected fans or bordering another tissue cannot move.
        lock |= np.isin(ids, np.unique(tri[labels != label]))
        if label == 1:
            # A mixed boundary face can win the skin vote even though a corner
            # carries the pupil. Its frontal coordinates also belong to the eye.
            lock |= np.isin(ids, d["opening_vertices"])
        surf = carve.FormPatch(pts, local.reshape(-1, 3), size, label == 2, lock)
        field = surf.targets()
        shift, near = _rim_transfer(pts, plan, size, surf.nb)
        donor = _reflection(plan["goal"], normal, center)
        other = np.array([np.argmin(np.linalg.norm(pts - pt, axis=1)) for pt in donor])

        def symmetry(q):
            delta = _reflection(q[other], normal, center) - q[near]
            return float(np.sqrt(np.mean(np.square(delta).sum(1))))

        if label == 1 and plan["enabled"]:
            unmirrored = field["target"].copy()
            field["target"] += shift
            field["target"][surf.lock] = pts[surf.lock]

        def correct_symmetry(proposal, previous, allowed, step):
            # Project only the excess mirror error out of this small step.
            # Paired corners can then move together without pinning the whole rim.
            limit = len(other) * symmetry(previous) ** 2
            for _ in range(4):
                residual = _reflection(proposal[other], normal, center) - proposal[near]
                excess = np.square(residual).sum() - limit
                if excess <= 0:
                    break
                grad = np.zeros_like(proposal)
                np.add.at(grad, near, -residual)
                np.add.at(
                    grad, other, residual - 2 * (residual @ normal)[:, None] * normal
                )
                grad[~allowed] = 0
                if label == 2:
                    grad[:, :2] = 0
                proposal -= 0.505 * excess / max(1e-18, np.square(grad).sum()) * grad
                move = proposal - previous
                proposal[:] = (
                    previous
                    + move
                    * np.minimum(
                        1, step / np.maximum(1e-20, np.linalg.norm(move, axis=1))
                    )[:, None]
                )

        after, steps = surf.advance(
            field, symmetry, np.unique(np.r_[near, other]), correct_symmetry, group
        )
        if (
            label == 1
            and plan["enabled"]
            and not (
                symmetry(after) < symmetry(pts) - 1e-7 * size
                or symmetry(after) < 0.002 * size
            )
        ):
            field["target"] = unmirrored
            plan["enabled"] = False
            after, steps = surf.advance(
                field, symmetry, np.unique(np.r_[near, other]), correct_symmetry, group
            )
        if label == 1 and not plan["enabled"] and np.any(group == "inner_lid"):
            # The canthus may share a steep collar with the lower lid. Give the
            # folded strip its own first pass before allocating motion to the face.
            # Both trajectories use the same fitted surface and acceptance limits.
            local_field = field.copy()
            band = group == "inner_lid"
            for _ in range(2):
                band[surf.edges[band[surf.edges].any(1)].ravel()] = True
            local_field["target"] = surf.unfold_patch(field, band)
            sym_ids = np.unique(np.r_[near, other])
            corner, local_steps = surf.advance(
                local_field, symmetry, sym_ids, correct_symmetry, group
            )
            candidate, finish = surf.advance(
                field, symmetry, sym_ids, correct_symmetry, group, start=corner
            )
            inner = (group[surf.tri] == "inner_lid").sum(1) >= 2

            def quality(q):
                _, reverse, above, variation = surf.measure(q, field)
                return (
                    np.count_nonzero(reverse & inner),
                    np.count_nonzero(above & (group == "inner_lid")),
                    reverse.sum(),
                    variation.mean(),
                )

            if quality(candidate) < quality(after):
                after = candidate
                steps = [dict(x, phase="안쪽 끝") for x in local_steps] + [
                    dict(x, phase="얼굴 전체") for x in finish
                ]
        result[ids] = after
        reports[name] = _patch_report(surf, field, after, group, steps)
        reports[name]["rim_pair_rms"] = [symmetry(pts), symmetry(after)]
    rms = reports["skin"]["rim_pair_rms"]
    plan["enabled"] = bool(
        plan["enabled"] and (rms[1] < rms[0] - 1e-7 * size or rms[1] < 0.002 * size)
    )
    base, texture = _lid_finish(material, d, ref, d["drawing"], plan, (normal, center))
    out = stage.slot / "formed.glb"
    _write_form(material, out, result[d["inv"]], base)
    saved = ts.Material(out)
    m = material.mesh
    if (
        not np.array_equal(saved.mesh.faces, m.faces)
        or not np.array_equal(saved.mesh.uv, m.uv)
        or not np.array_equal(saved.orm, material.orm)
        or not np.array_equal(saved.base, base)
        or not np.allclose(
            saved.mesh.positions, result[d["inv"]], rtol=0, atol=1e-6 * size
        )
    ):
        raise ValueError("내보낸 면·UV·재질 지도 대조 실패")
    pic = d["pic"].copy()
    for label, color in ((1, [222, 156, 117]), (2, [95, 181, 218])):
        vis = (d["owner"] >= 0) & (labels[d["owner"].clip(0)] == label)
        pic[vis] = 0.45 * pic[vis] + 0.55 * np.array(color)
    Image.fromarray(pic).save(stage.slot / "parts.png")
    outside = [
        v
        for k, v in reports["skin"]["regions"].items()
        if k not in ("nose", "mouth", "chin", "cheek", "jaw")
    ]
    inner = reports["skin"]["regions"].get("inner_lid", {})
    cleared = bool(
        inner and inner["after"]["reversed"] == 0 and inner["after"]["protruding"] == 0
    )
    eye_ids = np.union1d(np.unique(tri[labels == 2]), d["opening_vertices"])
    return dict(
        source=source.name,
        drawing=decision,
        plane=plane,
        mirror_permitted=bool(compatible),
        inner_wing_cleared=cleared,
        quality="안쪽 끝 수치 통과 · 렌더 확인 필요"
        if cleared
        else "부분 · 안쪽 끝 접힘 남음",
        eye_frontal_drift=float(np.abs((result - p)[eye_ids, :2]).max()),
        mirror_applied=bool(plan["enabled"]),
        rim_lengths=plan["lengths"],
        longer_side=plan["donor"],
        terminal_reach=plan["ends"],
        rim_skin_misses=plan["missing"],
        regions=reports,
        outside_protrusions=[
            sum(v[k]["protruding"] for v in outside) for k in ("before", "after")
        ],
        texture=texture,
        uv_exact=True,
        hair_or_unclassified_move=float(
            np.linalg.norm(
                (result - p)[np.unique(tri[~np.isin(labels, [1, 2])])], axis=1
            ).max(initial=0)
        ),
        head_height=float(size),
        strain_limit=carve.FORM_MAX_STRETCH,
    )
