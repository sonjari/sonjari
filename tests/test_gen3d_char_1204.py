from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter


def images():
    rng = np.random.default_rng(13)
    skin = Image.fromarray(rng.integers(160, 235, (256, 256, 3), dtype=np.uint8)).filter(ImageFilter.GaussianBlur(1))
    eyes, brows = skin.copy(), skin.copy()
    for x in (56, 155):
        ImageDraw.Draw(eyes).rectangle((x, 119, x+39, 130), fill=(24, 25, 22))
        ImageDraw.Draw(brows).rectangle((x, 103, x+39, 107), fill=(75, 66, 55))
    original = np.minimum(np.asarray(eyes), np.asarray(brows))
    return Image.fromarray(original), brows, eyes


def test_eye_boxes():
    from alture_jarvis.gen3d.char import face
    a, b, _ = images()
    eyes = face.eyes(a, b)
    assert eyes.boxes == {"l": [54, 117, 97, 132], "r": [153, 117, 196, 132]}


@pytest.mark.parametrize("shift", [False, True])
def test_refuse_bad_pair(shift):
    from alture_jarvis.gen3d.char import face
    a, b, _ = images()
    edited = Image.fromarray(np.roll(np.asarray(b), 8, axis=1)) if shift else a
    with pytest.raises(ValueError, match="정렬|눈"):
        face.eyes(a, edited)


def test_lash():
    from alture_jarvis.gen3d.char import face
    d = np.zeros((60, 90))
    d[41, 10:70] = 1
    alpha = face.eye_alpha(d, d > 0)
    assert np.asarray(alpha)[41, 40] >= 128
    old = Image.fromarray((d * 255).astype('uint8')).filter(ImageFilter.GaussianBlur(2.5))
    assert np.asarray(old)[41, 40] < 128
    assert np.asarray(alpha)[0, 40] == 0
    gate = np.zeros_like(d, dtype=bool)
    gate[30, 40] = True
    cropped = np.asarray(face.eye_alpha(np.ones_like(d), gate))
    assert cropped[30, 55] > 0 and cropped[30, 56] == 0


@pytest.mark.parametrize("single_band", [True, False])
def test_difference_is_two_supported_eyes(single_band):
    from alture_jarvis.gen3d.char import face
    _, clean, _ = images()
    edited = clean.copy()
    draw = ImageDraw.Draw(edited)
    if single_band:
        draw.rectangle((72, 113, 185, 135), fill="black")
    else:
        draw.point((72, 125), fill="black")
        draw.point((185, 125), fill="black")
    with pytest.raises(ValueError, match="눈"):
        face.eyes(edited, clean)


def test_scale_expands():
    from alture_jarvis.gen3d.char.chain import head_registration
    head = Image.new("RGBA", (100, 100))
    ImageDraw.Draw(head).ellipse((10, 0, 90, 90), fill="white")
    body = Image.new("RGBA", (200, 260))
    body.paste(head.resize((40, 40), Image.Resampling.BILINEAR), (80, 10))
    ImageDraw.Draw(body).rectangle((70, 65, 130, 249), fill="white")
    result = head_registration(head, body, low=.20, high=.30, step=.01)
    assert result["k"] == pytest.approx(.40, abs=.011)
    assert result["iou"] > .95
    with pytest.raises(ValueError, match="경계"):
        head_registration(head, body, low=.20, high=.30, step=.01, expansions=0)


def test_coordinate_roundtrip():
    from alture_jarvis.gen3d.char.chain import MeshFrame, cut_to_picture, picture_to_cut
    frame = MeshFrame.from_vertices([[0, 5, -1], [2, 9, 3]], [10, 20, 30, 70])
    assert np.allclose(frame.pixel_to_mesh((15, 30)), [1, 3])
    assert np.allclose(frame.mesh_to_pixel((1, 3)), [15, 30])
    mapping = {"s": 2, "tx": 7, "ty": -4}
    assert np.allclose(picture_to_cut(cut_to_picture((3, 8), mapping), mapping), (3, 8))


