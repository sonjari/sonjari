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
import bpy, json, math, sys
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
        if key == "Head" and A.get("head_roll"):
            ln = eb.length
            eb.matrix = eb.matrix @ Matrix.Rotation(math.pi / 2, 4, "X" if x_axis else "Y")
            eb.length = ln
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


# ── 매 프레임 다듬기(refpose.clean_track · body_yaw) ─────────────────────────────

def _turning_track(n: int = 30):
    """제자리에서 반 바퀴 도는 사람 — 관절 모델처럼 골반 깊이를 3% 로 눌러(실측 폭 30~50 대 깊이 ±4) 옆모습에서 뒤집히게 만든다."""
    import numpy as np

    frames = []
    for i in range(n):
        th = np.radians(180.0 * i / (n - 1))                  # 0 → 180° 를 n 프레임에 고르게
        rx, ry = np.cos(th), np.sin(th) * 0.03                # 깊이를 거의 못 읽는다
        J = np.zeros((17, 3))
        J[11] = [-0.1 * rx, -0.1 * ry, 1.0]; J[12] = [0.1 * rx, 0.1 * ry, 1.0]
        J[5] = [-0.18 * rx, -0.18 * ry, 1.5]; J[6] = [0.18 * rx, 0.18 * ry, 1.5]
        J[13] = J[11] - [0, 0, 0.45]; J[14] = J[12] - [0, 0, 0.45]; J[15] = J[13] - [0, 0, 0.45]; J[16] = J[14] - [0, 0, 0.45]
        J[7] = J[5] - [0, 0, 0.3]; J[8] = J[6] - [0, 0, 0.3]; J[9] = J[7] - [0, 0, 0.25]; J[10] = J[8] - [0, 0, 0.25]
        J[:5] = [0, 0, 1.7]
        frames.append({"sec": i / 30, "joints": J.tolist()})
    return frames


def test_body_yaw_turns_smoothly_through_the_side_view() -> None:
    """12-09 봉술 영상: 깊이를 못 읽어 옆모습에서 한 프레임에 160° · 178° 뒤집혔다 — 이어 붙이면 큰 튐이 없다."""
    import numpy as np
    from alture_jarvis.animator import refpose

    fr = _turning_track()
    J = np.array([f["joints"] for f in fr])
    hip = J[:, 12] - J[:, 11]
    raw = np.degrees(np.arctan2(hip[:, 1], hip[:, 0]))
    assert np.abs((np.diff(raw) + 180) % 360 - 180).max() > 120       # 다듬기 전엔 한 프레임에 크게 뒤집힌다(재현 확인)
    y = np.array(refpose.clean_track(fr)["yaw"])
    assert np.abs(np.diff(y)).max() < 60
    assert abs((y[-1] - y[0]) % 360 - 180) < 30                       # 처음과 끝은 반 바퀴 차이 그대로


def test_clean_track_fills_missing_frames_and_smooths_jitter() -> None:
    import numpy as np
    from alture_jarvis.animator import refpose

    rng = np.random.default_rng(0)
    fr = _turning_track(40)
    for f in fr:
        f["joints"] = (np.array(f["joints"]) + rng.normal(0, 0.02, (17, 3))).tolist()
    fr[10]["joints"] = None; fr[11]["joints"] = None
    out = refpose.clean_track(fr)
    assert out["filled"] == 2 and not np.isnan(out["joints"]).any()
    raw = np.array([f["joints"] if f["joints"] is not None else fr[9]["joints"] for f in fr])
    acc = lambda X: np.median(np.linalg.norm(np.diff(X[:, 9], 2, axis=0), axis=1))
    assert acc(out["joints"]) < acc(raw) * 0.5


# ── 두 손 무기 · 발 붙이기(진짜 블렌더) ──────────────────────────────────────────

_WEAPON = r'''
import bpy, json, sys
from mathutils import Matrix
A = json.loads(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8").read())
bpy.ops.wm.open_mainfile(filepath=A["src"])
rig = bpy.data.objects[A["rig"]]
bpy.ops.mesh.primitive_cylinder_add(radius=0.015, depth=1.2)
st = bpy.context.active_object; st.name = "Staff"
st.parent = rig; st.parent_type = "BONE"; st.parent_bone = A["hand"]
st.matrix_world = Matrix.Translation(rig.matrix_world @ rig.pose.bones[A["hand"]].head)
bpy.ops.wm.save_as_mainfile(filepath=A["out"])
'''

