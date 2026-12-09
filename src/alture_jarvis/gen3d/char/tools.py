# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Character pack entry points. Load images and numeric dependencies on use."""
from contextlib import contextmanager
from pathlib import Path
import shutil

from . import ledger


def _tool(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required,
                           "additionalProperties": False}}}


_DIRECTORY = {"type": "string", "description": "캐릭터 폴더"}
_TEXT = {"type": "string"}
FACE_TOOL = _tool("char_face", "장부 그림으로 얼굴 데칼과 시안을 만든다.", {
    "char_dir": _DIRECTORY, "brow": {"type": "string", "enum": ["weak","mid","strong"]},
    "crease": {"type": "string", "enum": ["none","narrow","mid","wide"]},
    **{name: {"type": "number", "description": unit} for name, unit in {
        "gap": "원래 간격의 배율", "spread": "눈 폭 대비 바깥 이동", "thick": "세로 배율",
        "gray": "회색 혼합 0~1", "rot": "눕히는 각도(도)"}.items()},
    "who": {"type": "string", "description": "사람 선택 시 기록자"},
    "why": {"type": "string", "description": "선택 이유"}}, ["char_dir"])
SHEET_TOOL = _tool("char_sheet", "그림과 숫자를 한 장에 놓는다.", {
    "char_dir": _DIRECTORY, "cells": {"type": "array", "items": {
        "type": "object", "properties": {"title": _TEXT, "image": _TEXT,
        "numbers": {"type":"object","additionalProperties":{"type":"number"}}}, "required":["title"]}}},
    ["char_dir","cells"])


_STAGES = {
    "assemble": ("머리와 얼굴 데칼을 맞붙인다.", {}),
    "hair": ("포니테일과 묶음 끈을 만든다.", {"source": _TEXT,
             "count": {"type":"integer","enum":[12,24,40]}, "turns":{"type":"integer","enum":[2,3]}}),
    "sway": ("포니테일 동작을 FBX로 굽는다.", {"source":_TEXT,
             "preset":{"type":"string","enum":["A","B","C"]}, "video":{"type":"boolean"}}),
    "color": ("부위별 색과 눈동자를 그림에 맞춘다.", {"source":_TEXT,"strength":{"type":"number","minimum":0,"maximum":1}}),
}
STAGE_TOOLS = [_tool("char_"+key, desc, {"char_dir":_DIRECTORY,"who":_TEXT,"why":_TEXT,**props},
                     ["char_dir"]) for key,(desc,props) in _STAGES.items()]


CARVE_TOOL = _tool("char_carve","피부 윤곽·얼굴 면을 다듬거나 faceparts로 원본 부품을 붙인다.",{
    "char_dir":_DIRECTORY,"model":_TEXT,"mode":{"type":"string","enum":["outline","faceform","faceparts"]},"source":_TEXT,
    "original":_TEXT,"faceless":_TEXT,"fov":{"type":"number","exclusiveMinimum":1,"exclusiveMaximum":175},
    "face_finish":{"type":"boolean","description":"얼굴 부품 경로에서 홍채 후보정(기본 켬)"},"face_normals":{"type":"boolean"},
    "turntable":{"type":"boolean","description":"얼굴 부품의 전체 각도 CPU 미리보기 저장"},
    "target_image": {"type": "string", "description": "목표 턱 그림 또는 승인 얼굴 그림 장부 키"},
    "who":_TEXT,"why":_TEXT,"views":{"type":"array","items":{"type":"object",
    "properties":{"image":_TEXT,"skin":_TEXT,"angle":{"type":"number"},"held":{"type":"boolean"}},
    "required":["image"]}}},["char_dir"])
TEXFIX_TOOL = _tool("char_texfix","승인 그림으로 얼굴 텍스처를 제자리 고친다.",{
    "char_dir":_DIRECTORY,"target_image":_TEXT,"input_image":_TEXT,"model":_TEXT,"source":_TEXT,
    "who":_TEXT,"why":_TEXT},["char_dir","target_image"])
DESIGN_TOOL = _tool("char_design","설정화를 만들고 정면·멀티뷰 판을 굽는다. job으로 조회한다.",{
    "char_dir":_DIRECTORY,"prompt":_TEXT,"front_index":{"type":"integer","minimum":0,"maximum":3},
    "job":_TEXT,"who":_TEXT,"why":_TEXT,"held_out":{"type":"boolean"}},["char_dir"])


def char_faceparts(root,options):
    return make_stage(root,"faceparts",options)


def make_stage(root,name,options):
    from .pipeline import execute
    return execute(root,name,options)


@contextmanager
def _run(root, name):
    slot = ledger.new_slot(root, name)
    try:
        yield slot
    except BaseException:
        shutil.rmtree(slot)
        raise


def make_face(root, options):
    from PIL import Image
    from . import face

    root = Path(root).resolve()
    labels = ledger.read(root)["images"]
    inputs = {}
    for label in ("original", "no_eyes", "no_brows"):
        with Image.open(ledger.inside(root, labels[label])) as im:
            inputs[label] = im.convert("RGB")
    original = inputs["original"]
    eye = face.eyes(original, inputs["no_eyes"])
    brow = face.brows(original, inputs["no_brows"], eye)
    knobs = face.settings(options)
    preview, brow_layers, ratios = face.edit_brows(original, eye, brow, knobs)
    crease = options.get("crease", face.DEFAULTS["crease"])
    preview, crease_layer, lid = face.crease(preview, brow.base, eye, crease)
    chain = {"align": {"no_eyes": eye.shift, "no_brows": brow.shift}}
    metrics = {"inputs": {k: labels[k] for k in inputs}, **chain,
               "outside_error": {"no_eyes": eye.outside, "no_brows": brow.outside},
               "eye_boxes": eye.boxes, "brow_measure": brow.measure, "brow_ratio": ratios,
               "brow": options.get("brow", face.DEFAULTS["brow"]), "knobs": knobs,
               "crease": crease, "crease_offset": face.OFFSETS[crease], "lid": lid,
               "rules": face.RULES, "decal_boxes": {}}
    with _run(root, "face") as slot:
        files = {}
        def save(name, image):
            files[name] = str(slot / (name+".png"))
            image.save(files[name])
        save("preview", preview)
        save("gauge", face.gauge_preview(preview, brow.base, eye, brow_layers))
        save("crease", crease_layer)
        for side, layer in brow_layers.items():
            save("brow_"+side, layer)
        for side, (tile, box) in face.eye_decals(original, eye).items():
            save("eye_"+side, tile)
            metrics["decal_boxes"][side] = box
        files["metrics"] = str(slot/"metrics.json")
        ledger.write_json(files["metrics"], metrics)
        ledger.record(root, slot.name, {"metrics": slot.name+"/metrics.json", "knobs": knobs, "crease": crease},
                      who=options.get("who"), why=options.get("why"), chain=chain)
    return {"ok": True, "folder": str(slot), "files": files, "metrics": metrics}


def make_sheet(root, cells):
    from .sheet import render
    root = Path(root).resolve()
    ledger.read(root)
    with _run(root, "sheet") as slot:
        files = render(root, cells, slot)
        ledger.record(root, slot.name, {"sheet": slot.name+"/sheet.json"})
    return {"ok": True, "folder": str(slot), "files": files}
