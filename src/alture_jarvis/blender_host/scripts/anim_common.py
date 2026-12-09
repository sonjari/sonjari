
import bpy, json, math, sys
from mathutils import Matrix, Vector
A = json.loads(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8").read())
def pick_rig(name):
    if name:
        o = bpy.data.objects.get(name)
        if o is None or o.type != "ARMATURE":
            raise SystemExit("@@ERR@@ 그런 뼈대가 없다: " + name)
        return driver_of(o) or o
    rigs = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    # 메시가 armature 수정자로 붙어 있는 뼈대 · 뼈가 많은 것 먼저
    def score(o):
        skinned = sum(1 for m in bpy.data.objects if m.type == "MESH" for md in m.modifiers if md.type == "ARMATURE" and md.object == o)
        return (skinned, len(o.data.bones))
    if not rigs:
        raise SystemExit("@@ERR@@ 장면에 뼈대(armature)가 없다")
    best = sorted(rigs, key=score)[-1]
    return driver_of(best) or best
# 12-09: 맥스 바이페드를 FBX 로 옮긴 파일은 몸이 붙은 뼈대(Ref_Bip001 …)가 Copy Transforms 로 바이페드(Bip001 …)를
# 따라간다(현업 시험 파일 · 제약 51개). 키는 따라가지는 쪽에 넣어야 하고, 몸 · 스킨 가중치는 몸이 붙은 쪽에 있다.
FOLLOW = {"COPY_TRANSFORMS", "COPY_ROTATION", "CHILD_OF"}
def follow_pairs(rig):
    """{몸이 붙은 뼈 이름: (따라가는 뼈대, 따라가는 뼈 이름)} — 다른 뼈대를 따라가는 제약만."""
    out = {}
    for pb in rig.pose.bones:
        for c in pb.constraints:
            t = getattr(c, "target", None)
            if c.type in FOLLOW and not c.mute and t is not None and t != rig and t.type == "ARMATURE" and getattr(c, "subtarget", ""):
                out[pb.name] = (t, c.subtarget)
                break
    return out
def driver_of(rig):
    """뼈 대부분(절반 넘게)이 같은 다른 뼈대를 따라가면 그 뼈대. 아니면 None(보통 뼈대는 그대로)."""
    pairs = follow_pairs(rig)
    if not pairs:
        return None
    count = {}
    for t, _ in pairs.values():
        count[t] = count.get(t, 0) + 1
    t, n = max(count.items(), key=lambda kv: kv[1])
    return t if n * 2 > len([b for b in rig.data.bones if b.use_deform]) else None
def skin_rig(rig):
    """rig 를 따라가며 메시가 붙은 뼈대(없으면 rig 자신) — 몸 · 스킨 가중치는 여기서 읽는다."""
    for o in bpy.data.objects:
        if o.type == "ARMATURE" and o != rig and driver_of(o) == rig:
            return o
    return rig
def resolve(rig, cands):
    names = set(b.name for b in rig.data.bones)
    m = {}
    for k, cs in cands.items():
        for c in cs:
            if c in names:
                m[k] = c; break
    return m
# 12-09: 뼈가 가리키는 축은 뼈대마다 다르다 — 블렌더 · 리지파이 · 믹사모는 Y(꼬리), 맥스 바이페드를 FBX 로 가져온 뼈는
# X(맥스 규칙 · 꼬리는 다음 관절과 90° 어긋남 · 시험 캐릭터 실측). 꼬리로 맞추면 몸이 통째로 90° 넘어갔다.
# 쉬는 자세에서 「다음 관절을 가리키는 축」을 뼈들의 다수결로 정한다(0 = X, 1 = Y).
_AX = {}
def dir_axis(rig):
    if rig.name not in _AX:
        votes = [0, 0]
        for b in rig.data.bones:
            kids = [c for c in b.children if (c.head_local - b.head_local).length > 1e-6]
            if len(kids) != 1:
                continue
            ch = (kids[0].head_local - b.head_local).normalized()
            M = b.matrix_local.to_3x3()
            dx, dy = M.col[0].normalized().dot(ch), M.col[1].normalized().dot(ch)
            if dx > 0.9:
                votes[0] += 1
            elif dy > 0.9:
                votes[1] += 1
        _AX[rig.name] = 0 if votes[0] > votes[1] else 1
    return _AX[rig.name]
def bone_dir(rig, pb):
    """뼈대 공간에서 뼈가 가리키는 방향(단위 벡터)."""
    return pb.matrix.col[dir_axis(rig)].to_3d().normalized()
def rows(rig, pb):
    M = rig.matrix_world @ pb.matrix
    x, y, z = (M.col[i].to_3d().normalized() for i in range(3))
    h = M.to_translation()
    a, b = (x, y) if dir_axis(rig) == 0 else (y, x)      # 첫 줄 = 뼈가 가리키는 축(맥스 바이페드 행렬 첫 줄과 같은 뜻)
    return [a.x, a.y, a.z, b.x, b.y, b.z, z.x, z.y, z.z, h.x, h.y, h.z]
def bone_keys(rig, bone):
    ad = rig.animation_data
    act = ad.action if ad else None
    if act is None:
        return []
    path = 'pose.bones["%s"].' % bone
    fcs = []
    for l in getattr(act, "layers", []):
        for st in l.strips:
            for cb in getattr(st, "channelbags", []):
                fcs += [fc for fc in cb.fcurves if fc.data_path.startswith(path) and "rotation" in fc.data_path]
    try:
        fcs += [fc for fc in act.fcurves if fc.data_path.startswith(path) and "rotation" in fc.data_path]
    except Exception:
        pass
    return sorted({int(round(kp.co[0])) for fc in fcs for kp in fc.keyframe_points})
