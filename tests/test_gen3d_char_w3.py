import numpy as np
import pytest
from PIL import Image, ImageDraw


def test_registration_tracks_skin_when_hair_grows():
    from alture_jarvis.gen3d.char import chain

    def head(wide):
        im = Image.new("RGBA", (120, 120))
        d = ImageDraw.Draw(im)
        d.ellipse((45 - wide, 3, 75 + wide, 67), fill="#968777")
        d.ellipse((42, 34, 78, 80), fill="#f5ab82")
        d.rectangle((54, 78, 65, 96), fill="#f5ab82")
        return im

    body = Image.new("RGBA", (200, 400))
    body.paste(head(23).resize((60, 60), Image.Resampling.NEAREST), (70, 5))
    ImageDraw.Draw(body).rectangle((70, 55, 129, 394), fill="#223153")
    a = chain.head_registration(head(0), body, low=0.4, high=0.6, step=0.01)
    b = chain.head_registration(head(23), body, low=0.4, high=0.6, step=0.01)
    for r in (a, b):
        assert r["k"] == pytest.approx(0.5, abs=0.012)
        assert abs(r["tx"] - 70) <= 1 and abs(r["ty"] - 5) <= 1
        assert r["skin_iou"] > 0.9


def test_jaw_pair_occlusion_and_rollback():
    from alture_jarvis.gen3d.char import carve

    a = np.full((80, 120), -1, np.int8)
    a[20:65, 30:90] = 0
    for delta in (-3, 0, 3, 6, -6):
        b = a.copy()
        b[20:65] = -1
        b[20:65, 30 - delta : 90 + delta] = 0
        src, dst, miss = carve.boundaries(a, b, range(25, 60))
        assert not miss and np.max(abs(dst[:, 0] - src[:, 0])) == abs(delta)
    b = a.copy()
    b[25:60, 20:32] = 1
    assert len(carve.boundaries(a, b, range(25, 60))[2]) == 35
    assert not carve.accept_holdout({"skin": 0.81}, {"skin": 0.80})
    assert carve.accept_holdout({"skin": 0.81}, {"skin": 0.81})


def test_sheet_four_people_and_prop():
    from alture_jarvis.gen3d.char import design

    pic = Image.new("RGB", (500, 240), "white")
    d = ImageDraw.Draw(pic)
    for x in (60, 180, 300, 420):
        d.ellipse((x - 12, 30, x + 12, 54), fill="#985d45")
        d.rectangle((x - 15, 52, x + 15, 135), fill="#304154")
        d.rectangle((x - 43, 57, x + 43, 64), fill="#304154")
        for xx in (x - 12, x + 5):
            d.rectangle((xx, 120, xx + 7, 202), fill="#304154")
    d.rectangle((3, 120, 5, 200), fill="black")
    d.rectangle((12, 6, 25, 17), fill="red")
    crops, boxes = design.split_sheet(pic)
    assert len(crops) == 4 and all(x[1] >= 25 for x in boxes)
    with pytest.raises(ValueError):
        design.split_sheet(pic.crop((0, 0, 360, 240)))


@pytest.mark.parametrize("change", [-0.10, -0.05, 0, 0.05, 0.10])
def test_conical_jaw_returns_in_both_directions(change):
    from alture_jarvis.gen3d.char import carve

    # The upper contours share a spherical head. The lower cone has a known width
    # at this row. One world unit corresponds to 500 pixels in the camera.
    ref = np.full((256, 512), -1, np.int8)
    observed = ref.copy()
    for y in range(30, 220):
        r = round(np.sqrt(max(0, 100**2 - (y - 130) ** 2))) if y < 140 else 100 - (y - 140)
        ref[y, 256 - r : 257 + r] = 0
        width = round(r * (1 + change)) if y >= 140 else r
        observed[y, 256 - width : 257 + width] = 0
    src, dst, miss = carve.boundaries(observed, ref, [160])
    pts = carve.plane(src - [256, 160], 0, 0.002)
    target = carve.plane(dst - [256, 160], 0, 0.002)
    for _ in range(5):
        add = carve.deform(pts, [[0, 1]], [0, 1], target - pts, 1)
        assert np.max(np.linalg.norm(add, axis=1)) <= 0.0300001
        pts += add
    assert np.ptp(pts[:, 0]) == pytest.approx(np.ptp(target[:, 0]), rel=0.01)
    assert np.all(pts[:, 1:] == 0) and not miss


