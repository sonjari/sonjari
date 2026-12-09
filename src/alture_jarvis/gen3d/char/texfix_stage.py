# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Apply independently verified face texture proposals and publish the atlas receipt."""

import numpy as np
from PIL import Image
from . import texfix as fx, texsurface, parts, sheet


def side_votes(side, front, atlas, mask, desired):
    x, y = np.rint(side.front[:, :2]).astype(int).T
    h, w = mask.shape
    inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    x = x.clip(0, w - 1)
    y = y.clip(0, h - 1)
    behind = front.depth[y, x] - side.front[:, 2]
    ids, weights = side.footprint(atlas.shape)
    side_rgb = side.render(atlas)[side.valid].astype(float)
    neutral = (np.ptp(side_rgb, axis=1) < 42) & (fx.lum(side_rgb) > 0.40)
    valid = inside & neutral & (behind >= 0) & (behind <= 0.03 * h)
    keep = valid & mask[y, x]
    radius = max(1, round(np.sqrt(mask.sum()) * 0.2))
    # The side wall may lie just behind the front rim. Require first-hit side
    # visibility, neutral pigment and texels unused by the entire front view.
    near = valid & ~mask[y, x] & fx.grow(mask, radius)[y, x] & (behind > 0.002 * h)
    direct = ids[keep], weights[keep], desired[y[keep], x[keep]]
    if not near.any():
        return direct
    fi, fw = front.footprint(atlas.shape)
    visible = np.zeros(atlas.shape[:2], bool).ravel()
    visible[fi[fw > 0]] = True
    indices = np.flatnonzero(near)
    eligible = (~visible[ids[indices]]) & (weights[indices] > 0)
    rows = eligible.any(1)
    indices, eligible = indices[rows], eligible[rows]
    colors = []
    for i in indices:
        row, col = y[i], x[i]
        ymin, xmin = max(0, row - radius), max(0, col - radius)
        ys, xs = np.where(mask[ymin : row + radius + 1, xmin : col + radius + 1])
        ys += ymin
        xs += xmin
        j = np.argmin((ys - row) ** 2 + (xs - col) ** 2)
        colors.append(desired[ys[j], xs[j]])
    return (
        np.concatenate((direct[0], ids[indices])),
        np.concatenate((direct[1], weights[indices] * eligible)),
        np.concatenate((direct[2], np.asarray(colors).reshape(-1, 3))),
    )


