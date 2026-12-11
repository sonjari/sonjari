# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)

"""Background turnaround generation with a versioned status and intermediate model receipts."""

import json
import re
import shutil
import time
from functools import lru_cache
from pathlib import Path
from threading import Thread
import numpy as np
from PIL import Image
from . import design, ledger, parts
from ..glb import read_glb


def front_view(crops):
    scores = []
    for im in crops:
        m = design.foreground(im)
        y, x = np.nonzero(m)
        head = im.crop((0, int(y.min()), im.width, int(y.min() + 0.2 * np.ptp(y))))
        skin = parts.masks(head)["skin"]
        _, xx = np.nonzero(skin)
        if not len(xx):
            scores.append(0.0)
            continue
        face = skin[:, xx.min() : xx.max() + 1]
        silhouette = m[:, x.min() : x.max() + 1]
        symmetry = (silhouette & silhouette[:, ::-1]).sum() / (silhouette | silhouette[:, ::-1]).sum()
        scores.append(float(symmetry * (face & face[:, ::-1]).sum() / im.width**2))
    order = np.argsort(scores)
    if scores[order[-1]] <= 1.05 * scores[order[-2]]:
        raise ValueError("정면 칸이 모호하다. front_index로 고른다")
    return int(order[-1])


def bake(runner, image, views):
    identifier = runner.submit(image, res=1024, tex_res=1024, views=views)
    while True:
        status = runner.get(identifier)
        if not status or status["state"] in ("failed", "cancelled"):
            raise ValueError((status or {}).get("error") or "3D 판이 사라졌다")
        if status["state"] == "done":
            engine = (status.get("receipt") or {}).get("engine") or {
                "supports_view": False, "source": "실행기 미확인", "multiview": "불가 · 실행기 판"}
            return runner._done_glb(identifier)[1], identifier, engine
        time.sleep(1)


