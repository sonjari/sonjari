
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
rep = []
for p, f in zip(A["poses"], A["frames"]):
    sc.frame_set(f)
    for pb in rig.pose.bones:
        pb.rotation_quaternion = (1, 0, 0, 0); pb.location = (0, 0, 0)
    bpy.context.view_layer.update()
    J = p["joints"]
    # 몸통 방향: 골반 좌→우 선(수평)을 영상에 맞춘다(엉덩이 뼈를 수직축으로)
    hv = W2A @ (Vector(J[12]) - Vector(J[11])); hv.z = 0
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
    for pb in rig.pose.bones:
        pb.keyframe_insert("rotation_quaternion", frame=f)
    rep.append(row)
sc.frame_start, sc.frame_end = A["frames"][0], A["frames"][-1]
bpy.ops.wm.save_as_mainfile(filepath=A["save"], copy=False)
print("@@JSON@@" + json.dumps({"ok": True, "keys": len(rep), "frames": A["frames"], "fit": rep, "saved": A["save"], "armature": rig.name,
      "action": new_act.name, "kept_action": old_act.name if old_act is not None else None}, ensure_ascii=False))