def raster_lid(
    stage,
    path,
    material,
    view,
    atlas,
    mask,
    desired,
    guard,
    f,
    coverage,
    guide,
    original,
):
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from .pipeline import blender

    found = (
        blender.find_blender() if not stage.exe else {"found": True, "exe": stage.exe}
    )
    if not found["found"]:
        raise ValueError(
            "gen_3d_blender로 눈꺼풀 곡선 투영용 블렌더 설치 상태를 확인하세요."
        )
    boxes = []
    for side, eye in enumerate(f["eyes"]):
        half = np.arange(mask.shape[1]) < np.mean(fx.eye_points(f)[:, 0])
        y, x = np.where(mask & (half if side == 0 else ~half))
        if len(x):
            boxes.append(
                [int(x.min()), int(y.min()), int(x.max() + 1), int(y.max() + 1)]
            )
    ids, ws = view.footprint(atlas.shape)
    lock = guard[view.valid]
    locked = np.zeros(atlas.shape[:2], bool).ravel()
    locked[ids[lock][ws[lock] > 0]] = True
    lo, hi = material.mesh.bbox
    mid = (lo + hi) / 2
    with TemporaryDirectory(prefix="lid_raster_") as folder:
        source = Path(folder) / "stroke.npz"
        dest = Path(folder) / "texels.npz"
        np.savez(
            source, atlas=atlas, desired=desired, mask=mask & ~guard, locked=locked
        )
        result = blender.run_script(
            "char_color.py",
            dict(
                input=str(path),
                lid_raster=str(source),
                result_texels=str(dest),
                boxes=boxes,
                target=[float(mid[0]), float(-mid[2]), float(mid[1])],
                span=float(hi[1] - lo[1]),
            ),
            exe=found["exe"],
        )
        if not result["ok"] or result["rc"]:
            raise ValueError(result.get("error", "눈꺼풀 곡선 투영 실패"))
        # Include bilinear contributors bordering a UV island even when their
        # centres fall outside its last triangle (texture filtering uses them).
        candidate = view.project(atlas, mask, desired, guard)
        with np.load(dest) as data:
            candidate.reshape(-1, 3)[data["ids"]] = data["rgb"]
            painted = len(data["ids"])
    candidate = view.match_visible(
        candidate, mask & ~guard, desired, locked, coverage, bounded=True
    )
    # Adjacent protected hair/sclera can share every contributing texel with a
    # skin pixel. Keep its original pigment and report the unavoidable footprint.
    peak = atlas.copy()
    peak.reshape(-1, 3)[~locked] = 255
    immutable_dark = (
        mask & (fx.lum(view.render(peak)) < 0.30) & (fx.lum(original) < 0.30)
    )
    for _ in range(3):
        pic = view.render(candidate)
        unexpected = (
            guide["zone"]
            & (guide["rgb"].max(2) >= 60)
            & (original.max(2) >= 60)
            & (pic.max(2) < 60)
        )
        specks = np.zeros_like(mask)
        for ys, xs in fx.clusters((fx.lum(pic) < 0.30) & f["band"]):
            if len(xs) < max(
                2, round(np.mean([e["span"] for e in f["eyes"]]) ** 2 * 0.001)
            ):
                specks[ys, xs] = (fx.lum(desired[ys, xs]) > 0.34) & (
                    coverage[ys, xs] < 0.35
                )
        repair = (unexpected | specks) & mask & ~(guard | immutable_dark)
        if not repair.any():
            break
        corrected = np.maximum(desired, pic).copy()
        delta = (62 - corrected.max(2).astype(int)).clip(0)
        corrected[unexpected] = np.clip(
            corrected[unexpected].astype(int) + delta[unexpected, None], 0, 255
        )
        candidate = view.match_visible(candidate, repair, corrected, locked, coverage)
    return candidate, painted, immutable_dark


def serialize_edits(items):
    return [
        dict(
            kind=e["kind"],
            description=e["description"],
            area=len(e["x"]),
            box=[
                int(e["x"].min()),
                int(e["y"].min()),
                int(e["x"].max()),
                int(e["y"].max()),
            ],
        )
        for e in items
    ]


