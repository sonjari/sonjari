# -*- coding: utf-8 -*-
"""애니메이터 팩 블렌더 다리 — 뼈대 종류가 달라도 같은 자세가 나오나(2026-12-09).

현업 티치 파일(맥스 바이페드 → FBX)에서 세 가지가 깨졌다:
  ① 뼈 이름(Bip001 …)을 몰랐다  ② 꼬리로 방향을 맞춰 몸이 통째로 90° 넘어갔다(바이페드 뼈는 X 축이 다음 관절)
  ③ 몸이 붙은 뼈대(Ref_…)가 제약으로 바이페드를 따라가는데, 키를 몸 쪽에 넣으려 했다
  + 이미 걸린 동작 위에 블로킹 키를 덮어 찍었다(엄마 SpatulaCombo 실측).
한 캐릭터에 맞춘 고침이 되지 않게, 블렌더 안에서 뼈대를 네 종류로 직접 만들어 같은 자세를 넣고
「팔 · 다리 · 척추가 목표 방향을 실제로 가리키나」를 다음 관절 자리로 잰다(뼈 축 · 꼬리와 상관없는 눈금).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from alture_jarvis.animator import blender_bridge as bb


def test_biped_names_come_after_the_old_candidates_and_do_not_leak() -> None:
    c = bb.bone_candidates()
    assert c["L UpperArm"][:3] == ["upper_arm.L", "DEF-upper_arm.L", "mixamorig:LeftArm"]     # 원래 이기던 순서 그대로
    assert c["L UpperArm"][-2:] == ["Bip001 L UpperArm", "Bip01 L UpperArm"]
    assert c["Pelvis"][-2:] == ["Bip001 Pelvis", "Bip01 Pelvis"]
    again = bb.bone_candidates()                                 # 두 번 불러도 BONE_MAP 이 불어나지 않는다
    assert again == c and "Bip001 Pelvis" not in bb.BONE_MAP["Pelvis"]


# ── 진짜 블렌더로 ─────────────────────────────────────────────────────────────

# 쉬는 자세(T) · 앞은 -Y · 사람 왼쪽은 +X. (이름 꼬리, 머리, 다음 관절 또는 끝, 부모)
_SKEL = [
    ("Pelvis", (0, 0, 1.0), (0, 0, 1.1), None),
    ("Spine", (0, 0, 1.1), (0, 0, 1.3), "Pelvis"),
    ("Spine1", (0, 0, 1.3), (0, 0, 1.5), "Spine"),
    ("Neck", (0, 0, 1.5), (0, 0, 1.6), "Spine1"),
    ("Head", (0, 0, 1.6), (0, 0, 1.8), "Neck"),
]
for _s, _x in (("L", 1), ("R", -1)):
    _SKEL += [
        (f"{_s} Thigh", (0.1 * _x, 0, 1.0), (0.1 * _x, 0, 0.55), "Pelvis"),
        (f"{_s} Calf", (0.1 * _x, 0, 0.55), (0.1 * _x, 0, 0.1), f"{_s} Thigh"),
        (f"{_s} Foot", (0.1 * _x, 0, 0.1), (0.1 * _x, -0.12, 0.0), f"{_s} Calf"),
        (f"{_s} UpperArm", (0.18 * _x, 0, 1.5), (0.45 * _x, 0, 1.5), "Spine1"),
        (f"{_s} Forearm", (0.45 * _x, 0, 1.5), (0.7 * _x, 0, 1.5), f"{_s} UpperArm"),
        (f"{_s} Hand", (0.7 * _x, 0, 1.5), (0.8 * _x, 0, 1.5), f"{_s} Forearm"),
    ]
_MIXAMO = {"Pelvis": "Hips", "Spine": "Spine", "Spine1": "Spine1", "Neck": "Neck", "Head": "Head",
           "Thigh": "UpLeg", "Calf": "Leg", "Foot": "Foot", "UpperArm": "Arm", "Forearm": "ForeArm", "Hand": "Hand"}

# 넣을 자세(COCO 17점 · 맥스 눈금 X 오른쪽 · Y 깊이 · Z 위 = 블렌더 세계와 같은 축) — 왼팔 앞아래 · 오른팔 아래 · 왼무릎 앞
_J = [[0.0, 0.0, 1.7]] * 5 + [
    [0.18, 0, 1.5], [-0.18, 0, 1.5], [0.2, -0.25, 1.35], [-0.2, 0, 1.25], [0.2, -0.5, 1.3], [-0.2, -0.1, 1.0],
    [0.1, 0, 1.0], [-0.1, 0, 1.0], [0.1, -0.3, 0.7], [-0.1, 0, 0.55], [0.1, -0.3, 0.3], [-0.1, 0, 0.1]]
# 재는 마디: (이름 꼬리, 다음 관절 꼬리, 목표 시작 점, 목표 끝 점) — 블로킹 CHAIN 과 같은 뜻
_CHECK = [("L Thigh", "L Calf", 11, 13), ("L Calf", "L Foot", 13, 15), ("R Thigh", "R Calf", 12, 14), ("R Calf", "R Foot", 14, 16),
          ("L UpperArm", "L Forearm", 5, 7), ("L Forearm", "L Hand", 7, 9), ("R UpperArm", "R Forearm", 6, 8), ("R Forearm", "R Hand", 8, 10)]

_BUILD = r'''
import bpy, json, sys
from mathutils import Matrix, Vector
A = json.loads(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8").read())
bpy.ops.wm.read_factory_settings(use_empty=True)
def name_of(kind, key):
    if kind in ("y_mixamo", "y_rigify_self", "x_mixamo"):
        side, _, part = key.partition(" ") if key[:2] in ("L ", "R ") else ("", "", key)
        return "mixamorig:" + ({"L": "Left", "R": "Right"}.get(side, "")) + A["mixamo"][part or key]
    return "Bip01 " + key
def make_rig(obj_name, kind, x_axis, prefix=""):
    arm = bpy.data.armatures.new(obj_name); ob = bpy.data.objects.new(obj_name, arm)
    bpy.context.scene.collection.objects.link(ob); bpy.context.view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode="EDIT")
    for key, h, t, par in A["skel"]:
        eb = arm.edit_bones.new(prefix + name_of(kind, key)); eb.head, eb.tail = h, t
        if par: eb.parent = arm.edit_bones[prefix + name_of(kind, par)]
        if x_axis:                                   # 맥스 바이페드처럼: X 축이 다음 관절 · 꼬리는 옆으로(FBX 가져오기와 같은 꼴)
            d = (Vector(t) - Vector(h)).normalized(); u = Vector((0, 1, 0)) if abs(d.z) > 0.9 else Vector((0, 0, 1))
            y = (u - d * u.dot(d)).normalized(); z = d.cross(y)
            M = Matrix((d, y, z)).transposed().to_4x4(); M.translation = Vector(h)
            ln = eb.length; eb.matrix = M; eb.length = ln
    if kind == "y_rigify_self":                      # 리지파이처럼 같은 뼈대 안의 ORG 를 따라가는 DEF
        for key, h, t, par in A["skel"]:
            eb = arm.edit_bones.new("ORG-" + name_of(kind, key)); eb.head, eb.tail = h, t
    bpy.ops.object.mode_set(mode="OBJECT")
    if kind == "y_rigify_self":
        for key, *_ in A["skel"]:
            c = ob.pose.bones[name_of(kind, key)].constraints.new("COPY_TRANSFORMS"); c.target = ob; c.subtarget = "ORG-" + name_of(kind, key)
    return ob
def skin(rig, names):
    import bmesh
    me = bpy.data.meshes.new("Body"); ob = bpy.data.objects.new("Body", me); bpy.context.scene.collection.objects.link(ob)
    bm = bmesh.new(); groups = []
    for n in names:
        b = rig.data.bones[n]; c = (b.head_local + rig.data.bones[n].tail_local) / 2
        mid = b.head_local.lerp(b.head_local + (Vector(A["tails"][n]) - b.head_local), 0.5)
        r = bmesh.ops.create_cube(bm, size=0.06, matrix=Matrix.Translation(mid)); groups.append((n, [v.index for v in r["verts"]]))
        bm.verts.ensure_lookup_table()
    bm.to_mesh(me); bm.free()
    for n, idx in groups:
        g = ob.vertex_groups.new(name=n); g.add(idx, 1.0, "REPLACE")
    md = ob.modifiers.new("Armature", "ARMATURE"); md.object = rig
def old_action(rig):
    act = bpy.data.actions.new("Existing"); rig.animation_data_create().action = act
    pb = rig.pose.bones[0]; pb.rotation_mode = "QUATERNION"; pb.keyframe_insert("rotation_quaternion", frame=5)
kind = A["kind"]
if kind == "driver_pair":
    drv = make_rig("Bip01", "x_biped", True)
    body = make_rig("Armature", "x_biped", True, prefix="Ref_")
    for pb in body.pose.bones:
        c = pb.constraints.new("COPY_TRANSFORMS"); c.target = drv; c.subtarget = pb.name[len("Ref_"):]
    A["tails"] = {"Ref_" + name_of("x_biped", k): t for k, h, t, p in A["skel"]}
    skin(body, list(A["tails"])); old_action(drv)
else:
    rig = make_rig("Rig", kind, kind.startswith("x_"))
    A["tails"] = {name_of(kind, k): t for k, h, t, p in A["skel"]}
    skin(rig, list(A["tails"])); old_action(rig)
bpy.ops.wm.save_as_mainfile(filepath=A["out"])
'''

_MEASURE = r'''
import bpy, json, sys
from mathutils import Vector
A = json.loads(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8").read())
bpy.context.scene.frame_set(A["frame"])
out = {"actions": {a.name: [a.use_fake_user, sum(len(fc.keyframe_points) for l in a.layers for s in l.strips for cb in s.channelbags for fc in cb.fcurves)] for a in bpy.data.actions}}
for rig_name, names in A["rigs"].items():
    rig = bpy.data.objects[rig_name]; out[rig_name] = {}
    out[rig_name + ".action"] = rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None
    for key, (a, b) in names.items():
        pa, pb = rig.pose.bones[a], rig.pose.bones[b]
        out[rig_name][key] = list(((rig.matrix_world @ pb.head) - (rig.matrix_world @ pa.head)).normalized())
print("@@JSON@@" + json.dumps(out))
'''


def _blender(script: str, args: dict, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    sp, ap = work / "s.py", work / "a.json"
    sp.write_text(script, encoding="utf-8")
    ap.write_text(json.dumps(args, ensure_ascii=False), encoding="utf-8")
    p = subprocess.run([bb.find_blender(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(sp), "--", str(ap)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    assert p.returncode == 0, (p.stdout + p.stderr)[-1500:]
    got = [ln.split("@@JSON@@", 1)[1] for ln in p.stdout.splitlines() if "@@JSON@@" in ln]
    return json.loads(got[-1]) if got else {}


def _open(blend: Path, script: str, args: dict, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    sp, ap = work / "m.py", work / "m.json"
    sp.write_text(script, encoding="utf-8")
    ap.write_text(json.dumps(args), encoding="utf-8")
    p = subprocess.run([bb.find_blender(), "-b", str(blend), "--factory-startup", "--python-exit-code", "1", "-P", str(sp), "--", str(ap)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    assert p.returncode == 0, (p.stdout + p.stderr)[-1500:]
    return json.loads([ln.split("@@JSON@@", 1)[1] for ln in p.stdout.splitlines() if "@@JSON@@" in ln][-1])


def _target(s: int, e: int) -> list[float]:
    v = [b - a for a, b in zip(_J[s], _J[e])]
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


def _name(kind: str, key: str) -> str:
    if kind in ("y_mixamo", "y_rigify_self", "x_mixamo"):
        side, _, part = key.partition(" ") if key[:2] in ("L ", "R ") else ("", "", key)
        return "mixamorig:" + {"L": "Left", "R": "Right"}.get(side, "") + _MIXAMO[part or key]
    return "Bip01 " + key


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
@pytest.mark.parametrize("kind, rig_name, measure_also", [
    ("y_mixamo", "Rig", None),                         # 블렌더식(꼬리 = 다음 관절) · 믹사모 이름
    ("x_biped", "Rig", None),                          # 맥스식(X 축 = 다음 관절) · 옛 맥스 이름 Bip01
    ("x_mixamo", "Rig", None),                         # 이름은 블렌더식인데 축만 맥스식 — 축 고침만 따로 잡는다
    ("driver_pair", "Bip01", "Armature"),              # 몸이 붙은 뼈대가 바이페드를 따라감(현업 FBX) — 뼈대를 안 알려 줘도
])
def test_same_pose_lands_on_every_rig_kind(tmp_path: Path, kind: str, rig_name: str, measure_also: str | None) -> None:
    src = tmp_path / f"{kind}.blend"
    _blender(_BUILD, {"kind": kind, "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src)}, tmp_path / "build")
    before = src.read_bytes()
    res = bb.run(src, bb.BLOCK_PY, {"armature": "", "candidates": bb.bone_candidates(),
                                    "poses": [{"no": 1, "joints": _J}], "frames": [1], "save": str(tmp_path / "out.blend")},
                 tmp_path / "work")
    assert src.read_bytes() == before                                   # 원본 그대로
    assert res["armature"] == rig_name                                  # 따라가지는 뼈대에 키
    assert res["kept_action"] == "Existing"
    k = "x_biped" if kind == "driver_pair" else kind
    rigs = {rig_name: {key: [_name(k, key), _name(k, nxt)] for key, nxt, _s, _e in _CHECK}}
    if measure_also:                                                    # 몸이 붙은 뼈대도 따라왔나(메시가 움직이나)
        rigs[measure_also] = {key: ["Ref_" + _name(k, key), "Ref_" + _name(k, nxt)] for key, nxt, _s, _e in _CHECK}
    m = _open(tmp_path / "out.blend", _MEASURE, {"frame": 1, "rigs": rigs}, tmp_path / "measure")
    for rn in rigs:
        for key, _nxt, s, e in _CHECK:
            dot = sum(a * b for a, b in zip(m[rn][key], _target(s, e)))
            assert dot > 0.98, (rn, key, round(dot, 3))
    # 원래 동작은 지워지지 않고 남는다(가짜 사용자 · 키 수 그대로) · 새 동작이 걸린다
    assert m["actions"]["Existing"] == [True, 4]
    assert m[rig_name + ".action"] == rig_name + "_sonjari_블로킹"


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
def test_rig_following_itself_is_not_redirected(tmp_path: Path) -> None:
    """리지파이처럼 같은 뼈대 안에서 따라가는 제약은 「다른 뼈대를 따라감」이 아니다 — 고르는 뼈대가 바뀌면 안 된다."""
    src = tmp_path / "rigify.blend"
    _blender(_BUILD, {"kind": "y_rigify_self", "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src)}, tmp_path / "build")
    res = bb.run(src, bb.READ_PY, {"armature": "", "candidates": bb.bone_candidates(), "required": bb.REQUIRED,
                                   "start": 1, "end": 2, "out": str(tmp_path / "dump.json")}, tmp_path / "work")
    assert res["armature"] == "Rig" and len(res["constrained"]) > 0   # 예전처럼 「제약 걸린 뼈」로 알린다


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
def test_check_reads_body_from_the_follower_with_skin_names_mapped(tmp_path: Path) -> None:
    """뚫림 점검: 키는 바이페드에서, 몸 · 스킨 가중치(Ref_… 이름)는 따라가는 뼈대에서 읽어 우리 마디 이름으로 붙인다."""
    src = tmp_path / "pair.blend"
    _blender(_BUILD, {"kind": "driver_pair", "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src)}, tmp_path / "build")
    dump = tmp_path / "dump.json"
    res = bb.run(src, bb.READ_PY, {"armature": "", "candidates": bb.bone_candidates(), "required": bb.REQUIRED,
                                   "start": 1, "end": 2, "out": str(dump)}, tmp_path / "work")
    d = json.loads(dump.read_text(encoding="utf-8"))
    assert res["armature"] == "Bip01" and res["constrained"] == []
    assert d["meshes"] == ["Body"] and len(d["verts"]) > 0
    assert {"L UpperArm", "R Calf", "Head"} <= set(d["vbones"])        # Ref_ 가중치가 우리 이름으로
    assert not any(v.startswith("x:Ref_") for v in d["vbones"])


# ── 포즈 시트 고르기(refpose.pick) ──────────────────────────────────────────────

def _flow(n_min: int, step: float):
    """멈춘 순간이 n_min 번 있는 속도 곡선 + 멈출 때마다 자세가 step 만큼씩 바뀌는 관절(COCO 17점)."""
    import numpy as np

    T = n_min * 20 + 10
    t = np.arange(T)
    speed = 1.0 + np.cos(2 * np.pi * (t - 15) / 20)           # 15, 35, 55 … 에서 0(멈춤)
    kp = np.zeros((T + 1, 17, 3))
    kp[:, :, 2] = 0.9
    base = np.array([[0, -3], [0, -3], [0, -3], [0, -3], [0, -3], [1, -2], [-1, -2], [1.5, -1], [-1.5, -1], [2, 0], [-2, 0],
                     [0.5, 0], [-0.5, 0], [0.5, 1.5], [-0.5, 1.5], [0.5, 3], [-0.5, 3]], float)
    for f in range(T + 1):
        k = base.copy()
        k[7:11, 1] += step * (f // 20)                          # 멈출 때마다 팔만 조금씩 다른 자세
        kp[f, :, :2] = k
    return speed, kp


def test_flowing_motion_still_gets_the_keyposes_asked_for() -> None:
    """12-09 봉술 영상: 0.5초 떨어진 자세 거리(0.277)가 「닮음」 문턱(0.35)보다 작아 28개 중 3장만 나왔다."""
    from alture_jarvis.animator import refpose

    speed, kp = _flow(8, 3.0)                                   # 멈춤 8번 · 이웃 멈춤 사이 자세 거리 0.25(문턱 0.35 아래 · 바닥 0.175 위)
    picks = refpose.pick(speed, 8, kp=kp)
    assert len(picks) >= 6


def test_clips_that_already_filled_up_keep_exactly_the_same_picks() -> None:
    """자세가 충분히 다르면(문턱 위) 예전과 같은 장면 · 같은 수 — 모자랄 때만 문턱을 낮춰 더 얹는다."""
    from alture_jarvis.animator import refpose

    speed, kp = _flow(8, 6.0)                                   # 이웃 멈춤 사이 거리 0.5 — 원래 문턱으로 다 뽑힌다
    for n in (3, 5, 8):
        assert refpose.pick(speed, n, kp=kp) == refpose.pick(speed, n, kp=None)   # 닮음 거름이 하나도 안 뺀 것과 같다
    speed, kp = _flow(8, 3.0)                                   # 낮춰서 얹는 경우에도 적게 달라고 했을 때 뽑힌 것은 남는다
    assert set(refpose.pick(speed, 3, kp=kp)) <= set(refpose.pick(speed, 8, kp=kp))


def test_near_identical_frames_are_never_added() -> None:
    """문턱을 낮춰도 바닥(원래의 절반)보다 닮은 장면은 얹지 않는다 — 같은 자세가 여러 장 나오지 않게."""
    from alture_jarvis.animator import refpose

    speed, kp = _flow(8, 0.0)                                   # 멈춤마다 자세가 똑같다
    assert len(refpose.pick(speed, 8, kp=kp)) == 1


_ANGLE = r'''
import bpy, json, sys, math
A = json.loads(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8").read())
bpy.context.scene.frame_set(1)
rig = bpy.data.objects[A["rig"]]; P = rig.pose.bones
side = (rig.matrix_world @ P[A["rt"]].head) - (rig.matrix_world @ P[A["lt"]].head)
out = {}
for s, arm, fore, o in (("L", A["lu"], A["lf"], -side), ("R", A["ru"], A["rf"], side)):
    d = (rig.matrix_world @ P[fore].head) - (rig.matrix_world @ P[arm].head)
    out[s] = math.degrees(d.angle(o))
print("@@JSON@@" + json.dumps(out))
'''


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
@pytest.mark.parametrize("kind", ["y_mixamo", "x_biped"])
def test_arm_spread_opens_upper_arms_outward_by_the_asked_degrees(tmp_path: Path, kind: str) -> None:
    """체형 보정 위팔 벌림(창고 입히기 arm_spread 와 같은 뜻) — 뼈 축이 어느 쪽이든 위팔이 바깥(허벅지 좌우 선)으로 그 도만큼."""
    src = tmp_path / f"{kind}.blend"
    _blender(_BUILD, {"kind": kind, "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src)}, tmp_path / "build")
    got = {}
    for spread in (0, 20):
        save = tmp_path / f"out{spread}.blend"
        bb.run(src, bb.BLOCK_PY, {"armature": "", "candidates": bb.bone_candidates(), "poses": [{"no": 1, "joints": _J}],
                                  "frames": [1], "save": str(save), "arm_spread": spread}, tmp_path / f"w{spread}")
        names = {k: _name(kind, v) for k, v in (("lu", "L UpperArm"), ("lf", "L Forearm"), ("ru", "R UpperArm"),
                                                ("rf", "R Forearm"), ("lt", "L Thigh"), ("rt", "R Thigh"))}
        got[spread] = _open(save, _ANGLE, {"rig": "Rig", **names}, tmp_path / f"m{spread}")
    for s in "LR":
        assert abs((got[0][s] - got[20][s]) - 20.0) < 0.5, (s, got)
