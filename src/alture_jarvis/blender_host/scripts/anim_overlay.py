# SPDX-License-Identifier: GPL-3.0-or-later
"""동작을 저장하거나 바꾸지 않고 COCO 대응 관절의 세계 좌표를 읽는다."""

rig = pick_rig(A.get("armature"))
mapped = resolve(rig, A["candidates"])
bones = {key: rig.pose.bones[name] for key, name in mapped.items()}
scene = bpy.context.scene
axis = dir_axis(rig)
world = rig.matrix_world


def head(key):
    return world @ bones[key].head if key in bones else None


def tip(key):
    bone = bones.get(key)
    if bone is None:
        return None
    rest = bone.bone.matrix_local.col[axis].to_3d().normalized()
    children = [(rest.dot(child.bone.head_local-bone.bone.head_local), child) for child in bone.children]
    length, child = max(children, key=lambda pair: pair[0], default=(0., None))
    if length > 1e-6:
        return world @ child.head
    return world @ (bone.head + bone_dir(rig, bone)*bone.bone.length)


def head_axes():
    if not all(k in bones for k in ("Head", "L Thigh", "R Thigh")):
        return None
    hips = bones["R Thigh"].bone.head_local - bones["L Thigh"].bone.head_local
    forward = Vector((0, 0, 1)).cross(world.to_3x3() @ hips)
    if forward.length < 1e-8:
        return None
    rest = world @ bones["Head"].bone.matrix_local
    score = [(rest.col[i].to_3d().normalized().dot(forward.normalized()), i) for i in range(3) if i != axis]
    dot, index = max(score, key=lambda pair: abs(pair[0]))
    return (index, 1. if dot >= 0 else -1.) if abs(dot) > 1e-6 else None


def face(points, axes):
    if axes is None:
        return
    bone = bones["Head"]
    index, sign = axes
    matrix = world @ bone.matrix
    up = matrix.col[axis].to_3d().normalized()
    front = matrix.col[index].to_3d().normalized() * sign
    half = (world.to_3x3() @ (bone_dir(rig, bone)*bone.bone.length)).length
    center = head("Head") + .35*half*up
    # 귀와 코는 대개 뼈가 없다. 쉬는 뼈대의 앞과 머리 길이에서 정한 대용점이다.
    right = front.cross(up).normalized()
    points[3], points[4] = center - .25*half*right, center + .25*half*right
    points[0] = center + .45*half*front


body = {5: "L UpperArm", 6: "R UpperArm", 7: "L Forearm", 8: "R Forearm", 9: "L Hand", 10: "R Hand",
        11: "L Thigh", 12: "R Thigh", 13: "L Calf", 14: "R Calf", 15: "L Foot", 16: "R Foot", 91: "L Hand", 112: "R Hand"}
ends = {17: "L Foot", 20: "R Foot", 100: "L Hand", 121: "R Hand"}
axes = head_axes()
rows = []
for frame in A["frames"]:
    scene.frame_set(int(frame))
    world = rig.matrix_world
    points = [None]*133
    for i, key in body.items():
        points[i] = head(key)
    for i, key in ends.items():
        points[i] = tip(key)
    face(points, axes)
    rows.append({"frame": frame, "world": [list(p) if p is not None else [None]*3 for p in points],
                 "head": list(head("Head")) if "Head" in bones else None,
                 "neck": list(head("Neck")) if "Neck" in bones else None})
with open(A["out"], "w", encoding="utf-8") as fh:
    json.dump({"rig": rig.name, "frames": rows, "markers": [[m.frame, m.name] for m in scene.timeline_markers]},
              fh, ensure_ascii=False, allow_nan=False)
print("@@JSON@@" + json.dumps({"ok": True, "armature": rig.name, "frames": len(rows)}, ensure_ascii=False))