def run(stage):
    asset = stage.asset
    path = asset(stage.options.get("model", "head"))
    if stage.options.get("source"):
        prior = stage.previous("carve")
        from json import loads

        status = loads((prior / "metrics.json").read_text(encoding="utf8"))
        if not status.get("target_met"):
            raise ValueError("목표를 통과한 턱 판이 필요하다")
        path = prior / "carved.glb"
    with Image.open(asset(stage.options.get("input_image", "front"))) as im:
        base = np.array(im.convert("RGB"))
    with Image.open(asset(stage.options["target_image"])) as im:
        goal = np.array(im.convert("RGB"))
    material = texsurface.Material(path)
    if stage.options.get("source"):
        baked = texsurface.Material(asset(stage.options.get("model", "head")))
        a, b = baked.mesh, material.mesh
        if (
            a.faces.shape != b.faces.shape
            or not np.allclose(a.uv[a.faces], b.uv[b.faces], rtol=0, atol=1e-6)
            or not np.array_equal(baked.base, material.base)
            or not np.array_equal(baked.orm, material.orm)
        ):
            raise ValueError("턱 판과 굽기 입력의 UV 또는 텍스처가 다르다")
    size = max(256, min(1024, max(base.shape[:2])))
    view = texsurface.View(material.mesh, size)
    atlas = material.base.copy()
    original = view.render(atlas)
    for name, pic in (("before", original), ("target", goal)):
        Image.fromarray(pic).save(stage.slot / (name + ".png"))
    bf, gf, f = (
        fx.features(base, drawing=True),
        fx.features(goal, drawing=True),
        fx.features(original),
    )
    edits = fx.differences(base, goal, bf)
    rgba = Image.fromarray(original).convert("RGBA")
    rgba.putalpha(Image.fromarray(view.valid))
    pm = parts.masks(rgba)
    crown = np.zeros_like(view.valid)
    eye_y = fx.eye_points(f)[:, 1].min()
    for ys, xs in fx.clusters(pm["hair"]):
        if ys.min() < eye_y - min(e["height"] for e in f["eyes"]):
            crown[ys, xs] = True
    hair = crown & ~(f["opening"] | f["liner"] | f["brow"] | fx.grow(f["lower"], 1))
    qa = original.copy()
    qa[hair] = [144, 126, 208]
    qa[f["brow"]] = [246, 110, 130]
    qa[f["white"]] = [100, 188, 230]
    qa[f["iris"]] = [50, 130, 90]
    Image.fromarray(qa).save(stage.slot / "parts.png")
    guide = fx.lid_reference(original, f, goal, gf)
    lid_error = None
    try:
        lid_mask, lid_image, lid_alpha = fx._lid_paint(original, f, goal, gf)
    except ValueError as exc:
        lid_error = str(exc)
        lid_mask = np.zeros(view.valid.shape, bool)
        lid_image = original
        lid_alpha = np.zeros(view.valid.shape)

    # The approved lower lid can contain intentional intermittent fine strokes.
    # Count raw fragments too. Only ink on a source-supported dark arc is exempt
    # from the speck gate; off-curve islands still count before and after.
    visible_liner = f["liner"].copy()
    supported_ink = fx.grow(lid_alpha > 0.35, 1)
    immutable_dark = np.zeros_like(supported_ink)

    def unexplained_blobs(pic, curve_visible=False):
        if not curve_visible:
            return fx.small_blobs(pic, f)
        limit = max(2, round(np.mean([e["span"] for e in f["eyes"]]) ** 2 * 0.001))
        return sum(
            len(y) < limit and not np.all(supported_ink[y, x] | immutable_dark[y, x])
            for y, x in fx.clusters((fx.lum(pic) < 0.30) & f["band"])
        )

    before_blobs = unexplained_blobs(original)
    bins = fx.height_bins(f)
    target_levels = fx.white_levels(goal, fx.height_bins(gf))
    stroke, zone = fx.brow_stroke(f, gf)
    desired_midpoint = fx.eye_points(gf)
    eye_map = fx.register(desired_midpoint, fx.eye_points(f))
    receipt = dict(
        differences=serialize_edits(edits),
        eye_points_drawing=desired_midpoint.tolist(),
        eye_points_mesh=fx.eye_points(f).tolist(),
        alignment_residual=np.linalg.norm(
            eye_map(desired_midpoint) - fx.eye_points(f), axis=1
        ).tolist(),
        items={},
        target_white=target_levels.tolist(),
        baseline_blobs=before_blobs,
        prior_touches=len(stage.data["touches"]),
        source=stage.options.get("source"),
    )
    unit = eye_map([[0, 0], [1, 0]])
    receipt["drawing_scale"] = float(np.linalg.norm(unit[1] - unit[0]))
    receipt["drawing_lids"] = []
    for side, eye in enumerate(gf["eyes"]):
        samples = {}
        for key, upper in (("upper", True), ("lower", False)):
            profile = fx._lid_profile(goal, gf, eye, upper)
            if profile is None:
                samples[key] = None
                continue
            indices = np.searchsorted(profile["phase"], np.linspace(0, 1, 9)).clip(
                0, len(profile["phase"]) - 1
            )
            outer = 0 if side == 0 else -1
            shoulder = indices[1 if side == 0 else -2]
            samples[key] = dict(
                arc_fraction=np.linspace(0, 1, 9).tolist(),
                vertical_width_px=profile["width"][indices].tolist(),
                core_rgb=profile["core"][indices].tolist(),
                edge_rgb=profile["edge"][indices].tolist(),
                fade_px=list(map(int, profile["fade"])),
                outer_rise_px=float(
                    profile["curve"][shoulder] - profile["curve"][outer]
                ),
            )
        samples["branches"] = (
            fx.lid_branches(goal, gf, eye, side) if samples["upper"] else []
        )
        receipt["drawing_lids"].append(samples)
    changes = {}
    allowed_total = np.zeros(view.valid.shape, bool)
    previous = original.copy()
    chroma = np.ptp(original.astype(float), axis=2)
    peak = original.max(2)
    pigment = (
        f["band"]
        & (original[:, :, 1] > original[:, :, 0])
        & (chroma > 0.2 * peak)
        & (peak > 0.15 * 255)
    )
    iris = f["iris"] | pigment

    def stats(pic, curve_visible=False):
        return dict(
            forks=fx.fork_count(
                pic,
                stroke,
                zone & ~hair,
                f["liner"] | ((lid_alpha > 0.35) & curve_visible),
            ),
            blobs=unexplained_blobs(pic, curve_visible),
            raw_dark_fragments=fx.small_blobs(pic, f),
            gaps=fx.lid_measure(pic, f, goal, gf)["gaps"],
            white_error=float(np.max(abs(fx.white_levels(pic, bins) - target_levels))),
            iris99=float(
                np.percentile(abs(pic.astype(int) - original).max(2)[iris], 99) / 255
            ),
        )

    target_stripe = fx.stripe(goal, gf)[0]
    receipt["target_stripe"] = target_stripe
    receipt["before"] = stats(original)
    completed = set()
    uncertain = np.zeros(view.valid.shape, bool)
    for item in edits:
        if item["kind"] == "확인":
            xy = np.rint(eye_map(np.column_stack((item["x"], item["y"])))).astype(int)
            ok = (xy >= 0).all(1) & (xy < np.array(view.valid.shape[::-1])).all(1)
            uncertain[xy[ok, 1], xy[ok, 0]] = True
    matched = fx.matching_parts(original, f, goal, gf)
    side_views = []
    for kind in ("liner", "brow", "skin", "mouth", "white"):
        entry = {}
        receipt["items"][kind] = entry
        try:
            if kind == "brow":
                mask, desired = fx.brow_proposal(
                    previous, {**f, "liner": visible_liner}, goal, gf
                )
                protected = f["opening"] | visible_liner
            elif kind == "liner":
                if lid_error:
                    raise ValueError(lid_error)
                mask, desired, coverage = lid_mask, lid_image, lid_alpha
                protected = f["white"] | f["iris"]
            elif kind == "white":
                mask, desired = fx.sclera_proposal(previous, f, goal, gf)
                protected = f["brow"] | f["liner"] | f["lower"]
                side_views = [
                    texsurface.View(material.mesh, size, a) for a in (-35, 35)
                ]
            elif kind == "skin":
                mask, desired, entry["marks"] = fx.marks(
                    previous, f, base, bf, goal, gf, edits
                )
                protected = fx.grow(
                    f["opening"] | f["brow"] | f["liner"] | f["lower"], 1
                )
            else:
                if not any(e["kind"] == "mouth" for e in edits):
                    entry["status"] = "그림 차이 없음"
                    continue
                mask, desired, shift = fx.mouth_proposal(
                    previous, f, base, bf, goal, gf
                )
                entry["requested_shift"] = shift.tolist()
                protected = f["band"]
            mask = mask & ~hair & ~iris
            guard = ~fx.grow(mask, 2) | protected | iris | hair | uncertain | matched
            if not np.any((desired != previous)[mask]) or np.array_equal(
                original, goal
            ):
                entry["status"] = "변화 없음"
                continue
            candidate = atlas.copy()
            pic = previous
            for iteration in range(5 if kind == "white" else 1):
                extra = None
                if kind == "white":
                    _, desired = fx.sclera_proposal(pic, f, goal, gf)
                    votes = [
                        side_votes(s, view, candidate, mask, desired)
                        for s in side_views
                    ]
                    extra = tuple(np.concatenate(v) for v in zip(*votes))
                    entry["side_samples"] = len(extra[0])
                    fi, fw = view.footprint(atlas.shape)
                    visible = fi[fw > 0]
                    side_only = np.setdiff1d(extra[0][extra[1] > 0], visible)
                if kind == "liner":
                    candidate, entry["blender_uv_texels"], immutable_dark = raster_lid(
                        stage,
                        path,
                        material,
                        view,
                        candidate,
                        mask,
                        desired,
                        guard,
                        f,
                        coverage,
                        guide,
                        original,
                    )
                    entry["locked_dark_edge_pixels"] = int(
                        (immutable_dark & mask).sum()
                    )
                else:
                    candidate = view.project(candidate, mask, desired, guard, extra)
                pic = view.render(candidate)
                if (
                    kind != "white"
                    or np.max(abs(fx.white_levels(pic, bins) - target_levels))
                    <= 1 / 255
                ):
                    break
            if kind == "mouth":
                old_x, _ = fx.mouth_trace(previous, f)
                # Invert the small bilinear attenuation of thin corners. Reproject
                # only their translated columns, preserving the better trial.
                residual = np.zeros_like(desired, dtype=float)
                for _ in range(4):
                    observed = fx.mouth_trace(pic, f)
                    if observed is not None and np.array_equal(
                        old_x[[0, -1]], observed[0][[0, -1]]
                    ):
                        break
                    residual += desired.astype(float) - pic
                    corrected = (
                        np.rint(desired + residual).clip(0, 255).astype(np.uint8)
                    )
                    candidate = view.project(candidate, mask, corrected, guard)
                    pic = view.render(candidate)
            if kind == "brow":
                ids, weights = view.footprint(atlas.shape)
                keep = guard[view.valid]
                locked = np.zeros(atlas.shape[:2], bool).ravel()
                locked[ids[keep][weights[keep] > 0]] = True
                candidate = view.match_visible(
                    candidate, mask & ~guard, desired, locked, stroke, bounded=True
                )
                pic = view.render(candidate)
                target_tone = fx.brow_tone(goal, gf)
                brush = {**f, "brow": stroke}
                tone = fx.brow_tone(pic, brush)
                if tone and target_tone:
                    target_ratio = np.asarray(target_tone["rgb_ratio"])
                    for _ in range(4):
                        corrected = fx.match_brow_ratio(pic, stroke, tone, target_tone)
                        trial = view.project(candidate, stroke, corrected, guard)
                        preview = view.render(trial)
                        new_tone = fx.brow_tone(preview, brush)
                        if np.linalg.norm(
                            new_tone["rgb_ratio"] - target_ratio
                        ) >= np.linalg.norm(tone["rgb_ratio"] - target_ratio):
                            break
                        candidate, pic, tone = trial, preview, new_tone
                for _ in range(8):
                    count, ridge = fx.fork_mask(
                        pic,
                        stroke,
                        zone & ~hair,
                        f["liner"] | ((lid_alpha > 0.35) & ("liner" in completed)),
                    )
                    if count == 0:
                        break
                    fix = fx.grow(ridge, 2) & mask & ~stroke & ~guard
                    repaired = fx.inpaint(
                        pic,
                        fix,
                        fx.skin_pixels(pic) & ~fx.grow(stroke, 1) & ~f["liner"],
                    )
                    # A dark valley can itself satisfy the skin-colour test.
                    # Restore at least the interpolated brightness of its flanks.
                    ys, xs = np.where(ridge & fix)
                    radius = max(1, round(np.sqrt(stroke.sum()) * 0.09))
                    a = pic[(ys - radius).clip(0, len(pic) - 1), xs].astype(float)
                    b = pic[(ys + radius).clip(0, len(pic) - 1), xs]
                    repaired[ys, xs] = np.maximum(
                        repaired[ys, xs], np.rint((a + b) * 0.5)
                    )
                    candidate = view.project(candidate, fix, repaired, guard)
                    # A narrow valley straddling a UV boundary can survive the
                    # forward splat. Solve for its editable filter contributors.
                    candidate = view.match_visible(
                        candidate, fix, repaired, locked, ridge
                    )
                    pic = view.render(candidate)
            measured = stats(pic, kind == "liner" or "liner" in completed)
            changed = np.any(previous != pic, axis=2)
            checks = {k: measured[k] for k in ("iris99", "blobs")}
            checks["protected"] = int((changed & guard).sum())
            if "liner" in completed or kind == "liner":
                checks["gaps"] = measured["gaps"]
            if "brow" in completed or kind == "brow":
                checks["forks"] = measured["forks"]
            if kind == "white":
                entry["side_only_changed"] = int(
                    np.any(candidate != atlas, axis=2).ravel()[side_only].sum()
                )
                checks["white_error"] = measured["white_error"]
                checks["stripe_excess"] = fx.stripe(pic, f)[0] - target_stripe
            ink_test = fx.dark_receipt(original, pic, guide)
            entry["new_dark"] = ink_test
            reasons = fx.failures(checks, before_blobs)
            if not ink_test["accepted"]:
                reasons.append("목표에 없는 새 검은 덩어리")
            if kind == "liner":
                touched = changed & f["opening"]
                entry["opening_pixels"] = int(touched.sum())
                entry["opening_limit"] = max(
                    1, int(np.ceil(f["opening"].sum() * 0.005))
                )
                entry["opening_peak"] = int(
                    abs(previous.astype(int) - pic).max(2)[touched].max(initial=0)
                )
                if (
                    entry["opening_pixels"] > entry["opening_limit"]
                    or entry["opening_peak"] > 50
                ):
                    reasons.append("눈 뜬 자리 상한")
            if kind == "mouth":
                old = fx.mouth_trace(previous, f)
                new = fx.mouth_trace(pic, f)
                entry["mouth_width"] = [
                    int(np.ptp(old[0])),
                    int(np.ptp(new[0])) if new is not None else None,
                ]
                if new is None or np.ptp(new[0]) != np.ptp(old[0]):
                    reasons.append("입 폭")
                else:
                    observed = np.interp(old[0], new[0], new[1]) - old[1]
                    if np.mean(abs(observed - shift)) >= np.mean(abs(shift)) and np.any(
                        shift
                    ):
                        reasons.append("입꼬리 목표")
            entry["trial"] = checks
            ids = np.flatnonzero(np.any(candidate != atlas, axis=2))
            entry["proposed_texels"] = len(ids)
            if reasons:
                if kind == "liner":
                    immutable_dark = np.zeros_like(supported_ink)
                entry.update(status="못 함", why=reasons)
                continue
            previous, atlas = pic, candidate
            if kind == "liner":
                painted = mask & ~guard
                visible_liner = (
                    (f["liner"] & ~painted) | ((lid_alpha > 0.35) & painted)
                ) & ~stroke
                lid_alpha = np.where(painted, lid_alpha, 0)
                supported_ink = fx.grow(lid_alpha > 0.35, 1)
            completed.add(kind)
            changes[kind] = ids
            allowed_total |= ~guard
            entry.update(status="적용" if len(ids) else "변화 없음", texels=len(ids))
        except ValueError as exc:
            entry.update(status="못 함", why=[str(exc)])
    orm = material.orm.copy()
    eye = (f["opening"] | f["liner"] | fx.grow(f["lower"], 1)) & ~f["brow"]
    if (
        "metallicRoughnessTexture" in material.images
        and material.pbr.get("roughnessFactor", 1) != 1
    ):
        receipt["items"]["orm"] = dict(
            status="못 함", why=["거칠기 지도 또는 배율 확인 필요"]
        )
    else:
        ids, ws = view.footprint(orm.shape)
        selected = np.unique(ids[eye[view.valid]][ws[eye[view.valid]] > 0])
        keep = (hair | f["brow"] | ~fx.grow(eye, 2))[view.valid]
        locked = np.unique(ids[keep][ws[keep] > 0])
        selected = np.setdiff1d(selected, locked, assume_unique=True)
        old = orm.copy()
        orm.reshape(-1, 3)[selected, 1:] = [255, 0]
        # Reflections are judged on the exposed eyeball. Eyeliner is pigmented skin.
        core = f["opening"] & ~fx.grow(~f["opening"], 2)
        if not core.any():
            core = f["iris"]
        error = int(np.any(view.render(orm)[core, 1:] != [255, 0], axis=1).sum())
        if error or not len(selected):
            orm = old
            receipt["items"]["orm"] = dict(
                status="못 함", why=["눈 거칠기·금속 지도 검사"], orm_error=error
            )
        else:
            receipt["items"]["orm"] = dict(
                status="적용",
                orm_error=error,
                eye_texels=len(selected),
                core_pixels=int(core.sum()),
                shared_boundary_texels=len(
                    np.intersect1d(locked, np.unique(ids[eye[view.valid]]))
                ),
            )
            changes["orm"] = np.flatnonzero(np.any(orm != old, axis=2))
    material.save(stage.slot / "fixed.glb", atlas, orm)
    verified = texsurface.Material(stage.slot / "fixed.glb")
    if not np.array_equal(verified.orm, orm) or not np.array_equal(
        verified.base, atlas
    ):
        raise ValueError("내보낸 바탕색 또는 거칠기 텍스처가 다르다")
    final = view.render(verified.base)
    Image.fromarray(final).save(stage.slot / "after.png")
    receipt["after"] = stats(final, "liner" in completed)
    receipt["new_dark"] = fx.dark_receipt(original, final, guide)
    receipt["after"]["protected"] = int(
        (np.any(original != final, axis=2) & ~allowed_total).sum()
    )
    receipt["upper_curve"] = fx.lid_measure(final, f, goal, gf)
    receipt["drawing_curve"] = fx.lid_measure(goal, gf, goal, gf)
    receipt["upper_gaps"] = receipt["upper_curve"]["gaps"]
    receipt["brow_tone"] = {
        "target": fx.brow_tone(goal, gf),
        "after": fx.brow_tone(final, {**f, "brow": stroke}),
    }
    receipt["lower_peak_255"] = fx.lower_values(final, f)[1]
    receipt["liner_margin_255"] = [60 - x for x in receipt["lower_peak_255"]]
    receipt["stripe_after"] = fx.stripe(final, f)[0]
    receipt["stripe_margin"] = target_stripe + 0.03 - receipt["stripe_after"]
    receipt["protected_uncertain"] = int(
        (uncertain & np.any(final != original, axis=2)).sum()
    )
    receipt["already_matched_pixels"] = int(matched.sum())
    receipt["protected_matched"] = int(
        (matched & np.any(final != original, axis=2)).sum()
    )
    receipt["protected_hair"] = int((hair & np.any(final != original, axis=2)).sum())
    receipt["white_levels"] = fx.white_levels(final, bins).tolist()
    receipt["white_margin"] = (
        0.03 - abs(np.array(receipt["white_levels"]) - target_levels)
    ).tolist()
    receipt["atlas_changed"] = int(np.any(verified.base != material.base, axis=2).sum())
    receipt["human_touches"] = int(bool(stage.options.get("who")))
    np.savez_compressed(stage.slot / "changed_texels.npz", **changes)
    cells = [
        dict(
            title=t,
            image=(stage.slot / n).relative_to(stage.root).as_posix(),
            numbers={},
        )
        for t, n in (
            ("승인 그림", "target.png"),
            ("굽힌 얼굴", "before.png"),
            ("고친 얼굴", "after.png"),
            ("눈·머리 보호 영역", "parts.png"),
        )
    ]
    for title, name, pic, marks in (
        ("목표 눈", "target_eyes", goal, gf),
        ("굽기 눈", "before_eyes", original, f),
        ("고친 눈", "after_eyes", final, f),
        ("바뀐 화소", "change", np.abs(final.astype(int) - original).max(2), f),
    ):
        ys, xs = np.where(marks["band"])
        pad = max(2, round((xs.max() - xs.min()) * 0.03))
        crop = pic[
            max(0, ys.min() - pad) : ys.max() + pad + 1,
            max(0, xs.min() - pad) : xs.max() + pad + 1,
        ]
        file = stage.slot / (name + ".png")
        Image.fromarray(crop.astype(np.uint8)).save(file)
        cells.append(
            dict(title=title, image=file.relative_to(stage.root).as_posix(), numbers={})
        )
    cells[-2]["numbers"] = {
        "덧선": receipt["after"]["forks"],
        "끊김": receipt["after"]["gaps"],
    }
    cells[-1]["numbers"] = {"바탕색 텍셀": receipt["atlas_changed"]}
    sheet.render(stage.root, cells, stage.slot)
    return receipt