def workflow(root, slot, options, draw, make_model, progress):
    prompt = options["prompt"].strip()
    if not prompt:
        raise ValueError("설정화 설명이 비었다")
    progress("설정화")
    sheet = draw(
        prompt
        + ". Full body orthographic turnaround, four equally tall figures in T pose: front, three-quarter, side, back. Keep hands separate, same scale, white background.",
        [],
        (2048, 1024),
        "sheet",
    )
    with Image.open(sheet) as im:
        im.save(slot / "turnaround.png")
        crops, boxes = design.split_sheet(im)
    front = int(options["front_index"]) if "front_index" in options else front_view(crops)
    if not 0 <= front < len(crops):
        raise ValueError("정면 칸 번호 오류")
    paths = []
    for i, im in enumerate(crops):
        path = slot / f"view_{i}.png"
        im.save(path)
        paths.append(path)
    progress("정면 한 장 굽기")
    single, first, *probe = make_model(paths[front], [])
    engine = probe[0] if probe else {"supports_view": True}
    shutil.copyfile(single, slot / "single.glb")
    ledger.write_json(slot / "models.json", {"single": slot.name + "/single.glb", "single_job": first})
    mesh = read_glb(single)
    render = lru_cache(maxsize=360)(lambda a: design.silhouette(mesh, a))
    measured = []
    second = multi = None
    if engine["supports_view"]:
        measured = design.turnaround_angles(crops, front, render)
        extras = [(p, measured[i]["angle"]) for i, p in enumerate(paths) if i != front]
        progress("멀티뷰 굽기")
        multi, second, *probe = make_model(paths[front], extras)
        engine = probe[0] if probe else engine
        if engine["supports_view"]:
            shutil.copyfile(multi, slot / "multiview.glb")
    available = engine["supports_view"]
    evidence = {
        "source_sheet": slot.name + "/turnaround.png",
        "front_index": front,
        "boxes": boxes,
        "angles": measured,
        "single_job": first,
        "engine": engine,
        "single": slot.name + "/single.glb",
        **(
            {"multiview": slot.name + "/multiview.glb", "multi_job": second}
            if available
            else {
                "multiview": "불가 · 실행기 판",
                "note": "멀티뷰 불가 · 실행기 판. 정면 한 장을 사용했습니다.",
            }
        ),
        "held_out": "이번 판에서 굽지 않음",
        "carve_views": [
            {"image": f"view_{i}", "angle": v["angle"], "held": v.get("role") == 90}
            for i, v in enumerate(measured)
        ],
    }
    ledger.write_json(slot / "models.json", evidence)
    from ..preview import view_one
    from .sheet import render as comparison

    cells = []
    models = [("single", "정면 한 장", mesh)]
    if available:
        models.append(("multiview", "멀티뷰", read_glb(multi)))
    for name, title, model in models:
        preview = slot / (name + ".png")
        view_one(model, "앞", preview)
        cells.append({"title": title, "image": slot.name + "/" + preview.name})
    comparison(root, cells, slot)
    evidence["sheet"] = slot.name + "/sheet.png"
    ledger.write_json(slot / "models.json", evidence)
    if available and options.get("held_out"):
        progress("한 방향씩 빼고 굽기")
        angles = [v["angle"] for v in measured]
        folds=[]

        def train(ids):
            anchor = front if front in ids else ids[0]
            # Re-estimate training angles without the held picture or its role assignment.
            # With the front held, even the mesh used as the angle ruler must be independent.
            if anchor==front:
                ruler=render
            else:
                anchor_path,*_=make_model(paths[anchor],[])
                anchor_mesh=read_glb(anchor_path)
                ruler=lru_cache(maxsize=360)(lambda a:design.silhouette(anchor_mesh,a))
            other=[(paths[i],design.find_angle(design.foreground(crops[i]),ruler)["angle"])
                   for i in ids if i!=anchor]
            path, job_id, *probe = make_model(paths[anchor], other)
            if probe and not probe[0]["supports_view"]:
                raise ValueError("빼 둔 각도 검증 중 실행기 판이 바뀌었습니다")
            folds.append({"anchor":anchor,"input_indices":list(ids),"angles":[a for _,a in other],
                          "job_id":job_id,"single_saw_held":front not in ids})
            return read_glb(path), angles[anchor]

        def evaluate(model, i):
            fitted, anchor = model
            mask = design.normalized(design.silhouette(fitted, angles[i] - anchor))
            expected = design.normalized(design.foreground(crops[i]))
            return float((mask & expected).sum() / (mask | expected).sum())

        evidence["held_out"] = design.leave_one_out(list(range(4)), train, evaluate, (mesh, 0))
        evidence["fold_inputs"]=folds
        ledger.write_json(slot / "models.json", evidence)
    # Use the same full-face crop for every edit so redraw displacement is measurable.
    im = crops[front]
    y, x = np.nonzero(design.foreground(im))
    height = np.ptp(y)
    crown = np.where(design.foreground(im)[y.min() : int(y.min() + height * 0.12)].any(0))[0]
    cx = (crown.min() + crown.max()) / 2
    side = max(1, round(height * 0.27))
    head = im.crop((round(cx - side / 2), int(y.min()), round(cx - side / 2) + side, int(y.min() + side)))
    white = Image.new("RGB", head.size, "white")
    white.paste(head, mask=head.getchannel("A"))
    white.resize((1024, 1024), Image.Resampling.LANCZOS).save(slot / "original.png")
    original = Image.open(slot / "original.png").convert("RGB")
    yy, xx = np.mgrid[:1024, :1024] / 1024
    face = (xx > 0.18) & (xx < 0.82) & (yy > 0.14) & (yy < 0.70)
    from . import face as features
    from PIL import ImageFilter

    region = parts.masks(head.resize(original.size, Image.Resampling.NEAREST))["hair"]
    hair = ((yy < 0.23) | (xx < 0.27) | (xx > 0.73)) & (
        np.asarray(Image.fromarray(np.uint8(region) * 255).filter(ImageFilter.MaxFilter(9))) > 0
    )
    Image.fromarray(np.uint8(hair) * 255).save(slot / "ponytail_edit_region.png")
    feature_regions = np.zeros_like(hair)
    edits = {}
    labels = {
        **{f"view_{i}": slot.name + "/" + path.name for i, path in enumerate(paths)},
        "single": evidence["single"],
        **({"multiview": evidence["multiview"]} if available else {}),
        "original": slot.name + "/original.png",
        "body": evidence["multiview"] if available else evidence["single"],
        "body_cut": slot.name + f"/view_{front}.png",
    }
    for name, task, gate in (
        ("no_eyes", "Remove the eyes and lashes only. Keep brows.", face),
        ("no_brows", "Remove the eyebrows only. Keep eyes.", face),
        ("bare", "Remove eyes, lashes, brows and eyelid lines.", face),
        ("no_ponytail", "Remove the ponytail only. Keep the face and fringe.", hair),
    ):
        progress(name)
        path = draw(
            task + " Keep position, expression, camera and all other pixels identical.",
            [slot / "original.png"],
            (1024, 1024),
            name,
        )
        with Image.open(path) as out:
            info = design.validate_edit(original, out, gate)
            dx, dy = info["shift"]
            aligned = out.convert("RGB").transform(
                original.size, Image.Transform.AFFINE, (1, 0, -dx, 0, 1, -dy), fillcolor="white"
            )
            if name in ("no_eyes", "no_brows"):
                if name == "no_eyes":
                    eyes = features.eyes(original, aligned)
                    boxes = list(eyes.boxes.values())
                else:
                    brows = features.brows(original, aligned, eyes)
                    boxes = [brows.measure[s]["box"] for s in ("l", "r")]
                region = np.zeros_like(hair)
                for x0, y0, x1, y1 in boxes:
                    region[y0 : y1 + 1, x0 : x1 + 1] = True
                feature_regions |= region
            elif name == "bare":
                region = feature_regions
            else:
                region = hair
            outside = float(
                np.abs(np.asarray(aligned, float) - np.asarray(original, float))[~region].mean() / 255
            )
            if outside > 0.02:
                raise ValueError(f"{name} 특징 상자 밖 차이 {outside:.4f}")
            info["outside"] = outside
            aligned.save(slot / (name + ".png"))
        edits[name] = info
        labels[name] = slot.name + "/" + name + ".png"
    return evidence, edits, labels


