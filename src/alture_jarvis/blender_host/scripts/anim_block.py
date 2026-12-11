
rig = pick_rig(A.get("armature"))
bmap = resolve(rig, A["candidates"])
need = ["Pelvis", "Spine", "L Thigh", "L Calf", "R Thigh", "R Calf", "L UpperArm", "L Forearm", "R UpperArm", "R Forearm"]
miss = [k for k in need if k not in bmap]
if miss:
    print("@@JSON@@" + json.dumps({"ok": False, "error": "뼈 이름을 못 맞춤: " + ", ".join(miss)}, ensure_ascii=False)); raise SystemExit(0)
sc = bpy.context.scene
# 12-09: 이미 걸린 동작에 키를 덮어 찍지 않는다(현업 원칙 「기존 키는 지우지 않는다」 · 시험 캐릭터의 바이페드에 시험 동작이 있었음).
# 새 동작을 만들어 걸고, 원래 동작은 가짜 사용자로 파일에 남긴다 — 블렌더 동작 목록에서 다시 고를 수 있다.
ad = rig.animation_data_create()
old_act = ad.action
if old_act is not None:
    old_act.use_fake_user = True
new_act = bpy.data.actions.new(rig.name + "_sonjari_블로킹")
ad.action = new_act
for pb in rig.pose.bones:
    pb.rotation_mode = "QUATERNION"
W2A = rig.matrix_world.inverted().to_3x3()
CHAIN = [("Spine", [11, 12], [5, 6]), ("L Thigh", 11, 13), ("L Calf", 13, 15), ("R Thigh", 12, 14), ("R Calf", 14, 16),
         ("L UpperArm", 5, 7), ("L Forearm", 7, 9), ("R UpperArm", 6, 8), ("R Forearm", 8, 10)]
def pt(J, x):
    return Vector([sum(J[k][c] for k in x) / len(x) for c in range(3)]) if isinstance(x, list) else Vector(J[x])
def align(pb, tgt):
    h = pb.head.copy(); cur = bone_dir(rig, pb); tgt = tgt.normalized()
    R = cur.rotation_difference(tgt).to_matrix().to_4x4()
    pb.matrix = Matrix.Translation(h) @ R @ Matrix.Translation(-h) @ pb.matrix
    bpy.context.view_layer.update()
    return round(bone_dir(rig, pb).dot(tgt), 3)
def P(key):
    return rig.pose.bones[bmap[key]]
def wpos(key):                                             # 세계 좌표의 뼈 머리(관절 자리)
    return rig.matrix_world @ P(key).head
def rest_axis(pb, reference, fallback=None):
    """쉬는 자세에서 기준을 가장 잘 가리키는 보조 축과 부호를 고른다."""
    axes = pb.bone.matrix_local.to_3x3().normalized().col
    along = dir_axis(rig)
    i = max((i for i in range(3) if i != along), key=lambda i: abs(axes[i].dot(reference)))
    dot = axes[i].dot(reference)
    if abs(dot) < 1e-6:
        return rest_axis(pb, fallback) if fallback is not None else None
    return i, math.copysign(1, dot)

def twist(pb, target, axis):
    """길이 축을 고정한 채 보조 축을 목표의 수직 성분 쪽으로 돌린다."""
    if axis is None:
        return
    i, sign = axis
    along = bone_dir(rig, pb)
    side = target - along * target.dot(along)
    if side.length < 1e-6:
        return
    cur = pb.matrix.col[i].to_3d().normalized() * sign
    angle = math.atan2(along.dot(cur.cross(side)), cur.dot(side))
    h = pb.head.copy()
    R = Matrix.Rotation(angle, 4, along)
    pb.matrix = Matrix.Translation(h) @ R @ Matrix.Translation(-h) @ pb.matrix
    bpy.context.view_layer.update()