def test_geodesic_does_not_cross_gap_and_uv_seam_welds():
    from alture_jarvis.gen3d.char import carve

    p = np.array([[0, 0, 0], [0.1, 0, 0], [0.1, 0, 0], [0.2, 0, 0], [0, 0.001, 0]])
    d = carve.deform(p, [[0, 1], [2, 3]], [0], [[0.5, 0, 0]], 1)
    assert 0 < d[3, 0] < d[2, 0] == d[1, 0] < d[0, 0] == 0.03
    assert not d[-1].any()


def test_angle_scale_and_leave_one_out():
    from alture_jarvis.gen3d.char import design
    from alture_jarvis.gen3d.glb import Mesh
    from functools import lru_cache
    from PIL import ImageDraw

    v = np.array(
        [[-0.6, -1, 0.1], [0.48, -0.9, -0.6], [0.2, 1, 0.7], [-0.45, 0.15, -0.8], [0.91, 0.58, -0.1]]
    )
    tris = np.array([[0, 1, 2], [1, 2, 3], [1, 3, 4], [2, 3, 4]])
    mesh = Mesh(v, tris)
    render = lru_cache(None)(lambda a: design.silhouette(mesh, a))
    for angle in (0, 30, 90, 180):
        # Independent camera basis: positive 90 looks from +X toward the origin.
        t = np.deg2rad(angle)
        right = np.cross([0, 1, 0], [np.sin(t), 0, np.cos(t)])
        xy = np.column_stack((v @ right, -v[:, 1])) * 160 + 250
        im = Image.new("L", (500, 500))
        for tri in tris:
            ImageDraw.Draw(im).polygon([tuple(p) for p in xy[tri]], fill=255)
        result = design.find_angle(np.asarray(im) > 0, render, -20, 20, 10)
        assert abs((result["angle"] - angle + 180) % 360 - 180) <= 1
        assert result["iou"] > 0.975
    scores = design.leave_one_out(list(range(4)), tuple, lambda model, held: float(held in model), ())
    assert len(scores) == 4 and all(x["three"] == 0 for x in scores)
    unsorted = [90, 170, 0, -52]
    sheets = [Image.fromarray(np.uint8(render(a)) * 255) for a in unsorted]
    result = design.turnaround_angles(sheets, 2, render)
    assert [row["angle"] for row in result] == unsorted