def test_align_odd_and_map_cut():
    from alture_jarvis.gen3d.char import chain
    a, _, _ = images()
    shifted = Image.fromarray(np.roll(np.asarray(a), (1,-1), axis=(0,1)))
    assert chain.align(a, shifted) == (1, -1, 0)
    cut = Image.new("RGBA", (92, 112))
    source = a.crop((21, 18, 96, 110))
    cut.paste(source, (10, 14))
    mapping = chain.cut_map(cut, a)
    assert mapping["cut_bbox"] == [10, 84, 14, 105]
    assert mapping["orig_from_cut"]["tx"] == 11
    assert mapping["orig_from_cut"]["ty"] == 4
    assert mapping["err"] == 0


def test_atomic_failure(tmp_path, monkeypatch):
    from alture_jarvis.gen3d.char import ledger
    ledger.from_folder(tmp_path, {})
    original = (tmp_path/"char.json").read_bytes()
    def fail_replace(*args):
        raise OSError("replace interrupted")
    monkeypatch.setattr(ledger.os, "replace", fail_replace)
    with pytest.raises(OSError, match="interrupted"):
        ledger.record(tmp_path, "face_v1", {"value":1}, who="tester", why="선택")
    assert (tmp_path/"char.json").read_bytes() == original
    assert {p.name for p in tmp_path.iterdir()} == {"char.json", ".char.lock"}


@pytest.mark.parametrize("hair", [(242, 208, 182), (104, 63, 37)])
def test_colored_hair_and_shaded_skin(hair):
    from alture_jarvis.gen3d.char.parts import masks
    from alture_jarvis.gen3d.fidelity import part_overlap
    img = Image.new("RGBA", (120, 140))
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 10, 99, 120), fill=hair)
    draw.rectangle((35, 47, 84, 113), fill=(198, 143, 119))
    shade = (113, 99, 95) if hair[0] > 200 else (101, 108, 112)
    draw.rectangle((35, 47, 60, 113), fill=shade)
    parts = masks(img)
    truth = np.asarray(img)[..., :3]
    hair_px = (truth == hair).all(-1)
    shade_px = (truth == shade).all(-1)
    assert parts["skin"][hair_px].sum() == 0
    assert parts["hair"][hair_px].all()
    assert parts["skin"][shade_px].mean() >= .95
    assert not np.any(parts["skin"] & parts["hair"])
    assert np.array_equal(sum(v.astype(int) for v in parts.values()), np.asarray(img)[..., 3] > 127)
    assert part_overlap(img, img)["skin"]["iou"] == 1
    old = ((truth.max(-1) - truth.min(-1)) > .18 * truth.max(-1))
    old &= (truth[..., 0] > truth[..., 2]) & (np.asarray(img)[..., 3] > 127)
    old = np.asarray(Image.fromarray(np.uint8(old)*255).filter(ImageFilter.MedianFilter(5))) > 127
    assert old[hair_px].mean() > .95
    assert old[shade_px].mean() < .05


def test_ledger_versions(tmp_path):
    from alture_jarvis.gen3d.char import ledger
    images()[0].save(tmp_path / "original.png")
    ledger.from_folder(tmp_path, {"original": "original.png"})
    with pytest.raises(FileExistsError):
        ledger.from_folder(tmp_path, {"original": "original.png"})
    def record(i):
        slot = ledger.new_slot(tmp_path, "face")
        ledger.record(tmp_path, slot.name, {"i": i}, who="tester", why="선택")
        return slot
    with ThreadPoolExecutor(4) as pool:
        assert len(set(pool.map(record, range(6)))) == 6
    data = ledger.read(tmp_path)
    assert len(data["touches"]) == len(data["runs"]) == 6
    assert all(set(t) == {"who", "what", "why", "at"} for t in data["touches"])


def test_face_sheet(tmp_path):
    from alture_jarvis.gen3d.char import ledger, tools
    names = ["original", "no_eyes", "no_brows"]
    for name, im in zip(names, images()):
        im.save(tmp_path / (name+".png"))
    ledger.from_folder(tmp_path, {n: n+".png" for n in names})
    result = tools.make_face(tmp_path, {"crease": "none", "who": "tester", "why": "비교"})
    assert result["ok"] and result["metrics"]["crease_offset"] == 0
    from pathlib import Path
    for p in result["files"].values():
        assert Path(p).is_file()
    sheet = tools.make_sheet(tmp_path, [{"title":"시안","image":"face_v1/preview.png","numbers":{"gap":.5}},
                                        {"title":"다음 판","image":"missing.png"}])
    import json
    cells = json.loads(Path(sheet["files"]["json"]).read_text("utf8"))["cells"]
    assert [c["present"] for c in cells] == [True, False]
    assert cells[0]["numbers"]["gap"] == .5