# COCO-WholeBody. 머리의 앞, 손바닥의 검지→새끼, 발목의 뒤꿈치를 길이 축과 함께 옮긴다.
DETAIL = [
    ("Neck", [5, 6], [3, 4], None),
    ("Head", [5, 6], [3, 4], ([3, 4], 0)),
    ("L Hand", 91, 100, (96, 108)), ("R Hand", 112, 121, (117, 129)),
    ("L Foot", 15, 17, (15, 19)), ("R Foot", 16, 20, (16, 22)),
]

def detail_axes():
    up = Vector((0, 0, 1))
    hips = P("R Thigh").bone.head_local - P("L Thigh").bone.head_local
    forward = W2A @ up.cross(rig.matrix_world.to_3x3() @ hips)
    up = (W2A @ up).normalized()
    forward.normalize()
    refs = {"Head": (forward, None), "Hand": (-forward, -up), "Foot": (-up, -forward)}
    return {key: rest_axis(P(key), *refs[key.split()[-1]]) for key, _, _, roll in DETAIL if roll and key in bmap}

def align_details(J, row, axes):
    for key, start, end, roll in DETAIL:
        if key not in bmap:
            continue
        aim = W2A @ (pt(J, end) - pt(J, start))
        if not math.isfinite(aim.length) or aim.length < 1e-6:
            continue
        pb = P(key)
        row[key] = align(pb, aim)
        if roll:
            side = W2A @ (pt(J, roll[1]) - pt(J, roll[0]))
            if math.isfinite(side.length):
                twist(pb, side, axes[key])

def turn_about(pb, Rw):                                    # 세계 회전 Rw 를 그 뼈 머리를 축점으로
    W3 = rig.matrix_world.to_3x3().normalized()
    Ra = (W3.inverted() @ Rw.to_matrix() @ W3).to_4x4(); h = pb.head.copy()
    pb.matrix = Matrix.Translation(h) @ Ra @ Matrix.Translation(-h) @ pb.matrix
    bpy.context.view_layer.update()
# 12-09 두 손 무기(봉 · 창 · 양손검 — 사람이 켤 때만): 무기는 한 손 뼈에 붙어 있다(부모 사슬을 거슬러 찾는다). 그 손을 돌려
# 무기의 긴 축을 영상의 「주 손목 → 다른 손목」 선에 맞추고, 다른 손은 두 마디 IK 로 무기 위에 놓는다.
# 블렌더 IK 제약은 뼈 꼬리를 끝점으로 쓰는데 바이페드 FBX 뼈는 꼬리가 90° 옆이라 틀린다 → 관절 자리(머리)로 직접 계산.
weapon = main = off = None; long_ax = 2; arm_rig = 1.0
if A.get("two_hand"):
    hands = {bmap[k]: k[0] for k in ("L Hand", "R Hand") if k in bmap}
    found = []
    for o in bpy.data.objects:
        if o.type != "MESH" or (A.get("weapon") and o.name != A["weapon"]):
            continue
        q = o
        while q is not None and not (q.parent == rig and q.parent_type == "BONE"):
            q = q.parent
        if q is not None and q.parent_bone in hands:
            ext = [max(c[i] for c in o.bound_box) - min(c[i] for c in o.bound_box) for i in range(3)]
            found.append((max(ext) * o.matrix_world.to_scale()[ext.index(max(ext))], o, hands[q.parent_bone], ext.index(max(ext))))
    if not found:
        print("@@JSON@@" + json.dumps({"ok": False, "error": "두 손 무기를 못 찾음 — 손 뼈에 붙은 메시가 없다(weapon 에 물체 이름을 주거나 two_hand 를 끄라)"}, ensure_ascii=False)); raise SystemExit(0)
    _, weapon, main, long_ax = max(found, key=lambda t: t[0])
    off = "L" if main == "R" else "R"
    if not all(f"{s} {b}" in bmap for s in "LR" for b in ("UpperArm", "Forearm", "Hand")):
        print("@@JSON@@" + json.dumps({"ok": False, "error": "두 손 무기: 손 뼈 이름을 못 맞춤"}, ensure_ascii=False)); raise SystemExit(0)
    bpy.context.view_layer.update()
    arm_rig = ((wpos(off + " Forearm") - wpos(off + " UpperArm")).length + (wpos(off + " Hand") - wpos(off + " Forearm")).length)
