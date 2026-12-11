"""영상 픽셀과 뼈대 세계 좌표를 대조한다. 카메라 추정과 마디 평가는 따로 한다."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np


ANCHORS = (5, 6, 11, 12)
FRONT = np.array([[1., 0., 0.], [0., 0., -1.], [0., 1., 0.]])
MIN_SCORE = .35
LIMBS = {
    "왼위팔": ((5,), (7,)), "왼아래팔": ((7,), (9,)), "오른위팔": ((6,), (8,)), "오른아래팔": ((8,), (10,)),
    "왼허벅지": ((11,), (13,)), "왼정강이": ((13,), (15,)), "오른허벅지": ((12,), (14,)), "오른정강이": ((14,), (16,)),
}
EDGES = {
    "몸통": ((11, 12), (5, 6)), "머리": ((5, 6), (0,)), **LIMBS,
    "왼손": ((91,), (100,)), "오른손": ((112,), (121,)), "왼발": ((15,), (17,)), "오른발": ((16,), (20,)),
}
BENDS = {"왼무릎": (11, 13, 15), "오른무릎": (12, 14, 16), "왼팔꿈치": (5, 7, 9), "오른팔꿈치": (6, 8, 10)}
FACE = ((3, 4), (0,))
JOINT_COLORS = {
    5: (95, 203, 255), 7: (75, 140, 255), 9: (125, 100, 255), 11: (80, 220, 242), 13: (90, 180, 245), 15: (142, 112, 251),
    6: (255, 190, 70), 8: (255, 225, 108), 10: (250, 144, 123), 12: (223, 210, 95), 14: (252, 193, 119), 16: (255, 143, 166),
    91: (125, 100, 255), 112: (250, 144, 123), 100: (100, 140, 250), 121: (245, 200, 118), 17: (82, 152, 248), 20: (238, 186, 94),
}


def _rotation(matrix):
    u, _, vt = np.linalg.svd(matrix)
    u[:, -1] *= np.linalg.det(u @ vt)
    return u @ vt


def _fit(x, y, w, previous):
    """중심을 뺀 몸통 점에 대한 가중 약원근 최소제곱. 평면의 모호함은 작은 정면 사전항으로 누른다."""
    mx, my = np.average(x, axis=0, weights=w), np.average(y, axis=0, weights=w)
    x, y = x - mx, y - my
    nx = np.sqrt(np.average(np.sum(x*x, axis=1), weights=w))
    ny = np.sqrt(np.average(np.sum(y*y, axis=1), weights=w))
    if min(nx, ny) < 1e-8 or min(np.linalg.svd(x, compute_uv=False)[1] / nx,
                                 np.linalg.svd(y, compute_uv=False)[1] / ny) < .04:
        return None
    x, y, w = x/nx, y/ny, w/w.sum()
    # 몸통이 평면이면 화면에 없는 회전이 잘 정해지지 않는다. 장면마다 뒤집히는 해에 작은 비용을 준다.
    prior = .004
    basis = np.eye(3)
    prior_points = FRONT.T
    x = np.vstack((x, prior_points))
    y = np.vstack((y, basis[:, :2]))
    weights = np.repeat(np.sqrt(np.r_[w, np.full(3, prior)]), 2)
    size = len(w)
    rot = previous.copy()
    scale = 1.0

    def residual_jac(r, s):
        q = x @ r.T
        pred = q[:, :2].copy()
        pred[:size] *= s
        jac = np.zeros((len(q), 2, 4))
        jac[:, 0, 1], jac[:, 0, 2] = q[:, 2], -q[:, 1]
        jac[:, 1, 0], jac[:, 1, 2] = -q[:, 2], q[:, 0]
        jac[:size, :, :3] *= s
        jac[:size, :, 3] = pred[:size]
        return (y-pred).ravel()*weights, jac.reshape(-1, 4)*weights[:, None]

    for _ in range(20):
        err, jac = residual_jac(rot, scale)
        delta = np.linalg.lstsq(jac, err, rcond=None)[0]
        delta /= max(1., np.linalg.norm(delta) / .5)
        if np.linalg.norm(delta) < 1e-6:
            break
        cost = err @ err
        for step in (1., .5, .25, .125):
            trial = cv2.Rodrigues(delta[:3]*step)[0] @ rot
            gain = scale * np.exp(delta[3]*step)
            diff, _ = residual_jac(trial, gain)
            if diff @ diff < cost:
                rot, scale = trial, gain
                break
        else:
            break
    return rot, scale*ny/nx


def fit_cameras(world, xy, score, *, sigma=1.5):
    """몸통만 카메라 보정에 쓴다. 팔·다리·머리 오차가 카메라 보정에 흡수되지 않게 한다."""
    x, y, w = world[:, ANCHORS, :], xy[:, ANCHORS, :], score[:, ANCHORS]
    valid = (w >= MIN_SCORE) & np.isfinite(x).all(axis=-1) & np.isfinite(y).all(axis=-1)
    good = []
    previous = FRONT
    for i, mask in enumerate(valid):
        if mask.sum() < 3:
            continue
        got = _fit(x[i, mask], y[i, mask], w[i, mask], previous)
        if got is not None:
            previous, scale = got
            good.append((i, previous, scale))
    if not good:
        raise ValueError("카메라를 맞출 몸통 점이 모자란다")
    ids, rotations, scales = map(np.asarray, zip(*good))
    n = len(x)
    at = np.arange(n)
    smooth = lambda values, loc: _smooth(np.column_stack([np.interp(at, loc, v) for v in values.T]), sigma)
    rs = np.stack([_rotation(m.reshape(3, 3)) for m in smooth(rotations.reshape(-1, 9), ids)])
    ss = np.exp(smooth(np.log(scales)[:, None], ids)[:, 0])
    shifts, frames = [], []
    for i, mask in enumerate(valid):
        if mask.any():
            error = y[i, mask] - ss[i] * (x[i, mask] @ rs[i, :2].T)
            shifts.append(np.average(error, axis=0, weights=w[i, mask]))
            frames.append(i)
    return rs, ss, smooth(np.array(shifts), frames), ids


def _smooth(values, sigma):
    if sigma <= 0 or len(values) == 1:
        return values
    radius = max(1, round(3*sigma))
    weights = np.exp(-.5 * (np.arange(-radius, radius+1) / sigma)**2)
    padded = np.pad(values, ((radius, radius), (0, 0)), mode="edge")
    return np.column_stack([np.convolve(col, weights/weights.sum(), mode="valid") for col in padded.T])


def project(world, cameras):
    rot, scale, shift, _ = cameras
    return np.einsum("tij,tnj->tni", rot[:, :2], world) * scale[:, None, None] + shift[:, None]


def _vec(points, start, end):
    return points[:, end, :].mean(axis=1) - points[:, start, :].mean(axis=1)


def _angle(a, b):
    size = np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
    dot = np.divide((a*b).sum(axis=1), size, out=np.full(len(a), np.nan), where=size > 1e-10)
    return np.degrees(np.arccos(np.clip(dot, -1, 1)))


def _stats(values):
    finite = np.asarray(values, float)
    finite = finite[np.isfinite(finite)]
    if not len(finite):
        return {"n": 0, "median": None, "p90": None, "mean": None}
    return {"n": len(finite), "median": float(np.median(finite)), "p90": float(np.percentile(finite, 90)),
            "mean": float(np.mean(finite))}


def measure(world, xy, score, *, frames=None, sigma=1.5):
    """프레임별 눈금과 요약을 돌려준다. 좌표가 없거나 영상 점수가 낮으면 해당 항목을 비운다."""
    world, xy, score = (np.asarray(a, float) for a in (world, xy, score))
    if world.ndim != 3 or world.shape[1:] != (133, 3) or xy.shape != world.shape[:2]+(2,) or score.shape != world.shape[:2]:
        raise ValueError("입력 모양은 3D (프레임, 133, 3), 2D (프레임, 133, 2), 점수 (프레임, 133)여야 한다")
    ticks = np.arange(len(xy)) if frames is None else np.asarray(frames)
    if ticks.shape != (len(xy),) or np.any(np.diff(ticks) <= 0):
        raise ValueError("프레임 번호는 입력과 같은 수의 오름차순이어야 한다")
    score = np.where(np.isfinite(score), np.clip(score, 0, 1), 0)
    cam = fit_cameras(world, xy, score, sigma=sigma)
    pred = project(world, cam)
    truth = np.where((score >= MIN_SCORE)[..., None], xy, np.nan)
    axes = {key: _angle(_vec(truth, *ends), _vec(pred, *ends)) for key, ends in EDGES.items()}
    bends = {}
    for key, (a, b, c) in BENDS.items():
        v = _angle(truth[:, b]-truth[:, a], truth[:, c]-truth[:, b])
        p = _angle(pred[:, b]-pred[:, a], pred[:, c]-pred[:, b])
        bends[key] = {"video": v, "projected": p, "error": abs(p-v)}
    flips = {}
    for key in LIMBS:
        vec = _vec(world, *EDGES[key])
        depth = np.einsum("ti,ti->t", vec, cam[0][:, 2])
        far = abs(depth) > .3 * np.linalg.norm(vec, axis=1)
        flips[key] = np.r_[False, (np.diff(ticks) == 1) & far[:-1] & far[1:] & (depth[:-1]*depth[1:] < 0)]
    pitch = lambda pts: np.degrees(np.arctan2(-pts[:, 1], abs(pts[:, 0])))
    v, p = (_vec(points, *FACE) for points in (truth, pred))
    vp, pp = pitch(v), pitch(p)
    bias = np.where((np.linalg.norm(v, axis=1) > 1e-8) & (np.linalg.norm(p, axis=1) > 1e-8), pp-vp, np.nan)
    counts = np.sum(list(flips.values()), axis=0)
    summary = {"direction_deg": _stats(list(axes.values())), "bend_deg": _stats([b["error"] for b in bends.values()]),
               "knee_deg": _stats([b["error"] for k,b in bends.items() if "무릎" in k]),
               "elbow_deg": _stats([b["error"] for k,b in bends.items() if "팔꿈치" in k]),
               "depth_flips": {**_stats(counts), "total": int(counts.sum())}, "head_pitch_deg": _stats(bias),
               "camera_frames": len(cam[3]), "by_segment": {k: _stats(a) for k,a in axes.items()},
               "by_joint": {k: _stats(row["error"]) for k,row in bends.items()},
               "flips_by_segment": {k: int(a.sum()) for k,a in flips.items()}}
    return {"summary": summary, "projected": pred, "video": truth, "direction_deg": axes, "bends": bends, "depth_flips": flips,
            "head_pitch": {"video": vp, "projected": pp, "bias": bias}, "cameras": cam}


def draw(image, truth, projected, errors):
    """회색 영상 뼈대와 좌우 색 결과 뼈대를 같은 화면에 표시한다."""
    image = image.copy()
    labels = []
    edges = {**EDGES, "어깨 연결": ((5,), (6,)), "골반 연결": ((11,), (12,))}
    bounds = np.array(image.shape[:2][::-1])
    font = max(.48, float(bounds[0])/1900)
    for points, is_video in ((truth, True), (projected, False)):
        for name, (a,b) in edges.items():
            start, end = points[list(a)].mean(axis=0), points[list(b)].mean(axis=0)
            if not np.isfinite([start, end]).all():
                continue
            px, py = np.rint(np.clip([start, end], -2*bounds, 3*bounds)).astype(int).tolist()
            color = (185, 185, 185) if is_video else (70, 165, 255) if name.startswith("왼") else (255, 190, 65) if name.startswith("오른") else (105, 239, 175)
            cv2.line(image, px, py, color, 1 if is_video else 3, cv2.LINE_AA)
            if not is_video:
                for point, indexes in ((px,a), (py,b)):
                    cv2.circle(image, point, 5, (32, 32, 32), -1, cv2.LINE_AA)
                    dot_color = JOINT_COLORS.get(indexes[0], color) if len(indexes) == 1 else color
                    cv2.circle(image, point, 3, dot_color, -1, cv2.LINE_AA)
                if errors.get(name, 0) >= 25:
                    labels.append((np.rint((start+end)/2).astype(int), f"{errors[name]:.0f}"))
    placed = []
    for (x, y), label in labels:
        x = int(np.clip(x+8, 2, image.shape[1]-35))
        y = int(np.clip(y, 16, image.shape[0]-3))
        for _ in range(len(placed)):
            if not any(abs(x-a) < 26 and abs(y-b) < 15 for a, b in placed):
                break
            y = y+16 if y+16 < image.shape[0] else 16
        placed.append((x,y))
        cv2.putText(image, label, (x,y), cv2.FONT_HERSHEY_SIMPLEX, font, (20, 20, 20), 4, cv2.LINE_AA)
        cv2.putText(image, label, (x,y), cv2.FONT_HERSHEY_SIMPLEX, font, (70, 75, 255), 1, cv2.LINE_AA)
    return image


def capture_reference(source, models, start_sec, end_sec, *, start, fps, markers, legacy=None):
    """RTMW3D 자른 칸 좌표를 사람 상자의 아핀 눈금으로 원본 픽셀에 돌려놓는다."""
    from . import pose_onnx, refpose

    det = pose_onnx.Detector(models["det"])
    p3 = pose_onnx.Pose3D(models["pose3d"]) if legacy is None else None
    if legacy is not None:
        secs = np.array([f["sec"] for f in legacy])
        if not len(secs) or not np.all(np.diff(secs) > 0):
            raise ValueError("dense 프레임 시각이 비었거나 순서가 다르다")
    frames = {}
    for count, sec, image in refpose.iter_frames(Path(source), start_sec, end_sec + .5/fps, 1):
        if count >= refpose.MAX_FRAMES:
            raise ValueError("영상 구간이 너무 길다 — start_sec와 end_sec를 줄여라")
        frame = start + round((sec-start_sec)*fps)
        if frame > start + round((end_sec-start_sec)*fps):
            break
        if frame in frames:
            continue
        box = pose_onnx.biggest(det(image))
        xy, score = [[None, None] for _ in range(133)], [0.]*133
        if box is not None:
            size = p3.size if p3 is not None else (288, 384)
            if p3 is not None:
                k = p3(image, box, whole_body=True)
            else:
                at = int(np.argmin(abs(secs-sec)))
                if abs(secs[at]-sec) >= .5/fps:
                    raise ValueError("dense 시각이 참조 영상 구간과 맞지 않는다")
                row = legacy[at]
                k = (np.column_stack((np.asarray(row["joints"])[:, 0], -np.asarray(row["joints"])[:, 2],
                                      np.asarray(row["score"]))) if row.get("joints") is not None else None)
            if k is not None:
                center, scale = pose_onnx._bbox_cs(box)
                _, scale = pose_onnx._affine(size, scale, center, image)
                coords = (k[:, :2]/size - .5)*scale + center
                limit = np.array(image.shape[:2][::-1])
                usable = ((coords >= 0) & (coords < limit)).all(axis=1)
                xy, score = coords.tolist(), np.where(usable, k[:, -1], 0).tolist()
        frames[frame] = {"frame": frame, "sec": sec, "xy": xy, "score": score}
    return {"schema": "overlay_pixels_v1", "source": str(source), "start_sec": start_sec, "end_sec": end_sec,
            "start": start, "fps": fps, "markers": markers, "frames": list(frames.values())}


def _json_array(array):
    return np.where(np.isfinite(array), array.astype(object), None).tolist()


def save_evaluation(ref, evaluation, folder):
    """프레임·마디별 수치와 마커의 겹친 그림을 새 결과 폴더에 남긴다."""
    from . import refpose

    result = folder / "overlay_metrics.json"
    rot, scale, shift, fitted = evaluation["cameras"]
    details = {"summary": evaluation["summary"], "frames": [f["frame"] for f in ref["frames"]],
               "seconds": [f["sec"] for f in ref["frames"]], "video_xy": _json_array(evaluation["video"]),
               "projected_xy": _json_array(evaluation["projected"]),
               "direction_deg": {k: _json_array(a) for k,a in evaluation["direction_deg"].items()},
               "bends": {k: {name: _json_array(a) for name,a in row.items()} for k,row in evaluation["bends"].items()},
               "depth_flips": {k: a.tolist() for k,a in evaluation["depth_flips"].items()},
               "head_pitch": {k: _json_array(a) for k,a in evaluation["head_pitch"].items()},
               "cameras": {"rotation": rot.tolist(), "scale": scale.tolist(), "shift": shift.tolist(), "fitted_indices": fitted.tolist()}}
    result.write_text(json.dumps(details, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    wanted = dict(ref["markers"])
    if not wanted:
        return result, []
    start_sec, fps = ref["start_sec"], ref["fps"]
    indexes = {f["frame"]: i for i,f in enumerate(ref["frames"])}
    images = []
    for _, sec, img in refpose.iter_frames(Path(ref["source"]), start_sec, ref["end_sec"]+.5/fps, 1):
        frame = ref["start"] + round((sec-start_sec)*fps)
        if frame not in wanted or frame not in indexes:
            continue
        i = indexes[frame]
        image = draw(img, evaluation["video"][i], evaluation["projected"][i], {k:a[i] for k,a in evaluation["direction_deg"].items()})
        file = folder / f"overlay_{frame:04}.png"
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            raise ValueError(f"겹친 그림을 저장하지 못했다 — {frame} 프레임")
        file.write_bytes(encoded.tobytes())
        images.append({"frame": frame, "marker": wanted.pop(frame), "path": str(file)})
        if not wanted:
            break
    return result, images
