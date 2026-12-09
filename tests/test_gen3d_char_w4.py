"""Offline clean installs and face-local correction regressions."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pytest


def binary(folder, mv):
    if os.name == "nt":
        name = "trellis-cli.exe"
        source = folder / "help.cs"
        source.write_text(
            'class App { static void Main(string[] a) { if (a.Length==1 && a[0]=="--help") System.Console.WriteLine("'
            + ("--view IMAGE:ANGLE" if mv else "--viewer")
            + '"); } }'
        )
        compiler = next(Path(os.environ["WINDIR"]).glob("*/Framework*/v4.*/csc.exe"))
        subprocess.run(
            [compiler, "/nologo", "/out:" + str(folder / name), source], check=True
        )
    else:
        name = "trellis-cli"
        (folder / name).write_text(
            "#!/bin/sh\necho " + ("--view IMAGE:ANGLE" if mv else "--viewer") + "\n"
        )
    return folder / name


@pytest.mark.parametrize(
    "case",
    ["preferred", "preferred_no_view", "draft", "missing", "bad_hash", "both_bad"],
)
def test_guest_install(tmp_path, case, monkeypatch):
    from alture_jarvis import pack_models as pm
    from alture_jarvis.gen3d.runner import Gen3DRunner, models_ready

    mirror = tmp_path / "zips"
    mirror.mkdir()
    raw = json.loads(
        (Path(__file__).parents[1] / "packs/gen3d/pack.json").read_text("utf8")
    )["models"][0]
    preferred = raw["preferred_release"]
    preferred["source"] = {**raw["source"], "asset": "local-mv.zip"}
    for spec, mv in ((raw, False), (preferred, True)):
        exe = binary(tmp_path, mv and case != "preferred_no_view")
        archive = mirror / spec["source"]["asset"]
        with ZipFile(archive, "w") as z:
            z.write(exe, exe.name)
        spec["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        if not mv:
            raw["size"] = archive.stat().st_size
        if mv and case == "draft":
            spec["sha256"] = ""
        if mv and case == "missing":
            archive.unlink()
        if (mv and case == "bad_hash") or case == "both_bad":
            spec["sha256"] = "0" * 64
    (model,) = pm.parse_models("gen3d", [raw])
    packs = SimpleNamespace(packs={"gen3d": SimpleNamespace(models=[model])})

    def offline(*args):
        raise OSError("offline")

    guest = tmp_path / "guest"
    fetch = pm.ModelFetcher(
        packs, guest, mirror_dir=mirror, opener=offline, platform=("win", "x64")
    )
    status = fetch.fetch("gen3d", wait=True)
    records = []

    def save():
        (tmp_path / "guest_receipt.json").write_text(
            json.dumps(
                {
                    "case": case,
                    "state": status["state"],
                    "error": status["error"],
                    "requests": records,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf8",
        )

    if case == "both_bad":
        save()
        assert status["state"] == "failed" and "sha256" in status["error"]
        assert not (fetch.target_dir("gen3d", model) / exe.name).exists()
        return
    assert status["all_ready"] and status["state"] == "done"
    target = fetch.target_dir("gen3d", model)
    installed = target / exe.name
    if os.name != "nt":
        installed.chmod(0o755)
    assert fetch._is_ready("gen3d", model)
    from PIL import Image

    weights = guest / "weights"
    weights.mkdir()
    for name in models_ready(weights):
        (weights / name).write_bytes(b"test fixture")
    runner = Gen3DRunner(guest / "jobs", target, weights)
    monkeypatch.setattr(runner, "_start_next_locked", lambda: None)
    front = tmp_path / "front.png"
    Image.new("RGB", (8, 8), "white").save(front)
    for count in (0, 3):
        extra = []
        for i, angle in enumerate((-30, 90, 180)[:count]):
            side = tmp_path / f"side{i}.png"
            Image.new("RGB", (8, 8), (32 * i, 60, 120)).save(side)
            extra.append((side, angle))
        job_id = runner.submit(front, views=extra)
        job = runner._jobs[job_id]
        assert len(job.views) == count and all(p.is_file() for p, _ in job.views)
        cmd = runner.prepare_command(job, installed, tmp_path / "output.glb")
        assert cmd.count("--view") == (count if case == "preferred" else 0)
        assert job.engine["source"] == (
            "우리 판" if case in ("preferred", "preferred_no_view") else "공식"
        )
        assert job.engine["supports_view"] == (case == "preferred")
        if count and case != "preferred":
            assert job.engine["multiview"] == "불가 · 실행기 판"
            from alture_jarvis.gen3d_tools import finish_note

            assert "정면 한 장" in finish_note(
                "guest", {"state": "done", "receipt": {"engine": job.engine}}
            )
        records.append({"engine": job.engine, "requested": count, "argv": cmd})
    save()


def test_face_profile_and_cap():
    from alture_jarvis.gen3d.char import carve

    observed = dict(eye=24, mouth=48, chin=72, widths=[32, 22, 12], center=50)
    target = dict(eye=24, mouth=48, chin=68, widths=[28, 22, 12], center=50)
    pts = np.array(
        [
            [66.0, 49.0, 1.0],
            [61, 60, 1],
            [56, 67.2, 1],
            [50, 72, 1],
            [50, 24, 1],
            [66, 49, -1],
        ]
    )
    moved = carve.profile_delta(pts, observed, target, front_depth=0, cap=10)
    assert np.linalg.norm(moved[0]) > 1 and moved[0, 0] < 0
    assert moved[3, 1] < 0 and np.all(moved[4:] == 0)
    assert (
        np.linalg.norm(
            carve.profile_delta(pts, observed, target, front_depth=0, cap=0.2), axis=1
        ).max()
        <= 0.20001
    )


def test_reference_palette_and_iris():
    from alture_jarvis.gen3d.char import color

    old = np.array(
        [[[0.3, 0.10, 0.09], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [0.9, 0.6, 0.5]]]
    )
    ref = np.array(
        [[[0.2, 0.6, 0.3], [0.21, 0.58, 0.31], [0.6, 0.8, 0.6], [0.9, 0.6, 0.5]]]
    )
    mask = np.array([[True, True, True, False]])
    out, palette = color.paint_iris(
        old, mask, ref, np.array([[True, True, False, False]])
    )
    assert out[0, 0, 1] > out[0, 0, 0]
    assert np.any(np.all(palette == 0, axis=1))
    np.testing.assert_array_equal(out[0, 1:], old[0, 1:])


def test_capability_cache_is_keyed_by_content(tmp_path, monkeypatch):
    from alture_jarvis.gen3d import runner

    probe = tmp_path / "sample"
    calls = []

    def help_text(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout=probe.read_bytes())

    monkeypatch.setattr(runner, "_HELP_BY_SHA", {})
    monkeypatch.setattr(runner.subprocess, "run", help_text)
    probe.write_bytes(b"--viewer")
    assert not runner.engine_info(probe, tmp_path)["supports_view"]
    assert not runner.engine_info(probe, tmp_path)["supports_view"]
    probe.write_bytes(b"Options: --view=path:angle")
    assert runner.engine_info(probe, tmp_path)["supports_view"] and len(calls) == 2


def test_official_design_uses_one_glb(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw
    from alture_jarvis.gen3d.char import design_job, design
    from alture_jarvis.gen3d.glb import Mesh

    sheet = tmp_path / "sheet.png"
    im = Image.new("RGBA", (120, 320))
    pen = ImageDraw.Draw(im)
    pen.rectangle((50, 70, 70, 300), fill="brown")
    pen.ellipse((33, 10, 87, 83), fill="tan")
    im.save(sheet)
    monkeypatch.setattr(design, "split_sheet", lambda _: ([im] * 4, []))
    monkeypatch.setattr(
        design,
        "turnaround_angles",
        lambda *a: pytest.fail("single executable used as MV"),
    )
    mesh = Mesh(np.array([[-1, -1, 0], [1, -1, 0], [0, 1, 0]]), np.array([[0, 1, 2]]))
    monkeypatch.setattr(design_job, "read_glb", lambda p: mesh)
    slot = tmp_path / "design_v1"
    slot.mkdir()

    def draw(*args):
        if args[-1] == "sheet":
            return sheet
        raise ValueError("end after model stage")

    def bake(p, views):
        assert not views
        return sheet, "test", {"supports_view": False, "source": "공식"}

    with pytest.raises(ValueError, match="end after model stage"):
        design_job.workflow(
            tmp_path,
            slot,
            {"prompt": "turn", "front_index": 0, "held_out": True},
            draw,
            bake,
            lambda step: None,
        )
    evidence = json.loads((slot / "models.json").read_text("utf8"))
    assert evidence["multiview"] == "불가 · 실행기 판" and "multi_job" not in evidence
    assert (slot / "single.glb").is_file() and not (slot / "multiview.glb").exists()


def test_contour_reads_jaw_in_front_of_neck():
    from PIL import Image, ImageDraw
    from alture_jarvis.gen3d.char import carve

    im = Image.new("RGB", (140, 150), "white")
    pen = ImageDraw.Draw(im)
    pen.rectangle((30, 60, 110, 149), fill=(172, 106, 79))
    pen.polygon(
        [(17, 20), (123, 20), (105, 70), (70, 120), (35, 70)], fill=(217, 158, 123)
    )
    pen.line((62, 70, 78, 70), fill="black")
    result = carve.read_profile(
        im,
        dict(
            center=70,
            eye=40,
            mouth=70,
            chin=120,
            left=[39, 53, 63],
            right=[102, 87, 77],
        ),
    )
    assert np.allclose(result["widths"], [63, 35, 14], atol=3)
    assert result["lower"] == pytest.approx(50 / 80, abs=0.012)


def test_radius_margin_keeps_the_original_gate():
    from alture_jarvis.gen3d.char import assemble

    o = np.zeros(3)
    receipt = assemble.validate(o, 1, o, 1.01903)
    assert receipt["radius_warning"] and receipt["radius_margin_pp"] == pytest.approx(
        0.097
    )
    assert not assemble.validate(o, 1, o, 1.018)["radius_warning"]
    with pytest.raises(ValueError):
        assemble.validate(o, 1, o, 1.0201)


def test_iris_box_transfer_survives_wrong_baked_hue():
    from PIL import Image, ImageDraw
    from alture_jarvis.gen3d.char import color

    ref = Image.new("RGBA", (100, 100), (224, 159, 125, 255))

    def eyes(im, dy, fill):
        p = ImageDraw.Draw(im)
        for x in (32, 63):
            p.ellipse((x - 7, 52 + dy, x + 7, 61 + dy), fill="white", outline="black")
            p.ellipse((x - 4, 52 + dy, x + 4, 60 + dy), fill=fill)
            p.ellipse((x - 1, 54 + dy, x + 1, 56 + dy), fill="black")

    eyes(ref, 0, (42, 110, 70))
    burned = Image.new("RGBA", ref.size, (206, 144, 111, 255))
    eyes(burned, -4, (119, 55, 38))
    regions = color.iris_regions(ref)
    assert len(regions) == 2 and not color.iris_regions(burned)
    eyes2 = color.locate_baked_irises(ref, burned, regions)
    assert len(eyes2) == 2
    assert abs(eyes2[0][0][1] - (regions[0][0][1] - 4)) < 1
    assert not eyes2[0][1][51, 32]


def test_part_swatches_follow_luminance_rank():
    from alture_jarvis.gen3d.char import color

    # Opposing hue channels make independent channel sorting give a different palette.
    ref = np.array([[0.4, 0.01, 0.05], [0.02, 0.3, 0.08], [0.02, 0.6, 0.15]])
    tex = np.repeat([[0.1], [0.3], [0.7]], 3, axis=1)
    palette = color.ranked_palette(ref, count=3)
    np.testing.assert_array_equal(palette[0], np.zeros(3))
    np.testing.assert_allclose(color.by_rank(tex, tex, palette), ref)


def test_face_smoothing_welds_seams_and_keeps_fixed_surface():
    from alture_jarvis.gen3d.char.carve import smooth_face_offsets

    points = np.array([[0.0, 0, 0], [1.0, 0, 0], [0.0, 1, 0], [0.0, 0, 0]])
    edges = np.array([[0, 1], [3, 2], [1, 2]])
    offsets = np.array([[1.0, 0, 0], [0, 0, 0], [0, 0, 0], [1, 0, 0]])
    got = smooth_face_offsets(points, edges, offsets)
    assert 0 < got[0, 0] < 1
    np.testing.assert_equal(got[0], got[3])
    np.testing.assert_equal(got[1:3], 0)


def test_held_jaw_cannot_trade_width_for_a_better_overlap():
    from alture_jarvis.gen3d.char import carve

    def profile(widths, shift=0.0):
        half = np.asarray(widths) / 2
        return dict(
            center=50.0,
            mouth=40.0,
            chin=80.0,
            rows=[44.0, 60.0, 72.0],
            left=50 - half + shift,
            right=50 + half + shift,
            widths=widths,
        )

    reference = profile([40, 28, 12])
    before = profile([52, 28, 12])
    assert carve.preserves_profile(reference, before, reference)
    wider_mid = profile([40, 30, 12])
    assert carve.jaw_iou(wider_mid, reference) > carve.jaw_iou(before, reference)
    assert not carve.preserves_profile(wider_mid, before, reference)
    assert not carve.preserves_profile(profile([40, 28, 12], 10), before, reference)


def test_sclera_and_lashes_stay_out_of_hair_swatches():
    from alture_jarvis.gen3d.char.color import eye_protection

    rgb = np.full((20, 30, 3), [0.84, 0.56, 0.49])
    iris = np.zeros(rgb.shape[:2], bool)
    iris[9, 12] = True
    rgb[9, 7] = [0.55, 0.55, 0.58]
    rgb[6, 11] = [0.08, 0.07, 0.07]
    rgb[0, 0] = [0.55, 0.55, 0.58]
    _, keep = eye_protection(rgb, [([9, 7, 16, 12], iris)])
    assert keep[9, 7] and keep[6, 11] and keep[9, 12]
    assert not keep[9, 8] and not keep[0, 0]


def test_help_mention_is_not_an_available_option(tmp_path, monkeypatch):
    from alture_jarvis.gen3d import runner

    exe = tmp_path / "help"
    exe.write_bytes(b"negative example")
    monkeypatch.setattr(runner, "_HELP_BY_SHA", {})
    monkeypatch.setattr(
        runner.subprocess,
        "run",
        lambda *args, **kw: SimpleNamespace(
            returncode=0,
            stdout=b"This build does not support --view.\nSee --view below in older versions.",
        ),
    )
    assert not runner.engine_info(exe, tmp_path)["supports_view"]