WR = {"L": 9, "R": 10}; SH = {"L": 5, "R": 6}; EL = {"L": 7, "R": 8}
def two_hand(J):
    jm, jo = Vector(J[WR[main]]), Vector(J[WR[off]])
    # 무기 방향: 영상 방향에 이미 맞춘 캐릭터의 「주 손 → 다른 손」(두 손을 무기가 꿰뚫게 · 애니메이터가 하는 방식).
    # 영상 손목 선은 깊이를 잘못 읽은 프레임에서 방향 자체가 틀렸다(봉술 55~65 프레임 · 다른 손이 키의 20% 떨어짐).
    # 두 손이 너무 가까워(팔 길이의 15% 미만) 방향이 흐릴 때만 영상 손목 선으로.
    t = wpos(off + " Hand") - wpos(main + " Hand")
    if t.length < 0.15 * arm_rig:
        t = jo - jm
    if t.length < 1e-6:
        return None
    t.normalize()
    ax = weapon.matrix_world.col[long_ax].to_3d().normalized()
    if ax.dot(t) < 0:
        ax = -ax
    turn_about(P(main + " Hand"), ax.rotation_difference(t))
    ax = weapon.matrix_world.col[long_ax].to_3d().normalized()
    org = weapon.matrix_world @ (sum((Vector(c) for c in weapon.bound_box), Vector()) / 8)
    # 쥔 간격: 프레임마다의 영상 손목 거리는 깊이를 잘못 읽어 튄다(봉술 2.3~2.7초: 두 손을 붙여 쥐었는데 팔 길이의 1.4배로 읽음).
    # 실제 두 손 간격은 동작 중 거의 그대로 → 구간 하나의 값(grip_ratio × 팔 길이 · 도구가 중앙값으로 준다)을 쓴다.
    grip = float(A.get("grip_ratio") or 0.6) * arm_rig
    w0 = wpos(off + " Hand")
    q = w0 if (w0 - wpos(main + " Hand")).length >= 0.15 * arm_rig else wpos(main + " Hand") + ax * grip
    tgt = org + ax * (q - org).dot(ax)                     # 무기 축 위의 점 = 다른 손이 쥘 자리
    S, E, Wp = wpos(off + " UpperArm"), wpos(off + " Forearm"), wpos(off + " Hand")
    a1, b1 = (E - S).length, (Wp - E).length
    if (tgt - S).length > (a1 + b1) * 0.98:                 # 그 자리에 팔이 안 닿으면 축 위에서 어깨에 가장 가까운 점
        near = org + ax * (S - org).dot(ax)
        if (near - S).length < (tgt - S).length:
            tgt = near
    d = min(max((tgt - S).length, abs(a1 - b1) + 1e-4), a1 + b1 - 1e-4)
    u = (tgt - S).normalized()
    n = (E - S) - u * (E - S).dot(u)
    if n.length < 1e-6:
        n = u.cross(Vector((0, 0, 1)))
    n.normalize()
    ca = max(-1.0, min(1.0, (a1 * a1 + d * d - b1 * b1) / (2 * a1 * d)))
    E2 = S + u * a1 * ca + n * a1 * math.sqrt(1 - ca * ca)
    align(P(off + " UpperArm"), W2A @ (E2 - S))
    align(P(off + " Forearm"), W2A @ (tgt - wpos(off + " Forearm")))
    w = wpos(off + " Hand")
    miss = ((w - org) - ax * (w - org).dot(ax)).length       # 다른 손목이 무기 축에서 떨어진 거리
    return {"axis_dot": round(abs(weapon.matrix_world.col[long_ax].to_3d().normalized().dot(t)), 4),   # 1 = 무기 축이 손목 선과 나란함
            "off_hand_miss": round(miss, 4)}