def submit(pack, root, options):
    root = Path(root)
    if options.get("job"):
        job = str(options["job"])
        if not re.fullmatch(r"design_v[1-9][0-9]*", job):
            raise ValueError("설정화 판 번호 오류")
        return json.loads(ledger.inside(root, job + "/status.json").read_text("utf8"))
    if not str(options.get("prompt", "")).strip():
        raise ValueError("설정화 설명 필요")
    if bool(options.get("who")) != bool(options.get("why")):
        raise ValueError("기록자와 선택 이유가 함께 필요하다")
    slot = ledger.new_slot(root, "design")

    def status(state, **extra):
        row = {"ok": state != "failed", "state": state, "job": slot.name, "folder": str(slot), **extra}
        ledger.write_json(slot / "status.json", row)
        return row

    queued = status("queued")

    def worker():
        try:
            from ...genimage_tools import make_image_runner

            runner = make_image_runner(pack.config, slot)
            runner.prefer_flux3 = True

            def draw(prompt, refs, dims, name):
                result = runner.generate(prompt, refs=refs, dims=dims, name=name)
                if not result["ok"]:
                    raise ValueError(result["error"])
                return Path(result["image"])

            info, edits, labels = workflow(
                root,
                slot,
                options,
                draw,
                lambda p, v: bake(pack.runner, p, v),
                lambda step: status("running", step=step),
            )
            ledger.record(
                root,
                slot.name,
                {**info, "ok": True, "edits": edits},
                images=labels,
                drop_images=("multiview",)
                if info.get("multiview") == "불가 · 실행기 판"
                else (),
                chain={"carve_views": info["carve_views"]}
                if "carve_views" in info
                else {},
                who=options.get("who"),
                why=options.get("why"),
            )
            file_keys = ["single", "sheet", "source_sheet"]
            if info.get("multiview", "").endswith(".glb"):
                file_keys.append("multiview")
            files = {
                key: str(ledger.inside(root, info[key]))
                for key in file_keys
                if key in info
            }
            status(
                "done",
                models=info,
                edits=edits,
                files=files,
                **({"note": info["note"]} if "note" in info else {}),
            )
        except Exception as exc:
            path = slot / "models.json"
            info = json.loads(path.read_text("utf8")) if path.is_file() else {}
            ledger.record(root, slot.name, {**info, "ok": False, "error": str(exc)})
            status("failed", error=str(exc), models=info)

    Thread(target=worker, name=slot.name, daemon=True).start()
    return queued