def test_small_brow_bias_only():
    from alture_jarvis.gen3d.char import face
    a, no_eyes, no_brows = images()
    eye = face.eyes(a, no_eyes)
    for bias in (7, 16):
        other = Image.fromarray(np.asarray(no_brows) - bias)
        if bias == 7:
            metrics = face.brows(a, other, eye).outside
            assert metrics["raw"] > .02 and metrics["residual"] < .001
        else:
            with pytest.raises(ValueError, match="정렬"):
                face.brows(a, other, eye)


def test_outside_eye_error():
    from alture_jarvis.gen3d.char import face
    original, erased, _ = images()
    edited = np.array(erased)
    edited[:60] -= 32
    with pytest.raises(ValueError, match="정렬"):
        face.eyes(original, Image.fromarray(edited))


def test_lid_gauge_and_controls():
    from alture_jarvis.gen3d.char import face
    original, erased, bare_brow = images()
    eye = face.eyes(original, erased)
    brow = face.brows(original, bare_brow, eye)
    original_gap = face.edit_brows(original, eye, brow, face.settings({"brow":"orig"}))[2]
    knobs = face.settings({"brow":"mid","gap":.45,"spread":.1,"thick":.7,"gray":.6,"rot":2})
    assert list(knobs.values()) == [2,.1,.45,.7,.6]
    preview, _, ratios = face.edit_brows(original, eye, brow, knobs)
    assert all(g < orig for g, orig in zip(ratios["gap_over_eye_w"], original_gap["gap_over_eye_w"]))
    assert ratios["inner_gap_over_eye_w"] > original_gap["inner_gap_over_eye_w"]
    lum = np.ones((210, 210))
    lum[65:67] = 0  # 그림자
    lum[119:121] = 0
    assert set(y for _, y in face.lid_points(lum, eye.boxes["l"], (.2,.8))) == {119}
    for name, gap in (("none",0),("narrow",.055),("mid",.075),("wide",.095)):
        _, decal, values = face.crease(preview, bare_brow, eye, name)
        if not gap:
            assert not decal.getbbox()
        else:
            assert decal.getbbox()
            assert values["l"]["gap_px_outer"] == round(43*gap, 1)


def test_reject_outside_ledger_and_sheet(tmp_path):
    from alture_jarvis.gen3d.char import ledger, tools
    ledger.from_folder(tmp_path, {})
    with pytest.raises(ValueError, match="폴더 밖"):
        tools.make_sheet(tmp_path, [{"title":"그림","image":"../outside.png"}])
    assert not (tmp_path/"sheet_v1").exists()
    assert not ledger.read(tmp_path)["runs"]


def test_register_and_dispatch(tmp_path):
    from types import SimpleNamespace
    from alture_jarvis.gen3d_tools import Gen3DTools
    from alture_jarvis.gen3d.char import ledger
    from alture_jarvis.models import RiskLevel
    config = SimpleNamespace(documents_dir=tmp_path)
    pack = Gen3DTools(config, resolve=lambda s: tmp_path/s, packs=SimpleNamespace(is_enabled=lambda _: True))
    specs = []
    pack.register(SimpleNamespace(register=specs.append))
    new = {s.name: s for s in specs if s.name.startswith("char_")}
    assert set(new) == {"char_face","char_sheet","char_assemble","char_hair","char_sway","char_color","char_carve","char_design","char_texfix"}
    assert all(s.risk_level == RiskLevel.L1 for s in new.values())
    assert set(new) <= {s["function"]["name"] for s in pack.active_ollama_tools}
    root = tmp_path/"gen3d"/"char"/"sample"
    root.mkdir(parents=True)
    ledger.from_folder(root, {})
    assert new["char_sheet"].handler({"char_dir":"sample","cells":[{"title":"없음"}]})["ok"]
    with pytest.raises(ValueError, match="캐릭터 폴더"):
        pack.char_sheet({"char_dir": str(tmp_path), "cells":[]})
    pack.packs = None
    with pytest.raises(PermissionError, match="pack_disabled"):
        pack.char_face({"char_dir":"sample"})