rep = []
axes = detail_axes() if any(len(p["joints"]) >= 133 for p in A["poses"]) else {}
for p, f in zip(A["poses"], A["frames"]):
    sc.frame_set(f)
    for pb in rig.pose.bones:
        pb.rotation_quaternion = (1, 0, 0, 0); pb.location = (0, 0, 0)
    bpy.context.view_layer.update()
    J = p["joints"]
    # 몸통 방향: 골반 좌→우 선(수평)을 영상에 맞춘다(엉덩이 뼈를 수직축으로)
    hv = W2A @ (Vector(J[12]) - Vector(J[11])); hv.z = 0
    if p.get("yaw") is not None:                           # 12-09: 매 프레임은 이어 붙인 몸 방향(옆모습에서 뒤집히지 않게 · refpose.body_yaw)
        hv = W2A @ Vector((math.cos(math.radians(p["yaw"])), math.sin(math.radians(p["yaw"])), 0.0)); hv.z = 0
    hips = rig.pose.bones[bmap["Pelvis"]]
    cur = rig.pose.bones[bmap["R Thigh"]].head - rig.pose.bones[bmap["L Thigh"]].head; cur.z = 0
    if hv.length > 1e-6 and cur.length > 1e-6:
        R = cur.normalized().rotation_difference(hv.normalized()).to_matrix().to_4x4()
        hh = hips.head.copy(); hips.matrix = Matrix.Translation(hh) @ R @ Matrix.Translation(-hh) @ hips.matrix
        bpy.context.view_layer.update()
    row = {"pose": p["no"], "frame": f}
    for k, s, e in CHAIN:
        row[k] = align(rig.pose.bones[bmap[k]], W2A @ (pt(J, e) - pt(J, s)))
    # 12-09 체형 보정 「위팔 벌림」(맥스 창고 입히기 sjBodyFit 와 같은 뜻): 위팔을 몸 바깥쪽(허벅지 좌우 선)으로 spread 도.
    # 머리 · 후드가 큰 캐릭터에서 팔이 가려 동작이 작아 보이는 것(2~3등신 시험 캐릭터 둘 · 12-02 · 12-09). 아래팔은 따라 돈다.
    spread = float(A.get("arm_spread") or 0.0)
    if spread > 0:
        side = rig.pose.bones[bmap["R Thigh"]].head - rig.pose.bones[bmap["L Thigh"]].head
        for k, out in (("L UpperArm", -side), ("R UpperArm", side)):
            pb = rig.pose.bones[bmap[k]]; cur = bone_dir(rig, pb); ax = cur.cross(out.normalized())
            if ax.length > 1e-6:
                R = Matrix.Rotation(math.radians(spread), 4, ax.normalized()); h = pb.head.copy()
                pb.matrix = Matrix.Translation(h) @ R @ Matrix.Translation(-h) @ pb.matrix
                bpy.context.view_layer.update()
        row["arm_spread"] = spread
    if len(J) >= 133:
        align_details(J, row, axes)
    if weapon is not None:
        got = two_hand(J)
        if got:
            row.update(got)
    for pb in rig.pose.bones:
        pb.keyframe_insert("rotation_quaternion", frame=f)
    rep.append(row)
