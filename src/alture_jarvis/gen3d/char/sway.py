# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Damped world-space chain with fixed 120 Hz integration and parent-local rotation checks."""

import numpy as np
from .hair import unit

PRESETS = {"A": (4.0, 3.0, 0.70), "B": (3.5, 2.4, 0.5), "C": (3.0, 1.8, 0.35)}
H = 1 / 120


def step(p, previous, goal, hz, zeta):
    w = 2 * np.pi * hz
    return p + np.exp(-2 * zeta * w * H) * (p - previous) + (H * w) ** 2 * (goal - p)


def continuous(keys):
    out = unit(keys)
    for i in range(1, len(out)):
        flip = (out[i] * out[i - 1]).sum(-1) < 0
        out[i] = np.where(np.asarray(flip)[..., None], -out[i], out[i])
    return out


def multiply(q, r):
    a, v = q[0], q[1:]
    b, w = r[0], r[1:]
    return np.r_[a * b - v @ w, a * w + b * v + np.cross(v, w)]


def inv(q):
    return q * np.array([1, -1, -1, -1])


def rotate(q, v):
    t = 2 * np.cross(q[1:], v)
    return v + q[0] * t + np.cross(q[1:], t)


def between(a, b):
    a, b = unit(a), unit(b)
    if a @ b < -0.9999999:
        return np.r_[0, unit(np.cross(a, np.eye(3)[np.argmin(abs(a))]))]
    return unit(np.r_[1 + a @ b, np.cross(a, b)])


def turn(frames=91, pivot=(0, 0, 0)):
    u = np.clip((np.arange((frames - 1) * 4 + 1) / 4 - 20) / 24, 0, 1)
    yaw = np.pi * (1 - np.cos(np.pi * u)) / 2
    c, s = np.cos(yaw), np.sin(yaw)
    motion = np.tile(np.eye(4), (len(u), 1, 1))
    motion[:, 0, 0] = motion[:, 1, 1] = c
    motion[:, 0, 1] = -s
    motion[:, 1, 0] = s
    pivot = np.asarray(pivot)
    motion[:, :3, 3] = pivot - motion[:, :3, :3] @ pivot
    return motion


def back_profile(points, root, r):
    v = np.asarray(points)
    step_z = r * 10 / 54
    v = v[np.abs(v[:, 0] - root[0]) < r * 2.22]
    if not len(v):
        return np.empty((0, 2))
    bins = np.rint(v[:, 2] / step_z).astype(int)
    z, ids = np.unique(bins, return_inverse=True)
    y = np.full(len(z), -np.inf)
    np.maximum.at(y, ids, v[:, 1])
    return np.column_stack((z * step_z, y))


def project(points, profile, center, r, root_x):
    p = points.copy()
    if len(profile):
        z, y = profile.T
        inside = (p[:, 2] >= z[0]) & (p[:, 2] <= z[-1]) & (abs(p[:, 0] - root_x) < r * 2.22)
        p[inside, 1] = np.maximum(p[inside, 1], np.interp(p[inside, 2], z, y) + r * 8 / 54)
    delta = p - center
    dist = np.linalg.norm(delta, axis=1)
    inside = dist < r
    if inside.any():
        p[inside] = center + unit(delta[inside]) * r
    return p


def metrics(points, goals, stop, radius):
    tip = points[:, -1]
    lag = np.linalg.norm(tip - goals[:, -1], axis=-1)
    dev = np.linalg.norm(tip[stop:] - tip[-1], axis=-1)
    stable = np.maximum.accumulate(dev[::-1])[::-1] <= 0.005
    return {
        "lag_cm": float(lag.max() * 100),
        "overshoot_cm": float(dev.max() * 100),
        "settle_frames": int(np.flatnonzero(stable)[0]),
    }