_WALK = [[0.0, 0.0, 1.7]] * 5


def _walk_poses(n: int = 24):
    """제자리 걸음처럼 허벅지를 앞뒤로 흔드는 자세들 — 몸 위치를 안 옮기면 디딤발이 미끄러진다."""
    import math

    out = []
    for i in range(n):
        a = math.sin(2 * math.pi * i / n) * 0.35
        J = [list(p) for p in _J]
        for side, x, s in ((11, 0.1, 1), (12, -0.1, -1)):
            k, an = side + 2, side + 4
            J[k] = [x, -math.sin(a * s) * 0.45, 1.0 - math.cos(a * s) * 0.45]
            J[an] = [x, J[k][1], J[k][2] - 0.45]
        out.append({"no": i, "joints": J})
    return out


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
@pytest.mark.parametrize("kind", ["y_mixamo", "x_biped"])
def test_two_hand_weapon_goes_through_both_hands(tmp_path: Path, kind: str) -> None:
    """두 손 무기: 무기는 주 손 뼈에 붙어 있다(부모 사슬로 찾음) · 매 프레임 다른 손 손목이 무기 축 위(키의 1% 안)."""
    src = tmp_path / f"{kind}.blend"
    _blender(_BUILD, {"kind": kind, "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src)}, tmp_path / "build")
    armed = tmp_path / "armed.blend"
    _blender(_WEAPON, {"src": str(src), "rig": "Rig", "hand": _name(kind, "R Hand"), "out": str(armed)}, tmp_path / "w")
    poses = [{"no": 1, "joints": _J}, {"no": 2, "joints": [[x, y - 0.05, z] for x, y, z in _J]}]
    res = bb.run(armed, bb.BLOCK_PY, {"armature": "", "candidates": bb.bone_candidates(), "poses": poses, "frames": [1, 2],
                                      "save": str(tmp_path / "out.blend"), "two_hand": True}, tmp_path / "work")
    assert res["weapon"] == {"object": "Staff", "main_hand": "R"}
    for row in res["fit"]:
        assert row["axis_dot"] > 0.999 and row["off_hand_miss"] < 0.017, row      # 키 1.7m 의 1%


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
def test_two_hand_without_a_weapon_says_so(tmp_path: Path) -> None:
    src = tmp_path / "bare.blend"
    _blender(_BUILD, {"kind": "y_mixamo", "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src)}, tmp_path / "build")
    with pytest.raises(ValueError, match="두 손 무기를 못 찾음"):
        bb.run(src, bb.BLOCK_PY, {"armature": "", "candidates": bb.bone_candidates(), "poses": [{"no": 1, "joints": _J}],
                                  "frames": [1], "save": str(tmp_path / "o.blend"), "two_hand": True}, tmp_path / "work")


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
@pytest.mark.parametrize("kind", ["y_mixamo", "x_biped"])
def test_foot_plant_keeps_planted_feet_still(tmp_path: Path, kind: str) -> None:
    """발 붙이기: 붙은 구간에서 그 발이 제자리(키의 0.5% 안) · 끄면 미끄러진다(시험이 고침을 잡는지)."""
    src = tmp_path / f"{kind}.blend"
    _blender(_BUILD, {"kind": kind, "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src)}, tmp_path / "build")
    poses = _walk_poses()
    frames = list(range(1, len(poses) + 1))
    on = bb.run(src, bb.BLOCK_PY, {"armature": "", "candidates": bb.bone_candidates(), "poses": poses, "frames": frames,
                                   "save": str(tmp_path / "on.blend"), "foot_plant": True}, tmp_path / "w1")
    assert on["feet"]["locked_frames"] > 0
    assert on["feet"]["max_slide_in_spans"] < 0.005 * on["feet"]["height"]


def test_limb_depth_restores_how_far_legs_lean_and_keeps_knees_forward() -> None:
    """12-09 지인 개발자 진단 「깊이감 구분이 힘들다」: 관절 모델은 다리의 앞뒤 깊이를 거의 0 으로, 부호도 무작위로 읽는다.
    뼈 길이 + 화면 위치로 깊이 크기를 되살리고, 무릎은 몸 앞으로만 굽게 부호를 고른다."""
    import numpy as np
    from alture_jarvis.animator import refpose

    rng = np.random.default_rng(1)
    n = 40
    true = np.zeros((n, 17, 3))
    for i in range(n):
        lean = np.radians(10 + 30 * np.sin(i / 6))             # 허벅지가 앞으로 10~40°
        k = true[i]
        k[11] = [0.1, 0, 1.0]; k[12] = [-0.1, 0, 1.0]
        k[5] = [0.18, 0, 1.5]; k[6] = [-0.18, 0, 1.5]; k[0] = [0, -0.1, 1.7]
        for h, kn, an in ((11, 13, 15), (12, 14, 16)):
            k[kn] = k[h] + 0.45 * np.array([0, -np.sin(lean), -np.cos(lean)])      # 앞 = -y(위 × (오른 − 왼))
            k[an] = k[kn] + 0.45 * np.array([0, 0, -1.0])                         # 정강이는 곧게 아래 → 무릎이 앞으로 굽음
        k[7] = k[5] - [0, 0, 0.3]; k[8] = k[6] - [0, 0, 0.3]; k[9] = k[7] - [0, 0, 0.25]; k[10] = k[8] - [0, 0, 0.25]
    flat = true.copy()
    flat[:, :, 1] = flat[:, :, 1] * 0.03 + rng.normal(0, 0.003, (n, 17))   # 깊이를 거의 못 읽고 부호도 흔들림
    got = refpose.limb_depth(flat)
    lean_true = np.abs(true[:, 13, 1] - true[:, 11, 1])
    lean_flat = np.abs(flat[:, 13, 1] - flat[:, 11, 1])
    lean_got = np.abs(got[:, 13, 1] - got[:, 11, 1])
    assert np.median(np.abs(lean_got - lean_true)) < np.median(np.abs(lean_flat - lean_true)) * 0.3
    fwd = -1.0                                                  # 무릎이 몸 앞(-y)
    def bend(i):
        t, s_ = got[i, 13] - got[i, 11], got[i, 15] - got[i, 13]
        return np.degrees(np.arccos(np.clip(np.dot(t, s_) / np.linalg.norm(t) / np.linalg.norm(s_), -1, 1)))
    bent = [i for i in range(n) if bend(i) >= 20]                # 거의 펴진 다리(20° 아래)는 규칙 밖 — 관절 모델 부호 그대로
    assert len(bent) > n // 3
    assert all((got[i, 13, 1] - (got[i, 11, 1] + got[i, 15, 1]) / 2) * fwd > -1e-6 for i in bent)
    assert np.allclose(got[:, :, [0, 2]], flat[:, :, [0, 2]])   # 화면 위치(가로 · 위)는 그대로


def test_pose3d_default_stays_17_and_both_video_readers_keep_133(monkeypatch) -> None:
    import numpy as np
    from alture_jarvis.animator import pose_onnx, refpose

    img = np.zeros((16, 16, 3))
    box = np.array([0, 0, 16, 16])
    outputs = np.random.default_rng(2).random((3, 1, 133, 16))
    monkeypatch.setattr(pose_onnx, "_session", lambda path: None)
    monkeypatch.setattr(pose_onnx, "_affine", lambda *args: (img, None))
    monkeypatch.setattr(pose_onnx, "_run", lambda *args: outputs)
    monkeypatch.setattr(pose_onnx, "Detector", lambda path: lambda img: np.array([box]))
    monkeypatch.setattr(refpose, "_imread", lambda path: img)
    monkeypatch.setattr(refpose, "iter_frames", lambda *args: iter([(0, 0.5, img)]))
    parts = {"det": Path("det"), "pose3d": Path("pose3d")}
    model = pose_onnx.Pose3D(parts["pose3d"])
    whole = model(img, box, whole_body=True)
    assert whole.shape == (133, 4)
    np.testing.assert_array_equal(model(img, box), whole[:17])
    sparse, = refpose.lift({"picks": [{"no": 1, "image": "a.png"}]}, parts)
    dense, = refpose.lift_range(Path("a.mp4"), parts, 0.5, 1.0)["frames"]
    for frame in (sparse, dense):
        np.testing.assert_array_equal(frame["joints"], refpose.to_max(whole[:, :3]))
        np.testing.assert_array_equal(frame["score"], whole[:, 3].round(3))


def test_whole_body_track_preserves_body_and_fills_extra_joints() -> None:
    import numpy as np
    from alture_jarvis.animator import refpose

    old = _turning_track(12)
    whole = [{"joints": f["joints"] + [[float(i), 0.4, -0.2]] * 116} for i, f in enumerate(old)]
    whole[5]["joints"] = old[5]["joints"] = None
    body = refpose.clean_track(old, depth_from_length=True)
    full = refpose.clean_track(whole, depth_from_length=True)
    assert full["joints"].shape == (12, 133, 3) and full["filled"] == 1
    np.testing.assert_allclose(full["joints"][:, :17], body["joints"], atol=1e-12)
    np.testing.assert_allclose(full["yaw"], body["yaw"], atol=1e-12)
    np.testing.assert_allclose(full["joints"][5, 132], [5.0, 0.4, -0.2])


_DETAIL_READ = r'''
import bpy, json, sys
A = json.loads(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8").read())
R = bpy.data.objects["Rig"]
out = {}
for f in (1, 2):
    bpy.context.scene.frame_set(f)
    out[f] = {key: {"axes": [list((R.matrix_world @ R.pose.bones[name].matrix).col[i].to_3d().normalized()) for i in range(3)],
                   "rest": [list((R.matrix_world @ R.data.bones[name].matrix_local).col[i].to_3d().normalized()) for i in range(3)],
                   "quaternion": list(R.pose.bones[name].rotation_quaternion)} for key, name in A["names"].items()}
print("@@JSON@@" + json.dumps(out))
'''


@pytest.mark.skipif(not bb.find_blender(), reason="이 PC 에 블렌더가 있을 때만")
@pytest.mark.parametrize("kind, axis", [("y_mixamo", 1), ("x_biped", 0)])
def test_whole_body_aligns_the_detail_bones_and_old_sheets_keep_rest(tmp_path: Path, kind: str, axis: int) -> None:
    import numpy as np

    src, save = tmp_path / "rig.blend", tmp_path / "out.blend"
    _blender(_BUILD, {"kind": kind, "skel": _SKEL, "mixamo": _MIXAMO, "out": str(src), "head_roll": True}, tmp_path / "build")
    j = np.zeros((133, 3))
    j[:17] = _J
    j[3], j[4], j[0] = [.25, -.32, 2.0], [.45, -.32, 2.0], [.59, -.7, 1.63]
    for w, mid, a, b, ankle, toe, heel, s in ((91, 100, 96, 108, 15, 17, 19, 1), (112, 121, 117, 129, 16, 20, 22, -1)):
        j[w] = j[9 if s == 1 else 10]
        j[mid] = j[w] + [-.4 * s, -.2, .6]
        j[a] = j[mid] + [.1 * s, .3, .2]
        j[b] = j[mid] - [.1 * s, .3, .2]
        j[toe] = j[ankle] + [.6 * s, .37, .16]
        j[heel] = j[ankle] + [-.07 * s, .12, -.3]
    names = {k: _name(kind, k) for k in ("Neck", "Head", "L Hand", "R Hand", "L Foot", "R Foot")}
    bb.run(src, bb.BLOCK_PY, {"armature": "", "candidates": bb.bone_candidates(), "save": str(save), "frames": [1, 2],
                              "poses": [{"no": 1, "joints": j.tolist()}, {"no": 2, "joints": j[:17].tolist()}]}, tmp_path / "run")
    out = _open(save, _DETAIL_READ, {"names": names}, tmp_path / "measure")
    ears = (j[3] + j[4]) / 2
    neck = ears - (j[5] + j[6]) / 2
    aim = {"Neck": neck, "Head": neck, "L Hand": j[100] - j[91], "R Hand": j[121] - j[112],
           "L Foot": j[17] - j[15], "R Foot": j[20] - j[16]}
    front, up = np.array([0, -1, 0]), np.array([0, 0, 1])
    rolls = {"Head": (front, j[0] - ears), "L Hand": (-front, j[108] - j[96]), "R Hand": (-front, j[129] - j[117]),
             "L Foot": (-up, j[19] - j[15]), "R Foot": (-up, j[22] - j[16])}
    for key in names:
        local = np.array(out["1"][key]["axes"])
        direction = aim[key] / np.linalg.norm(aim[key])
        assert local[axis] @ direction > .95, (kind, key, local[axis] @ direction)
        if key in rolls:
            ref, target = rolls[key]
            rest = np.array(out["1"][key]["rest"]) @ ref
            rest[axis] = 0
            i = np.argmax(np.abs(rest))
            perpendicular = target - direction * (target @ direction)
            dot = (local[i] * np.sign(rest[i])) @ (perpendicular / np.linalg.norm(perpendicular))
            assert dot > .95, (kind, key, dot)
        np.testing.assert_allclose(out["2"][key]["quaternion"], [1, 0, 0, 0], atol=1e-6)