# 12-09 발 붙이기(매 프레임일 때 · 맥스 FOOT_LOCK 과 같은 기준): 블로킹은 몸 위치를 안 옮겨 디딤발이 미끄러지고 떴다.
# 가장 낮은 발을 바닥(쉬는 자세의 발목 높이)에 맞추고, 붙은 구간(속도 < 키 1.2% · 높이 < 바닥 + 키 3% · 4프레임+) 동안은
# 그 발이 제자리에 있게 몸 전체(골반)를 옮긴다. 구간 사이는 마지막 옮김을 그대로 — 튀지 않는다.
feet_rep = None
if A.get("foot_plant") and all(k in bmap for k in ("L Foot", "R Foot", "Head")) and len(A["frames"]) >= 8:
    rig.data.pose_position = "REST"; bpy.context.view_layer.update()
    h0 = min(wpos("L Foot").z, wpos("R Foot").z)
    H = (wpos("Head") - (wpos("L Foot") + wpos("R Foot")) / 2).length * 1.15
    rig.data.pose_position = "POSE"; bpy.context.view_layer.update()
    fr = A["frames"]; F = {}
    for f in fr:
        sc.frame_set(f); F[f] = {s: wpos(s + " Foot").copy() for s in "LR"}
    dz = {f: h0 - min(F[f]["L"].z, F[f]["R"].z) for f in fr}
    def spans(s):
        on = []
        for i, f in enumerate(fr):
            z = F[f][s].z + dz[f]
            v = (F[f][s].xy - F[fr[i - 1]][s].xy).length if i else 0.0
            on.append(z < h0 + 0.03 * H and v < 0.012 * H)
        out, i = [], 0
        while i < len(on):
            if on[i]:
                j = i
                while j + 1 < len(on) and on[j + 1]:
                    j += 1
                if j - i + 1 >= 4:
                    out.append((i, j))
                i = j + 1
            else:
                i += 1
        return out
    sp = {s: spans(s) for s in "LR"}
    lock = [None] * len(fr)
    for s in "LR":
        for i, j in sp[s]:
            for k in range(i, j + 1):
                if lock[k] is None:
                    lock[k] = s
    off_xy = Vector((0, 0)); anchor = None; cur = None; offs = {}
    for i, f in enumerate(fr):
        s = lock[i]
        if s is not None and (s != cur or anchor is None):
            anchor = F[f][s].xy + off_xy; cur = s
        if s is None:
            cur = None; anchor = None
        else:
            off_xy = anchor - F[f][s].xy
        offs[f] = Vector((off_xy.x, off_xy.y, dz[f]))
    hips = P("Pelvis"); W3i = rig.matrix_world.to_3x3().inverted()
    for f in fr:
        sc.frame_set(f)
        hips.location = (0, 0, 0)                          # 앞 프레임에 넣은 위치 키가 이 프레임에도 들어와 있다 — 0 에서 다시(쌓이지 않게)
        bpy.context.view_layer.update()
        hips.matrix = Matrix.Translation(W3i @ offs[f]) @ hips.matrix
        bpy.context.view_layer.update()
        hips.keyframe_insert("location", frame=f)
    # 고정한 발이 고정한 동안 얼마나 움직였나(0 이어야). 두 발이 다 붙은 프레임은 몸을 옮겨 한 발만 잡을 수 있다 —
    # 다른 발까지 잡으려면 다리 IK 가 필요하다(따로 센다).
    slide = 0.0; a = None; prev = None
    for k, f in enumerate(fr):
        s = lock[k]
        sc.frame_set(f)
        if s is None:
            a = prev = None
            continue
        if s != prev:
            a = wpos(s + " Foot").xy.copy(); prev = s
        slide = max(slide, (wpos(s + " Foot").xy - a).length)
    both = sum(1 for k in range(len(fr)) if any(i <= k <= j for i, j in sp["L"]) and any(i <= k <= j for i, j in sp["R"]))
    feet_rep = {"spans": {s: len(sp[s]) for s in "LR"}, "locked_frames": sum(x is not None for x in lock),
                "max_slide_in_spans": round(slide, 4), "both_down_frames": both, "height": round(H, 4)}
for f, label in A.get("markers") or []:
    sc.timeline_markers.new(str(label), frame=int(f))
sc.frame_start, sc.frame_end = A["frames"][0], A["frames"][-1]
bpy.ops.wm.save_as_mainfile(filepath=A["save"], copy=False)
print("@@JSON@@" + json.dumps({"ok": True, "keys": len(rep), "frames": A["frames"], "fit": rep, "saved": A["save"], "armature": rig.name,
      "action": new_act.name, "kept_action": old_act.name if old_act is not None else None,
      "weapon": ({"object": weapon.name, "main_hand": main} if weapon is not None else None), "feet": feet_rep}, ensure_ascii=False))