def simulate(rest, motion, profile, center, radius, preset="B", stop=44):
    rest = np.asarray(rest, float)
    motion = np.asarray(motion, float)
    if motion.shape[1:] != (4, 4) or (len(motion) - 1) % 4 or not np.allclose(motion[0], np.eye(4)):
        raise ValueError("120 Hz 운동은 묶음 자세의 단위 변환에서 시작해야 한다")
    if not 0 <= stop < (len(motion) - 1) // 4 + 1 or not np.isfinite(motion).all() or radius <= 0:
        raise ValueError("운동의 정지 프레임 또는 머리 반경 오류")
    if not np.allclose(np.linalg.det(motion[:, :3, :3]), 1, atol=1e-6) or not np.allclose(
        motion[:, 3], [0, 0, 0, 1]
    ):
        raise ValueError("반사나 투영이 섞인 머리 변환")
    if not np.allclose(motion[:, :3, :3] @ motion[:, :3, :3].transpose(0, 2, 1), np.eye(3), atol=1e-6):
        raise ValueError("크기 없는 강체 변환 필요")
    f0, f1, zeta = PRESETS[preset]
    hz = np.linspace(f0, f1, len(rest))[:, None]
    bind = project(rest, profile, center, radius, rest[0, 0])
    bind[0] = rest[0]
    lengths = np.linalg.norm(np.diff(bind, axis=0), axis=1)
    p = bind.copy()
    prev = p.copy()
    samples, goals = [], []
    # Advance one second with the character at rest before publishing frame zero.
    timeline = np.concatenate((np.repeat(motion[:1], 120, axis=0), motion[1:]))
    for k, M in enumerate(timeline, -119):
        rot, tr = M[:3, :3], M[:3, 3]
        goal = bind @ rot.T + tr
        new = step(p, prev, goal, hz, zeta)
        new[0] = goal[0]
        for _ in range(4):
            for j, length in enumerate(lengths, 1):
                new[j] = new[j - 1] + unit(new[j] - new[j - 1]) * length
                local = (new[j : j + 1] - tr) @ rot
                new[j] = project(local, profile, center, radius, rest[0, 0])[0] @ rot.T + tr
        prev, p = p, new
        if k >= 0 and k % 4 == 0:
            samples.append(p.copy())
            goals.append(goal)
    samples, goals = np.array(samples), np.array(goals)
    keys = []
    for pts, M in zip(samples, motion[::4]):
        local = (pts - M[:3, 3]) @ M[:3, :3]
        parent = np.array([1.0, 0, 0, 0])
        row = []
        for original, want in zip(np.diff(bind, axis=0), np.diff(local, axis=0)):
            change = between(original, rotate(inv(parent), want))
            row.append(change)
            parent = unit(multiply(parent, change))
        keys.append(row)
    keys = continuous(keys)
    dots = (keys[1:] * keys[:-1]).sum(-1)
    angles = np.degrees(2 * np.arccos(np.clip(dots, 0, 1)))
    rot = motion[::4, :3, :3]
    speed = np.degrees(np.arccos(np.clip(((rot[1:] * rot[:-1]).sum((1, 2)) - 1) / 2, -1, 1)))
    moving = np.flatnonzero(speed > 1e-5)
    bound = np.maximum(15.0, 2 * speed)
    if len(moving):
        bound[: moving[0]] = 1.0
    initial = float(np.degrees(2 * np.arccos(np.clip(abs(keys[0, :, 0]), 0, 1))).max())
    qa = {
        "initial_deg": initial,
        "bone_step_max_deg": angles.max(0).tolist(),
        "jumps": int((angles > bound[:, None] + 1e-6).sum()),
        "min_dot": float(dots.min()),
        "rest_adjustment": float(np.linalg.norm(bind - rest, axis=1).max()),
    }
    return {
        "keys": keys,
        "bind": bind,
        "points": samples,
        "motion": motion[::4],
        "qa": qa,
        "metrics": metrics(samples, goals, stop, radius),
    }
