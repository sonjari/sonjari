# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)

"""Character stages. Ledger paths are resolved under the character root before dispatch."""

from pathlib import Path
from subprocess import SubprocessError
import numpy as np
from PIL import Image

from .. import blender
from . import assemble, chain, color, hair, ledger, sway


def image(path):
    with Image.open(path) as im:
        return im.convert("RGBA")


class Stage:
    def __init__(self, root, slot, options, exe):
        self.root, self.slot, self.options, self.exe = root, slot, options, exe
        self.data = ledger.read(root)

    def asset(self, key):
        return ledger.inside(self.root, self.data["images"][key])

    def previous(self, prefix):
        runs = self.data["runs"]
        name = self.options.get("source")
        if not name:
            matches = [
                n
                for n, v in runs.items()
                if n.startswith(prefix + "_v") and v.get("ok", prefix == "face")
            ]
            if not matches:
                raise ValueError(prefix + " 성공 판이 필요하다")
            name = max(matches, key=lambda n: int(n.rsplit("_v", 1)[1]))
        if (
            name not in runs
            or not name.startswith(prefix + "_v")
            or not runs[name].get("ok", prefix == "face")
        ):
            raise ValueError("올바른 앞 단계 성공 판이 필요하다")
        return ledger.inside(self.root, name)

    def host(self, name, **kwargs):
        args = {k: str(v) if isinstance(v, Path) else v for k, v in kwargs.items()}
        result = blender.run_script("char_" + name + ".py", args, exe=self.exe)
        if not result["ok"] or result["rc"]:
            raise ValueError(result.get("error", "블렌더 실행 실패"))
        return result

    def dump(self, key, *, samples=False, model=None):
        path = self.slot / (key + ".npz")
        self.host("dump", input=model or self.asset(key), output=path, samples=samples)
        with np.load(path) as d:
            return d["co"], d["col"]

    def geometry(self):
        body, col = self.dump("body")
        head, _ = self.dump("head")
        body_cut, head_cut = (image(self.asset(k)) for k in ("body_cut", "head_cut"))
        body_box, head_box = chain.alpha_box(body_cut), chain.alpha_box(head_cut)
        masks = chain.registration_masks(head_cut, body_cut)
        for name,mask in zip(("head","body"),masks):
            Image.fromarray(np.uint8(mask)*255).save(self.slot / (name+"_registration_skin.png"))
        reg = chain.head_registration(head_cut, body_cut, masks=masks)
        shift = assemble.silhouette_shift(body_cut, image(self.asset("body_silhouette")))
        mapping = chain.cut_map(head_cut, image(self.asset("bare")))["orig_from_cut"]
        ledger.write_json(self.slot / "registration.json", {"reg": reg, "shift": shift, "cut": mapping})
        return body, col, head, body_box, head_box, reg, shift, mapping

    def assemble(self):
        body, col, head, bb, hb, reg, shift, mapping = self.geometry()
        source_height = float(np.ptp(body[:, 2]))
        height = float(self.data["chain"].get("height_m", source_height))
        if not np.isfinite(height) or min(height, source_height) <= 0:
            raise ValueError("전신 높이가 양수여야 한다")
        body_scale = height / source_height
        body = body * body_scale
        bare = image(self.asset("bare"))
        labels = self.data["images"]
        if "design" in labels and "face_boxes" in self.data["chain"]:
            design = image(self.asset("design"))
            boxes = self.data["chain"]["face_boxes"]
        else:
            import json

            previous = self.previous("face")
            design = image(self.asset("design") if "design" in labels else previous / "preview.png")
            metrics = json.loads((previous / "metrics.json").read_text("utf8"))
            boxes = []
            for side in ("l", "r"):
                eye = metrics["decal_boxes"][side]
                brow = image(previous / f"brow_{side}.png").getchannel("A").getbbox()
                boxes.append(
                    [
                        min(eye[0], brow[0]),
                        min(eye[1], brow[1]),
                        max(eye[2], brow[2]),
                        max(eye[3], brow[3]),
                    ]
                )
        support = None
        if "face_support" in self.data["images"]:
            support = np.asarray(image(self.asset("face_support")))[..., 3] > 0
        elif "original" in labels and "no_eyes" in labels:
            from . import face
            from PIL import ImageFilter

            previous = self.previous("face")
            support = face.eyes(image(self.asset("original")), image(self.asset("no_eyes"))).mask.copy()
            for layer in ("brow_l", "brow_r", "crease"):
                support |= np.asarray(image(previous / (layer + ".png")))[..., 3] > 6
            support = (
                np.asarray(Image.fromarray(support.astype("uint8")).filter(ImageFilter.MaxFilter(5))) > 0
            )
        decal, receipt = assemble.face_band(design, bare, boxes, support)
        # The first surface at a strand of fringe is hair; keep the hidden design underneath it.
        from PIL import ImageFilter
        from .parts import masks

        frame = chain.MeshFrame.from_vertices(head, hb)
        target = (head.max(0) + head.min(0)) / 2
        span = 1.1 * float(np.ptp(head[:, 2]))
        self.host(
            "color",
            input=self.asset("head"),
            target=target.tolist(),
            span=span,
            atlas=self.slot / "bare_texture",
            render=self.slot / "bare_front.png",
        )
        front = image(self.slot / "bare_front.png")
        parts = masks(front)
        overlay = np.asarray(front.convert("RGB")).copy()
        overlay[parts["skin"]] = 0.65 * overlay[parts["skin"]] + np.array([255, 160, 95]) * 0.35
        overlay[parts["hair"]] = 0.65 * overlay[parts["hair"]] + np.array([80, 110, 255]) * 0.35
        Image.fromarray(overlay).save(self.slot / "decal_parts.png")
        fringe = Image.fromarray(np.uint8(parts["hair"]) * 255).filter(ImageFilter.MaxFilter(5))
        yy, xx = np.ogrid[: design.height, : design.width]
        unit = frame.scale[0] / mapping["s"] * front.width / span
        origin = frame.pixel_to_mesh(chain.picture_to_cut([0, 0], mapping))
        base = (origin - target[[0, 2]]) * [front.width / span, -front.height / span] + front.width / 2
        x = np.rint(base[0] + xx * unit).astype(int).clip(0, front.width - 1)
        y = np.rint(base[1] + yy * unit).astype(int).clip(0, front.height - 1)
        covered = np.asarray(fringe)[y, x] > 0
        alpha = np.array(decal.getchannel("A"))
        receipt["covered_alpha_pixels"] = int(np.count_nonzero(covered & (alpha > 2)))
        alpha[covered] = 0
        decal.putalpha(Image.fromarray(alpha))
        decal.save(self.slot / "decal.png")
        from .face import RULES

        bounds = decal.getchannel("A").getbbox()
        if bounds is None:
            raise ValueError("가림 뒤 보이는 데칼이 없다")
        x0, y0, x1, y1 = bounds
        x0, y0 = max(0, x0 - 2), max(0, y0 - 2)
        x1, y1 = min(decal.width, x1 + 2), min(decal.height, y1 + 2)
        crop = decal.crop((x0, y0, x1, y1))
        zoom = RULES["supersample"]
        crop.resize((crop.width * zoom, crop.height * zoom), Image.Resampling.LANCZOS).save(
            self.slot / "decal_atlas.png"
        )
        texture_window = [
            x0 / decal.width,
            1 - y1 / decal.height,
            crop.width / decal.width,
            crop.height / decal.height,
        ]
        receipt.update({"atlas_box": [x0, y0, x1, y1], "supersample": zoom})
        ledger.write_json(self.slot / "face_band.json", receipt)
        center, radius = assemble.sphere(body)

        def scene(scale, tr, joined):
            v = head * scale + tr
            lo, hi = v.min(0), v.max(0)
            dims = assemble.lengths(assemble.sphere(head, True)[1] * scale, hi[2] - lo[2])
            grids = []
            face_points = []
            suffix = "joined" if joined else "decal_head"
            for i, box in enumerate(boxes):
                path = self.slot / f"{suffix}_grid_{i}.npz"
                grid = assemble.decal_grid(box, frame, mapping, np.asarray(decal)[..., 3], scale, tr)
                face_points.append(grid["xz"])
                np.savez(path, **grid)
                grids.append(str(path))
            face_points = np.concatenate(face_points)
            face_bounds = np.stack((face_points.min(0), face_points.max(0)), axis=1).ravel().tolist()
            return dict(
                head=self.asset("head"),
                body_scale=body_scale,
                decal=self.slot / "decal_atlas.png",
                texture_window=texture_window,
                grids=grids,
                face_bounds=face_bounds,
                scale=scale,
                translation=tr.tolist(),
                target=((hi + lo) / 2).tolist(),
                span=(hi[2] - lo[2]) * 1.1,
                head_bounds=[lo.tolist(), hi.tolist()],
                front=float(lo[1] - dims["ray_margin"]),
                gap=dims["decal_offset"],
                clearance=dims["clearance"],
                output=self.slot / (suffix + ".blend"),
                preview=self.slot / (suffix + ".png"),
                inspection=self.slot / (suffix + "_objects.png"),
            )

        # Preserve the standalone head proof even when the independent assembly gate rejects the body.
        standalone = self.host("assemble", **scene(1.0, np.zeros(3), False))
        ledger.write_json(self.slot / "decal_projection.json", standalone)
        from . import faceratio

        body_h = bb[3] - bb[2]
        cut_h = body_h / reg["k"]
        if "original" in labels and any(n.startswith("face_v") for n in self.data["runs"]):
            faceratio.inspect_decal(
                self.slot,
                self.previous("face"),
                image(self.asset("original")),
                image(self.asset("head_cut")),
                frame,
                target[[0, 2]],
                span,
                mapping,
                self.data["chain"].get("picture_height", cut_h * mapping["s"]),
                cut_h * frame.scale[0] * front.width / span,
            )
        else:
            ledger.write_json(
                self.slot / "face_ratios.json", {"status": "못 잼", "why": "원본 눈·눈썹 측정 판 없음"}
            )
        scale, tr, qa = assemble.transform(body, head, bb, hb, reg, shift)
        reference = image(self.asset("hair_reference"))
        selected = hair.colors(col, hair.color_model(reference))
        tail = hair.centerline(
            body, selected & (np.linalg.norm(body - center, axis=1) > radius * 1.15), center
        )
        kill = assemble.removal(body, center, radius, selected, tail["mask"])
        skin = np.asarray(image(self.slot/"head_registration_skin.png"))[...,0]>127
        jaw = frame.pixel_to_mesh([0,assemble.jaw_row(skin)])[1]*scale+tr[2]
        jaw = assemble.jaw_plane(head*scale+tr,center,radius,jaw)
        # Replace the whole old jaw, including triangles that project outside the
        # new face. Keep the lower neck for a measured overlap with the new neck.
        radial = np.linalg.norm(body[:,:2]-center[:2],axis=1)
        kill |= (body[:,2] > jaw-radius/45) & (radial < 1.9*radius)
        np.save(self.slot / "remove.npy", body[kill])
        with np.load(self.slot / "head.npz") as dumped:
            head_hair = hair.colors(dumped["col"], hair.color_model(reference))
        np.savez_compressed(
            self.slot / "tail.npz",
            curve=tail["curve"],
            radius=tail["radius"],
            sections=tail["sections"],
            center=center,
            r=radius,
            body=body[~kill],
            head=head * scale + tr,
            cap_hair=head_hair,
            picture_unit=frame.scale[0] * scale / mapping["s"],
        )
        result = self.host(
            "assemble",
            **scene(scale, tr, True),
            body=self.asset("body"),
            remove=self.slot / "remove.npy",
            jaw_cleanup=[center.tolist(),float(radius),float(jaw)],
        )
        bounds = assemble.inspection_boxes(center,radius,(head.max(0)+head.min(0))*scale/2+tr,
                                           np.ptp(head[:,2])*scale*1.1, jaw=jaw, head=head*scale+tr)
        fragments = {}
        counts = {}
        for angle, box in bounds.items():
            suffix = "" if angle=="0" else "_"+angle
            inspection=image(self.slot / ("joined_objects"+suffix+".png"))
            counts[angle]=assemble.body_pixels(inspection,box)
            fragments[angle]=assemble.jaw_fragments(inspection,box,320*radius/(np.ptp(head[:,2])*scale*1.1))
        ledger.write_json(self.slot/"head_box.json", {"boxes":bounds, "body_pixels":counts,"jaw_fragments":fragments})
        if any(fragments.values()):
            raise ValueError(f"턱 아래에 남은 몸통 조각 화소 {fragments}")
        if any(counts.values()):
            raise ValueError(f"머리 상자 안 몸통 화소 {counts}")
        return {**qa, **receipt, **result, "head_box_body_pixels":counts, "scale": scale, "registration": reg}

    def hair(self):
        previous = self.previous("assemble")
        data = np.load(previous / "tail.npz")
        ref = image(self.asset("hair_reference"))
        swatches = hair.palette(ref, hair.color_model(ref))
        count = self.options.get("count", 24)
        profile = sway.back_profile(data["body"], data["curve"][0], data["r"])

        def outside(curve):
            return sway.project(curve, profile, data["center"], data["r"], curve[0, 0])

        mesh = hair.strands(
            data["curve"],
            data["radius"],
            count,
            swatches,
            sections=data["sections"],
            rest_project=outside,
        )
        topology = hair.check_surface(mesh["points"], mesh["faces"], float(data["r"]) * 1e-6)
        band = (
            self.asset("band_reference")
            if "band_reference" in self.data["images"]
            else self.asset("original")
        )
        width, tint = hair.band_sample(
            image(band),
            self.data["chain"]["band_pixels"],
            self.data["chain"].get("band_world_per_pixel", float(data["picture_unit"])),
        )
        tie = hair.tie(mesh, width, float(data["r"]) / 540, self.options.get("turns", 2))
        knot = hair.knot_mask(
            data["head"],
            data["cap_hair"],
            data["center"],
            data["r"],
            mesh,
            tie,
            self.options.get("turns", 2),
        )
        geom = self.slot / "geometry.npz"
        np.savez_compressed(
            geom,
            **mesh,
            ring=tie["points"],
            ring_faces=tie["faces"],
            kill_radius=tie["kill_radius"],
            tie_color=tint,
            band_width=width + tie["pitch"] * self.options.get("turns", 2),
            center=data["center"],
            r=data["r"],
            profile=profile,
            knot=data["head"][knot],
        )
        offsets = np.linspace(0., .6*float(data["r"]), 25)
        rings = [hair.tie(mesh,width,float(data["r"])/540,self.options.get("turns",2),offset)
                 for offset in offsets]
        np.save(self.slot/"ring_candidates.npy",np.stack([candidate["points"] for candidate in rings]))
        info = self.host(
            "hair", candidates=self.slot/"ring_candidates.npy",
            scene=previous / "joined.blend",
            geometry=geom,
            output=self.slot / "hair.blend",
            preview=self.slot / "hair.png",
        )
        if info["ring_candidate"]:
            with np.load(geom) as saved:
                geometry = dict(saved)
            geometry["ring"] = rings[info["ring_candidate"]]["points"]
            np.savez_compressed(geom, **geometry)
        return {
            **info,
            **topology,
            "source": previous.name, "tie_axial_offset": float(offsets[info["ring_candidate"]]),
            "min_strand_gap_ratio": mesh["min_strand_gap_ratio"],
            "max_strand_displacement": mesh["max_strand_displacement"],
            "count": count,
            "tie_width": width,
            "palette_srgb": swatches.tolist(),
        }

    def sway(self):
        previous = self.previous("hair")
        data = np.load(previous / "geometry.npz")
        preset = self.options.get("preset", "B")
        motion = (
            np.load(self.asset("motion"), allow_pickle=False)
            if "motion" in self.data["images"]
            else sway.turn(pivot=self.data["chain"]["root_pivot"])
        )
        sim = sway.simulate(
            data["bones"],
            motion,
            data["profile"],
            data["center"],
            data["r"],
            preset,
            stop=self.data["chain"].get("stop_frame", 44),
        )
        ledger.write_json(self.slot / "simulation.json", {**sim["qa"], **sim["metrics"]})
        if sim["qa"]["jumps"] or sim["qa"]["initial_deg"] > 1:
            raise ValueError("프레임 사이 각 또는 묶음 자세 기준 초과")
        np.savez(self.slot / "keys.npz", **{k: sim[k] for k in ("keys", "points", "motion")})
        from tempfile import TemporaryDirectory

        with TemporaryDirectory(dir=self.slot) as temporary:
            staged = Path(temporary)
            names = ["sway.blend", "sway.fbx"]
            if self.options.get("video"):
                names.append("sway.mp4")
            info = self.host(
                "sway",
                scene=previous / "hair.blend",
                animation=self.slot / "keys.npz",
                output=staged / names[0],
                fbx=staged / names[1],
                video=staged / names[2] if len(names) > 2 else None,
            )
            for name in names:
                (staged / name).replace(self.slot / name)
        return {**info, **sim["metrics"], **sim["qa"], "preset": preset, "source": previous.name}

    def texfix(self):
        from .texfix_stage import run
        return run(self)

    def faceparts(self):
        from .faceparts import stage
        return stage(self)

    def faceform(self):
        from .carve_stage import faceform
        return faceform(self)

    def carve(self):
        from .carve_stage import run
        return run(self)

    def color(self):
        strength = float(self.options.get("strength", 1.0))
        if not 0 <= strength <= 1:
            raise ValueError("보정 세기는 0~1")
        ref = image(self.asset("head_cut"))
        head = self.asset("head")
        if self.options.get("source"):
            import json

            prior = self.previous("carve")
            receipt = json.loads((prior / "metrics.json").read_text("utf8"))
            if receipt.get("measurement") != "head_profile":
                raise ValueError("머리 얼굴 비율로 검증한 판이 필요하다")
            head = prior / "carved.glb"
        points, _ = self.dump("head", samples=True, model=head)
        frame = chain.MeshFrame.from_vertices(points, chain.alpha_box(ref))
        x, z = frame.pixel_to_mesh(np.array(ref.size) / 2)
        args = dict(
            input=head,
            target=[x, float(points[:, 1].mean()), z],
            span=max(ref.size) * frame.scale[0],
        )
        if ref.width != ref.height:
            side = max(ref.size)
            canvas = Image.new("RGBA", (side, side))
            canvas.paste(ref, ((side - ref.width) // 2, (side - ref.height) // 2))
            ref = canvas
        ref = ref.resize((320, 320), Image.Resampling.LANCZOS)
        reference = color.linear(np.asarray(ref)[..., :3] / 255)
        labels = color.classes(ref)
        label_colors = np.array(
            [[250, 155, 100], [120, 160, 255], [150, 150, 150], [0, 0, 0]], np.uint8
        )
        Image.fromarray(label_colors[labels]).save(self.slot / "reference_parts.png")
        atlas = self.slot / "source_atlas.png"
        self.host(
            "color",
            **args,
            render=self.slot / "render_0.png",
            atlas=atlas,
            uv=self.slot / "visible_uv.npy",
        )
        tex = image(atlas)
        tex.save(atlas, format="PNG")
        uv = np.load(self.slot / "visible_uv.npy")
        on_surface = np.isfinite(uv).all(2)
        uv = np.nan_to_num(uv) % 1
        x = np.clip((uv[..., 0] * tex.width).astype(int), 0, tex.width - 1)
        y = np.clip(((1 - uv[..., 1]) * tex.height).astype(int), 0, tex.height - 1)
        alpha = tex.getchannel("A")
        texture = np.asarray(tex)[..., :3] / 255.0
        linear = color.linear(texture)
        front_views = self.data["chain"].get("head_profile", {}).get("views", [])
        donor_key = next((v["image"] for v in front_views if v["angle"] == 0), "head_cut")
        donor = ref if donor_key == "head_cut" else image(self.asset(donor_key)).resize(
            ref.size, Image.Resampling.LANCZOS)
        iris_reference = color.linear(np.asarray(donor)[..., :3] / 255.)
        ref_eyes = color.iris_regions(donor, self.data["chain"].get("iris_reference_boxes"))
        baked = image(self.slot / "render_0.png")
        eyes = (
            color.iris_regions(baked, self.data["chain"].get("iris_render_boxes"))
            if ref_eyes
            else []
        )
        if ref_eyes and not eyes:
            eyes = color.locate_baked_irises(donor, baked, ref_eyes)
        iris_masks = []
        palettes_by_step = {0: {"black": [0.0, 0.0, 0.0]}}
        iris_gain = [np.ones(3) for _ in eyes]
        protected = np.zeros(texture.shape[:2], bool)
        if eyes:
            uv_file = self.slot / "iris_uv.npy"
            boxes, eye_pixels = color.eye_protection(
                np.asarray(baked)[..., :3] / 255.0, eyes
            )
            self.host(
                "color",
                **args,
                iris_uv=uv_file,
                boxes=boxes,
            )
            samples = np.load(uv_file)
            if not len(samples):
                raise ValueError("눈동자 표면에 닿은 광선 없음")
            px, py = samples[:, :2].astype(int).T
            tx = np.floor((samples[:, 2] % 1) * tex.width).astype(int)
            ty = tex.height - 1 - np.floor((samples[:, 3] % 1) * tex.height).astype(int)
            keep = eye_pixels[py, px]
            protected[ty[keep], tx[keep]] = True
            Image.fromarray(np.uint8(eye_pixels) * 255).save(
                self.slot / "protected_eyes.png"
            )
            for i, (box, mask) in enumerate(eyes):
                on = mask[py, px]
                m = np.zeros_like(protected)
                m[ty[on], tx[on]] = True
                iris_masks.append(m)
                Image.fromarray(np.uint8(m) * 255).save(
                    self.slot / f"iris_atlas_{i}.png"
                )
        history = []
        best = float("inf")
        best_step = 0
        for iteration in range(4):
            current = image(self.slot / f"render_{iteration}.png")
            observed = np.asarray(current)[..., :3] / 255
            if iteration == 0:
                # Exclude silhouettes, disagreements and tiny unrepresented parts before fitting.
                active = labels.copy()
                active[
                    (np.asarray(current)[..., 3] < 230)
                    | ~on_surface
                    | (labels != color.classes(current))
                ] = -1
                if eyes:
                    active[eye_pixels] = -1
                    active[active == 2] = -1
                minimum = max(32, int(0.01 * np.count_nonzero(active >= 0)))
                for part in range(3):
                    if np.count_nonzero(active == part) < minimum:
                        active[active == part] = -1
            Image.fromarray(label_colors[active]).save(
                self.slot / f"render_parts_{iteration}.png"
            )
            common = [i for i in range(3) if (active == i).any()]
            if 0 not in common:
                raise ValueError("정렬한 피부 표본 없음")
            obs = color.linear(observed)
            losses = color.errors(obs, reference, active)
            for i, ((_, m), (_, r)) in enumerate(zip(eyes, ref_eyes)):
                losses[f"iris_{i}"] = float(
                    color.delta(np.median(obs[m], 0), np.median(iris_reference[r], 0))
                )
            history.append({"iteration": iteration, "delta_e": losses})
            score = max(losses.values())
            if score < best:
                best, best_step = score, iteration
            elif iteration:
                break
            if score < 3 or iteration == 3 or strength == 0:
                break
            if iteration == 0:
                atlas_labels = color.classify_atlas(texture, texture[y, x], active)
                atlas_labels[np.asarray(alpha) < 128] = -1
                Image.fromarray(label_colors[atlas_labels]).save(
                    self.slot / "atlas_parts.png"
                )
            palette_receipt = {"black": [0.0, 0.0, 0.0]}
            if (active == 2).any():
                other = np.where((atlas_labels == 2) & ~protected, 2, -1)
                updated, _ = color.correct(
                    linear,
                    other,
                    obs,
                    active,
                    reference,
                    active,
                    strength,
                    sampled=linear[y, x],
                )
            else:
                updated = linear.copy()
            for i in (0, 1):
                visible = active == i
                m = (atlas_labels == i) & ~protected & (texture.max(-1) > 0.08)
                if not visible.any() or not m.any():
                    continue
                palette = color.ranked_palette(reference[visible])
                palette_receipt[str(i)] = color.srgb(palette).tolist()
                mapped = color.by_rank(
                    linear[m], linear[y[visible], x[visible]], palette
                )
                updated[m] += strength * (mapped - linear[m])
            encoded = color.srgb(updated)
            for i, (m, (_, r)) in enumerate(zip(iris_masks, ref_eyes)):
                if iteration:
                    obs_mask = eyes[i][1]
                    target_median = np.median(iris_reference[r], axis=0)
                    rendered_median = np.median(obs[obs_mask], axis=0)
                    iris_gain[i] *= np.clip(
                        target_median / np.maximum(rendered_median, 0.005),
                        0.8,
                        1.25,
                    )
                adjusted = color.srgb(iris_reference * iris_gain[i])
                encoded, swatches = color.paint_iris(encoded, m, adjusted, r, strength)
                palette_receipt[f"iris_{i}"] = color.srgb(swatches).tolist()
            new = color.linear(encoded)
            clipped = ((new > 1 - 1e-8) & (linear < 1 - 1e-8)) | (
                (new < 1e-8) & (linear > 1e-8)
            )
            valid = (atlas_labels >= 0) | protected
            share = float(clipped.any(-1)[valid].mean())
            linear, info = new, {"clipped": share, "clipping_warning": share > 0.01}
            palettes_by_step[iteration + 1] = palette_receipt
            history[-1].update(info)
            out = Image.fromarray(np.rint(255 * color.srgb(linear)).astype("uint8"))
            out.putalpha(alpha)
            path = self.slot / f"texture_{iteration + 1}.png"
            out.save(path)
            self.host(
                "color",
                **args,
                texture=path,
                render=self.slot / f"render_{iteration + 1}.png",
            )
        chosen = self.slot / f"texture_{best_step}.png" if best_step else atlas
        self.host(
            "color",
            **args,
            texture=chosen,
            render=self.slot / "studio.png",
            light="STUDIO",
            blend=self.slot / "color.blend",
            output=self.slot / "colored.glb",
        )
        self.host(
            "color",
            **args,
            texture=atlas,
            render=self.slot / "studio_before.png",
            light="STUDIO",
        )
        from .sheet import render

        render(
            self.slot,
            [
                {"title": title, "image": name}
                for title, name in (
                    ("기준 조명 · 전", "render_0.png"),
                    ("기준 조명 · 후", f"render_{best_step}.png"),
                    ("다른 조명 · 전", "studio_before.png"),
                    ("다른 조명 · 후", "studio.png"),
                )
            ],
            self.slot,
        )
        with np.load(self.slot / "head.npz") as mesh:
            uv = mesh["uv"]
            lv = mesh["lv"]
            # Repeat the original loop-based nearest texel measurement in encoded sRGB for both PNGs.
            px, py = (uv * [tex.width - 1, tex.height - 1]).astype(int).T
            counts = np.maximum(1, np.bincount(lv, minlength=len(points)))[:, None]

            def sample(picture):
                values = np.asarray(picture)[tex.height - 1 - py, px, :3] / 255.0
                rgb = np.zeros((len(points), 3))
                np.add.at(rgb, lv, values)
                return rgb / counts

            np.savez_compressed(
                self.slot / "corrected_samples.npz",
                col=sample(image(chosen)),
                original=sample(tex),
            )
        changed = (np.asarray(tex) != np.asarray(image(chosen))).any(-1)
        other_eye = protected.copy()
        for mask in iris_masks:
            other_eye &= ~mask
        return {
            "best_step": best_step,
            "iris_reference": self.data["images"][donor_key],
            "protected_non_iris_texels": int(other_eye.sum()),
            "changed_protected_non_iris": int((other_eye & changed).sum()),
            "iris_status": "두 눈 측정" if eyes else "원본 또는 굽힌 눈동자 판독 불가",
            "iris_texels": [
                int((mask & color.pigment(texture)).sum()) for mask in iris_masks
            ],
            "palettes_srgb": palettes_by_step.get(
                best_step, {"black": [0.0, 0.0, 0.0]}
            ),
            "source_model": str(head.relative_to(self.root)),
            "iris_changed_texels": [
                int(
                    (
                        mask & (np.asarray(tex) != np.asarray(image(chosen))).any(-1)
                    ).sum()
                )
                for mask in iris_masks
            ],
            "history": history,
            "texture": chosen.name,
            "target_met": best < 3,
            "sample_count": {str(i): int((active == i).sum()) for i in range(3)},
            "reference_light": "Workbench FLAT / Standard / exposure 0 / gamma 1",
        }


def execute(root, name, options, *, exe=None):
    if name=="carve" and options.get("mode") in ("faceform","faceparts"):
        name=options["mode"]
    if exe is None and name not in ("texfix","faceform"):
        found = blender.find_blender()
        if not found["found"]:
            return {"ok": False, "error": "gen_3d_blender로 블렌더 설치 상태를 확인하세요."}
        exe = found["exe"]
    root = Path(root).resolve()
    ledger.read(root)
    if bool(options.get("who")) != bool(options.get("why")):
        raise ValueError("기록자와 선택 이유가 함께 필요하다")
    slot = ledger.new_slot(root, name)
    stage = Stage(root, slot, options, exe)
    try:
        metrics = getattr(stage, name)()
    except (ValueError, KeyError, OSError, SubprocessError) as exc:
        metrics = {"ok": False, "error": str(exc)}
    ok = metrics.get("ok", True)
    ledger.write_json(slot / "metrics.json", metrics)
    ledger.record(
        root,
        slot.name,
        {"ok": ok, "metrics": slot.name + "/metrics.json"},
        who=options.get("who"),
        why=options.get("why"),
    )
    names = {
        "assemble": ("joined.blend", "joined.glb", "joined.png", "joined_objects.png"),
        "hair": ("hair.blend", "hair.png"),
        "sway": ("sway.blend", "sway.fbx", "sway.mp4"),
        "texfix": ("fixed.glb","changed_texels.npz","sheet.png","after.png"),
        "faceform": ("formed.glb","parts.png"),
        "faceparts": ("faceparts.glb","parts.json","angular_audit.json","pixal.png","ortho_000.png","ortho_040.png","ortho_320.png","compare.png","eyes.png"),
        "carve": ("carved.glb","before_0.png","after_0.png"),
        "color": ("color.blend", "colored.glb", "sheet.png", metrics.get("texture", "texture.png")),
    }
    files = {file: str(slot / file) for file in names[name] if ok and (slot / file).is_file()}
    return {
        "ok": ok,
        "folder": str(slot),
        "files": files,
        "receipt": str(slot / "metrics.json"),
        "metrics": metrics,
        **({"error": metrics["error"]} if not ok else {}),
    }