def test_redraw_gate_measures_shift_and_outside():
    from alture_jarvis.gen3d.char import design
    from PIL import ImageChops

    rng = np.random.default_rng(12)
    a = rng.integers(0, 256, (96, 100, 3), dtype=np.uint8)
    mask = np.zeros((96, 100), bool)
    mask[40:50, 40:48] = True
    b = a.copy()
    b[mask] = 0
    im = Image.fromarray(a)
    assert design.validate_edit(im, ImageChops.offset(Image.fromarray(b), 2, -1), mask)["shift"] == [-2, 1]
    with pytest.raises(ValueError, match="이동"):
        design.validate_edit(im, ImageChops.offset(Image.fromarray(b), 4, 1), mask)
    with pytest.raises(ValueError, match="밖"):
        design.validate_edit(im, Image.fromarray(b // 2), mask)


def test_gen3d_head_args_and_heavy_scope(tmp_path, monkeypatch):
    from alture_jarvis.gen3d.runner import Gen3DRunner, Job
    from alture_jarvis import pack_ram
    from contextlib import nullcontext

    r = Gen3DRunner(tmp_path, tmp_path, tmp_path)
    p = tmp_path / "front.png"
    job = Job(
        "sample",
        tmp_path,
        p,
        1024,
        "trellis",
        None,
        None,
        ["glb"],
        100,
        tex_res=1024,
        mode="head",
        views=[(p, -60), (p, 90)],
    )
    cmd = r._command(job, p, tmp_path / "out.glb")
    assert cmd[cmd.index("--tex-res") + 1] == "1024" and cmd[cmd.index("--steps") + 1] == "24"
    assert [cmd[i + 1] for i, x in enumerate(cmd) if x == "--view"] == [str(p) + ":-60", str(p) + ":90"]
    flags = []
    monkeypatch.setattr(pack_ram, "outside_heavy", lambda: [])
    assert not pack_ram.heavy_busy()
    monkeypatch.setattr(pack_ram, "heavy_slot", lambda *a, **k: nullcontext({}))
    monkeypatch.setattr(r, "_acquire_gpu", lambda j: None)
    monkeypatch.setattr(r, "_run_locked", lambda j: flags.append(pack_ram.heavy_busy()))
    monkeypatch.setattr(r, "_save", lambda j: None)
    monkeypatch.setattr(r, "_start_next_locked", lambda: None)
    r._run(job)
    assert flags == [True] and not pack_ram.heavy_busy()


def test_old_face_below_new_head_remains_visible():
    from alture_jarvis.gen3d.char import assemble

    im = Image.new("RGBA", (320, 320))
    box = assemble.inspection_boxes(np.zeros(3), 1, np.zeros(3), 4)["0"]
    ImageDraw.Draw(im).rectangle((120, 120, 200, 170), fill="green")
    ImageDraw.Draw(im).rectangle((145, 184, 149, 188), fill="red")
    assert assemble.body_pixels(im, box) == 25


@pytest.mark.parametrize("factor", [0.90, 0.95, 1.0, 1.05, 1.10])
def test_spherical_head_with_conical_jaw(factor):
    from alture_jarvis.gen3d.char import carve

    rings = 31
    phase = np.arange(40) * 2 * np.pi / 40
    z = np.linspace(-0.9, 0.9, rings)
    r = np.where(z < 0, 1 + z, np.sqrt(1 - z * z))
    radius = np.where(z < 0, factor * r, r)
    pts = np.stack(
        np.broadcast_arrays(radius[:, None] * np.cos(phase), radius[:, None] * np.sin(phase), z[:, None]),
        axis=-1,
    ).reshape(-1, 3)
    idx = np.arange(rings * 40).reshape(rings, 40)
    edges = np.r_[
        np.stack((idx, np.roll(idx, 1, axis=1)), axis=-1).reshape(-1, 2),
        np.stack((idx[:-1], idx[1:]), axis=-1).reshape(-1, 2),
    ]

    def raster(v):
        shaped = v.reshape(rings, 40, 3)
        pixels = np.zeros((rings, 500), bool)
        for i, row in enumerate(shaped):
            left, right = np.rint([250 + 200 * row[:, 0].min(), 250 + 200 * row[:, 0].max()]).astype(int)
            pixels[i, left : right + 1] = True
        return np.where(pixels, 0, -1)

    target = pts.copy()
    target[:, 0] = np.tile(np.cos(phase), rings) * np.repeat(r, 40)
    reference = raster(target)
    initial_y = pts[:, 1].copy()
    ids = idx[z < 0][:, [20, 0]].ravel()
    for _ in range(5):
        src, dst, miss = carve.boundaries(raster(pts), reference, np.flatnonzero(z < 0))
        assert not miss
        dis = carve.deform(pts, edges, ids, carve.plane(dst - src, 0, 0.005), 1)
        assert np.linalg.norm(dis, axis=1).max() <= 0.03000001
        pts += dis
    row = 10
    width = np.ptp(pts.reshape(rings, 40, 3)[row, :, 0])
    assert width == pytest.approx(2 * r[row], rel=0.01)
    assert np.array_equal(pts[:, 1], initial_y)


def test_sheet_touching_hands_keep_four_distinct_bodies():
    from alture_jarvis.gen3d.char.design import split_sheet

    pic = Image.new("RGB", (460, 200), "white")
    pen = ImageDraw.Draw(pic)
    for x in (65, 175, 285, 395):
        pen.ellipse((x - 9, 20, x + 9, 38), fill="tan")
        pen.rectangle((x - 12, 37, x + 12, 112), fill="navy")
        pen.rectangle((x - 55, 48, x + 55, 56), fill="navy")
        for l in (x - 10, x + 3):
            pen.rectangle((l, 107, l + 7, 180), fill="navy")
    pen.rectangle((2, 9, 8, 17), fill="red")
    crops, boxes = split_sheet(pic)
    assert len(crops) == 4 and all(y == 20 and bottom == 181 for _, y, _, bottom in boxes)


def test_model_pair_preference_and_fallback(tmp_path, monkeypatch):
    from alture_jarvis.genimage import runner, commands

    monkeypatch.delenv("SONJARI_FLUX3_KLEIN_DIR", raising=False)
    names = [
        "flux-2-klein-4b-q8.gguf",
        "Qwen3-4B-q8.gguf",
        "full_encoder_small_decoder.safetensors",
        "flux3-image-klein-Q8.gguf",
        "Qwen3VL-4B-Instruct-Q8.gguf",
    ]
    for n in names:
        (tmp_path / n).touch()

    def discover():
        return runner.locate([], [tmp_path], trusted=lambda p: p.parent == tmp_path, prefer_flux3=True)[
            "files"
        ]

    files = discover()
    assert files["klein"].name == names[3] and files["klein_text"].name == names[4]
    cmd = commands.build(
        tmp_path / "cli", files, prompt="turnaround", out=tmp_path / "out", dims=(2048, 1024)
    )
    assert cmd[cmd.index("--steps") + 1] == "16"
    (tmp_path / names[4]).unlink()
    assert discover()["klein"].name == names[0]


def test_design_job_publishes_files_and_status(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from alture_jarvis import genimage_tools
    from alture_jarvis.gen3d.char import design_job, ledger
    from alture_jarvis.gen3d_tools import Gen3DTools

    pack = Gen3DTools(
        SimpleNamespace(documents_dir=tmp_path),
        resolve=lambda s: tmp_path / s,
        packs=SimpleNamespace(is_enabled=lambda _: True),
    )
    monkeypatch.setattr(genimage_tools, "make_image_runner", lambda c, s: SimpleNamespace())
    seen = []

    def workflow(root, slot, options, draw, bake, progress):
        progress("설정화")
        seen.append(options["prompt"])
        for f in ("single.glb", "multiview.glb"):
            (slot / f).write_bytes(b"fixture")
        return (
            {"single": slot.name + "/single.glb", "multiview": slot.name + "/multiview.glb"},
            {},
            {"body": slot.name + "/multiview.glb"},
        )

    monkeypatch.setattr(design_job, "workflow", workflow)
    queued = pack.char_design({"char_dir": "sample", "prompt": "turnaround"})
    for _ in range(3000):   # 5초 → 30초: 6갈래 부하에서 뒤 일이 5초를 넘겨 흔들림(12-04 클로드 C: 재검증)
        row = pack.char_design({"char_dir": "sample", "job": queued["job"]})
        if row["state"] in ("done", "failed"):
            break
        time.sleep(0.01)
    assert row["state"] == "done" and seen == ["turnaround"]
    saved = ledger.read(tmp_path / "gen3d" / "char" / "sample")
    assert saved["runs"][queued["job"]]["single"] == queued["job"] + "/single.glb"
    assert saved["images"]["body"] == queued["job"] + "/multiview.glb"


def test_same_leaf_lengths_and_ring_axial_clearance():
    from alture_jarvis.gen3d.char import hair

    t = np.linspace(0, 1, 64)
    curve = np.column_stack((0.01 * t * t, 0.04 + 0.25 * t, -0.40 * t))

    def project(points):
        moved = points.copy()
        moved[:, 1] += 0.05 * t**8
        return moved

    mesh = hair.strands(
        curve, np.linspace(0.018, 0.002, 64), 12, np.ones((5, 3)) * 0.6, rest_project=project
    )
    length = np.linalg.norm(np.diff(mesh["bones"], axis=0), axis=1)
    assert length[-1] == pytest.approx(length[-2], abs=1e-8)
    ring0 = hair.tie(mesh, 0.002, 0.0002)
    ring1 = hair.tie(mesh, 0.002, 0.0002, offset=0.012)
    assert np.allclose((ring1["points"] - ring0["points"]) @ mesh["axis"], 0.012)


@pytest.mark.parametrize("spoil_holdout", [False, True])
def test_carve_tool_iterates_and_restores_the_last_mesh(tmp_path, monkeypatch, spoil_holdout):
    from types import SimpleNamespace
    from pathlib import Path
    from alture_jarvis.gen3d import glb
    from alture_jarvis.gen3d.char import carve_stage, assemble

    def pic(l, r):
        im = Image.new("L", (320, 320))
        ImageDraw.Draw(im).rectangle((l, 140, r, 178), fill=255)
        return im

    slot = tmp_path / "carve_v1"
    slot.mkdir()
    source = tmp_path / "body.glb"
    source.write_bytes(b"original")
    pic(72, 248).save(tmp_path / "fit.png")
    pic(80, 240).save(tmp_path / "held.png")
    points = np.array([[-0.08, 0, 0], [0.08, 0, 0]])

    def host(name, **opts):
        if "dump" in opts:
            np.savez(opts["dump"], world=points, edges=[[0, 1]])
        moved = np.load(opts["delta"]) if "delta" in opts else np.zeros_like(points)
        for view in opts["views"]:
            if "rays" in view:
                np.save(view["hits"], [int(x >= 160) for x, y in view["rays"]])
            else:
                if view["angle"] == 0:
                    im = pic(round(80 + 1000 * moved[0, 0]), round(240 + 1000 * moved[1, 0]))
                else:
                    im = pic(80, 239 if spoil_holdout and moved.any() else 240)
                im.save(view["render"])
        if "output" in opts:
            Path(opts["output"]).write_bytes(b"trial")

    views = [{"image": "fit", "angle": 0, "rows": [140, 179]}, {"image": "held", "angle": 90, "held": True}]
    stage = SimpleNamespace(
        slot=slot,
        options={"views": views},
        data={"chain": {}},
        host=host,
        asset=lambda key: source if key == "body" else tmp_path / (key + ".png"),
    )
    monkeypatch.setattr(glb, "read_glb", lambda p: None)
    monkeypatch.setattr(assemble, "sphere", lambda p: (np.zeros(3), 0.1))
    monkeypatch.setattr(
        carve_stage,
        "camera",
        lambda m, im, a: (im.copy(), dict(angle=a, span=0.32, target=[0, 0, 0]), None),
    )
    monkeypatch.setattr(carve_stage, "labels", lambda im: np.where(np.asarray(im) > 127, 0, -1))
    out = carve_stage.run(stage)
    assert out["accepted"] != spoil_holdout
    if spoil_holdout:
        assert out["before"] == out["after"] and (slot / "carved.glb").read_bytes() == b"original"
    else:
        assert len(out["iterations"]) == 3 and out["after"][0]["skin"] == 1
        assert out["max_applied"] == pytest.approx(0.008) and out["max_move"] == pytest.approx(0.003)


@pytest.mark.parametrize("held_out",[False,True])
def test_design_default_bakes_both_models_and_checks_four_edits(tmp_path, monkeypatch,held_out):
    from alture_jarvis.gen3d.char import design, design_job, ledger
    from alture_jarvis.gen3d.glb import Mesh

    slot = tmp_path / "design_v1"
    slot.mkdir()
    im = Image.new("RGBA", (120, 320))
    pen = ImageDraw.Draw(im)
    pen.rectangle((50, 80, 69, 304), fill="#405066")
    pen.ellipse((30, 11, 89, 82), fill="#754994")
    pen.ellipse((35, 27, 84, 83), fill="#f3ab82")
    for x in (41, 69):
        pen.rectangle((x, 42, x + 9, 44), fill="#a14424")
        pen.rectangle((x, 50, x + 9, 55), fill="#151e1a")
    sheet = tmp_path / "sheet.png"
    im.save(sheet)
    monkeypatch.setattr(design, "split_sheet", lambda _: ([im.copy() for _ in range(4)], []))
    monkeypatch.setattr(
        design, "turnaround_angles", lambda c, f, r: [{"angle": a} for a in (0, -60, 90, 180)]
    )
    mesh = Mesh(np.array([[-0.4, -1, 0.5], [0.3, 1, 0], [0.4, -1, -0.4]]), np.array([[0, 1, 2]]))
    monkeypatch.setattr(design_job, "read_glb", lambda _: mesh)
    submitted = []

    def model(p, views):
        name = f"made{len(submitted)}"
        path = tmp_path / (name + ".glb")
        path.write_bytes(name.encode())
        submitted.append((p, views))
        return path, name

    def draw(prompt, refs, dims, name):
        if name == "sheet":
            assert refs == [] and dims == (2048, 1024)
            return sheet
        assert refs == [slot / "original.png"] and dims == (1024, 1024)
        ar = np.array(Image.open(refs[0]).convert("RGB"))
        y, x = np.mgrid[:1024, :1024]
        eye = (ar[..., 0] < 65) & (ar[..., 1] < 70)
        brow = (ar[..., 0] > 125) & (ar[..., 0] < 185) & (ar[..., 1] < 98) & (ar[..., 2] < 83)
        erase = np.zeros(eye.shape, bool)
        if name in ("no_eyes", "bare"):
            erase |= eye
        if name in ("no_brows", "bare"):
            erase |= brow
        ar[erase] = [243, 171, 130]
        if name == "no_ponytail":
            ar[(y < 180) & (ar[..., 2] > ar[..., 0])] = 255
        path = tmp_path / (name + ".png")
        Image.fromarray(ar).save(path)
        return path

    evidence, edits, labels = design_job.workflow(
        tmp_path, slot, {"prompt": "turnaround", "front_index": 0,"held_out":held_out}, draw, model, lambda s: None
    )
    assert len(submitted) == (7 if held_out else 2) and not submitted[0][1]
    if held_out:
        assert not submitted[2][1] and submitted[2][0].name!="view_0.png"
        for i,fold in enumerate(evidence["fold_inputs"]):
            assert sorted(fold["input_indices"]+[i])==list(range(4))
    assert [angle for _, angle in submitted[1][1]] == [-60, 90, 180]
    assert {k for k in edits} == {"no_eyes", "no_brows", "bare", "no_ponytail"}
    assert all(v["outside"] <= 0.02 for v in edits.values())
    assert all(ledger.inside(tmp_path, n).is_file() for n in labels.values())
    assert (slot / "sheet.png").is_file() and evidence["single"] != evidence["multiview"]


def test_head_box_reaches_chin_and_ear_beyond_sphere():
    from alture_jarvis.gen3d.char import assemble

    z = np.repeat(np.linspace(-1.4, -0.2, 400), 12)
    x = np.tile(np.linspace(-0.25, 0.25, 12), 400)
    depth = np.where(z > -0.95, -0.9, -0.2)
    depth[np.abs(z + 0.57) < 0.025] = 0.5
    pts = np.c_[x, depth, z]
    jaw = assemble.jaw_plane(pts, np.zeros(3), 1, -0.75)
    assert jaw == pytest.approx(-0.95, abs=0.03)
    ear = np.vstack((pts, [-1.35, 0, 0], [0, 0, 1.2]))
    box = assemble.inspection_boxes(np.zeros(3), 1, np.zeros(3), 4, jaw=jaw, head=ear)["0"]
    assert box[0] <= 52 and box[1] <= 64 and box[3] >= 233
    with pytest.raises(ValueError, match="경계"):
        assemble.jaw_plane(np.c_[x, np.zeros_like(x), z], np.zeros(3), 1, -0.75)


def test_chin_height_moves_in_screen_plane_until_hair_covers_edge():
    from alture_jarvis.gen3d.char import carve

    a = np.full((80, 100), -1, int)
    a[14:56, 30:70] = 0
    b = np.full_like(a, -1)
    b[14:60, 30:70] = 0
    rows = range(24, 65)
    lateral, _, _ = carve.boundaries(a, b, rows)
    src, dst = carve.chin_boundaries(a, b, rows, lateral)
    step = carve.plane(dst - src, 30, 0.005)
    assert len(src) == 40 and np.allclose(step, [0, 0, -0.02])
    b[60, 30:70] = 1
    assert not len(carve.chin_boundaries(a, b, rows, lateral)[0])


def test_small_detached_ear_piece_below_chin_counts():
    from alture_jarvis.gen3d.char import assemble

    im = Image.new("RGBA", (320, 320))
    d = ImageDraw.Draw(im)
    d.rectangle((130, 240, 190, 319), fill="red")
    box = [70, 15, 248, 245]
    assert assemble.jaw_fragments(im, box, 85) == 0
    d.rectangle((101, 249, 102, 251), fill="red")
    assert assemble.body_pixels(im, [70, 15, 125, 245]) == 0
    assert assemble.jaw_fragments(im, box, 85) == 6
