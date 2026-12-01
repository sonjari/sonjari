# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""뮤비 모드 — 컷 표 검사 · 붙이기 · 붙인 뒤 점검 (2026-11-25 · 설계 `docs/설계_노래팩_뮤비모드_2026-11-25.ko.md` §7).

11-25 손으로 만든 뮤비(158초 · 49컷)에서 실제로 걸린 함정을 코드로 박는다:
- 컷마다 길이를 반올림하면 오차가 쌓인다(4.9초 컷 10개 → 끝에서 0.16초 늦음) → **누적 시각을 장 단위로 끊는다**(`frame_bounds`).
- 빠진 장면 · 같은 장면 두 번 · 틈 · 겹침은 붙이기 전에 멈춘다(`validate_cuts`).
- 붙인 뒤에는 컷 경계마다 화면이 실제로 바뀌나 · 경계 밖 큰 튐 · 검은 칸이 검은가 · 길이 · 소리를 잰다(`check_numbers`).
  역검증(11-25): 한 컷을 0.5초 민 판에서 「경계에서 안 바뀜」 · 「밀린 자리 튐」 두 곳을 다 잡았다.

숫자 기준은 11-25 실측에서 정했다(차이 = 104×60 흑백 화면 평균 절댓값 차 · 0~255).
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

FPS = 24
BLACK = "BLACK"
#: 경계에서 밝기 차가 이만큼 · 또는 모양 차가 CUT_MIN_SHAPE 만큼은 바뀌어야 「장면이 바뀌었다」(11-25 48경계 모두 넘음).
CUT_MIN_DIFF = 8.0
CUT_MIN_SHAPE = 0.45
#: 경계 밖에서 모양 차가 이보다 크면 「튐」(조명 번쩍임 최대 0.31 · 밀린 경계 1.06 사이 · 11-25 n=1 쌍 — 여유가 크지 않다).
JUMP_SHAPE = 0.5
#: 이보다 대비가 낮은 화면(한 가지 색)은 모양 차를 0 으로 본다.
FLAT_STD = 2.0
#: 검은 칸 평균 밝기 상한.
BLACK_MAX_MEAN = 3.0
#: 붙인 길이 허용 오차(초).
LENGTH_TOL = 0.1
#: 움직이는 컷은 이보다 짧으면 흐려 보인다(music-video-director-skill · MIT · 설계 §6) — 막지 않고 알린다.
MOVING_MIN_SEC = 2.5
SMALL = (104, 60)
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class MvError(ValueError):
    pass


def validate_cuts(cuts: list[dict[str, Any]], *, tol: float = 1e-3) -> dict[str, Any]:
    """컷 표(순수 함수) → {"errors": [...], "warnings": [...]}. errors 가 있으면 붙이지 않는다.

    컷 = {"shot": 장면 이름, "file": 영상 경로 또는 "BLACK", "t0": 시작 초, "t1": 끝 초}.
    """
    errors: list[str] = []
    warnings: list[str] = []
    if not cuts:
        return {"errors": ["컷이 없다"], "warnings": []}
    seen: dict[str, int] = {}
    for index, cut in enumerate(cuts):
        name = str(cut.get("shot") or cut.get("file") or f"#{index}")
        try:
            t0, t1 = float(cut["t0"]), float(cut["t1"])
        except (KeyError, TypeError, ValueError):
            errors.append(f"{name}: t0 · t1 이 숫자가 아니다")
            continue
        if t1 - t0 <= tol:
            errors.append(f"{name}: 길이가 0 이하({t0:.3f}~{t1:.3f})")
        if not str(cut.get("file") or "").strip():
            errors.append(f"{name}: file 이 비었다(장면을 아직 안 골랐다)")
        is_black = str(cut.get("file") or "") == BLACK
        if not is_black:
            key = str(cut.get("shot") or cut.get("file"))
            if key in seen:
                errors.append(f"같은 장면 두 번: {key}(#{seen[key]} · #{index})")
            seen[key] = index
            if t1 - t0 < MOVING_MIN_SEC:
                warnings.append(f"{name}: {t1 - t0:.2f}초 — 움직이는 컷은 {MOVING_MIN_SEC}초보다 짧으면 흐려 보인다(번쩍임 · 쉼표 컷이면 괜찮다)")
        if index:
            prev = float(cuts[index - 1].get("t1", 0) or 0)
            if t0 - prev > tol:
                errors.append(f"{name}: 앞 컷과 틈 {t0 - prev:.3f}초")
            elif prev - t0 > tol:
                errors.append(f"{name}: 앞 컷과 겹침 {prev - t0:.3f}초")
    return {"errors": errors, "warnings": warnings}


def frame_bounds(cuts: list[dict[str, Any]], fps: int = FPS) -> list[int]:
    """컷마다 장 수(순수 함수). 누적 시각을 장으로 끊어 오차가 쌓이지 않는다 — 합 = round(마지막 t1 × fps) - round(첫 t0 × fps)."""
    return [round(float(c["t1"]) * fps) - round(float(c["t0"]) * fps) for c in cuts]


def shape_diffs(frames_gray: np.ndarray) -> np.ndarray:
    """밝기 · 대비를 맞춘 뒤의 장 사이 차(순수 함수) — 조명이 번쩍여 밝기만 바뀐 것은 작고, 장면이 바뀌거나 깨진 것은 크다.

    11-25 실측(158초 뮤비 · n=1 쌍): 진짜 컷 경계 48곳 최소 0.70 · 무대 조명 번쩍임(주황↔파랑) 최대 0.31 ·
    한 컷을 0.5초 민 판의 밀린 자리 1.06. 한 가지 색 화면(검은 칸 등)은 대비가 없어 0 으로 둔다 — 그 경계는 밝기 차로 본다.
    """
    mean = frames_gray.mean(axis=(1, 2), keepdims=True)
    std = frames_gray.std(axis=(1, 2), keepdims=True)
    z = np.where(std > FLAT_STD, (frames_gray - mean) / np.maximum(std, 1e-6), 0.0)
    return np.abs(np.diff(z, axis=0)).mean(axis=(1, 2))


def check_numbers(frames_gray: np.ndarray, cuts: list[dict[str, Any]], *, end: float,
                  has_audio: bool, fps: int = FPS) -> dict[str, Any]:
    """붙인 영상의 숫자(순수 함수) → 흠 목록.

    frames_gray = (장, 높이, 폭) · cuts = 붙일 때 쓴 표(t0 은 노래 시각 · 영상은 첫 t0 부터).
    경계: 밝기 차 또는 모양 차 하나라도 바뀌면 통과. 튐: 모양 차만 본다 — 11-25 v2 에서 밝기 차로 재니 조명 번쩍임 셋을 튐으로 잘못 잡았다.
    """
    problems: list[str] = []
    diffs = np.abs(np.diff(frames_gray, axis=0)).mean(axis=(1, 2)) if len(frames_gray) > 1 else np.zeros(0)
    shape = shape_diffs(frames_gray) if len(frames_gray) > 1 else np.zeros(0)
    start = float(cuts[0]["t0"]) if cuts else 0.0
    bounds = [float(c["t0"]) - start for c in cuts[1:]]
    for t in bounds:
        i = round(t * fps) - 1
        window = slice(max(0, i - 1), i + 2)
        bright = float(diffs[window].max()) if diffs[window].size else 0.0
        form = float(shape[window].max()) if shape[window].size else 0.0
        if bright < CUT_MIN_DIFF and form < CUT_MIN_SHAPE:
            problems.append(f"경계 {t:.2f}초에서 화면이 안 바뀐다(밝기 차 {bright:.1f} · 모양 차 {form:.2f})")
    near = {round(t * fps) - 1 + k for t in bounds for k in (-1, 0, 1)}
    median = float(np.median(shape)) if shape.size else 0.0
    for i, value in enumerate(shape):
        if i not in near and value > JUMP_SHAPE:
            problems.append(f"경계 밖 튐 {i / fps:.2f}초(모양 차 {float(value):.2f})")
    for cut in cuts:
        if str(cut.get("file")) == BLACK:
            seg = frames_gray[round((float(cut["t0"]) - start) * fps): round((float(cut["t1"]) - start) * fps)]
            if seg.size and float(seg.mean()) > BLACK_MAX_MEAN:
                problems.append(f"검은 칸 {float(cut['t0']):.2f}초가 검지 않다(밝기 {float(seg.mean()):.1f})")
    duration = len(frames_gray) / fps
    want = end - start
    if abs(duration - want) > LENGTH_TOL:
        problems.append(f"길이 {duration:.2f}초 ≠ 컷 표 {want:.2f}초")
    if not has_audio:
        problems.append("소리 줄이 없다")
    return {"ok": not problems, "problems": problems, "frames": int(len(frames_gray)), "duration_sec": round(duration, 3),
            "boundaries": len(bounds), "shape_median": round(median, 3), "jump_limit": JUMP_SHAPE}


# ── ffmpeg 를 부르는 칸 ───────────────────────────────────────────────
def _run(cmd: list[str], *, timeout: float = 600, binary: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=not binary, timeout=timeout, check=False, creationflags=_NO_WINDOW,
                          **({} if binary else {"encoding": "utf-8", "errors": "replace"}))


def _has_audio(path: Path, exe: str) -> bool:
    # ffprobe 가 없는 꾸러미(imageio-ffmpeg)도 있어 ffmpeg 하나로 본다(video_read.scan 과 같은 결).
    out = _run([exe, "-hide_banner", "-i", str(path)], timeout=60)
    return "Audio:" in (out.stderr or "")


def gray_small(path: Path, exe: str, fps: int = FPS) -> np.ndarray:
    width, height = SMALL
    out = _run([exe, "-hide_banner", "-loglevel", "error", "-i", str(path), "-vf", f"fps={fps},scale={width}:{height},format=gray",
                "-f", "rawvideo", "-"], binary=True, timeout=900)
    raw = out.stdout or b""
    count = len(raw) // (width * height)
    return np.frombuffer(raw[: count * width * height], dtype=np.uint8).reshape(count, height, width).astype(np.float32)


def check_video(path: Path, cuts: list[dict[str, Any]], *, end: float, exe: str) -> dict[str, Any]:
    frames = gray_small(path, exe)
    if len(frames) < 2:
        return {"ok": False, "problems": ["영상을 못 읽었다(장 수 0~1)"], "frames": int(len(frames))}
    return check_numbers(frames, cuts, end=end, has_audio=_has_audio(path, exe))


def assemble(cuts: list[dict[str, Any]], song: Path, out: Path, *, exe: str, size: tuple[int, int] = (832, 480),
             song_offset: float = 0.0, fade_out: float = 1.0) -> dict[str, Any]:
    """컷 표 + 노래 → 한 편(설계 §7-3). 컷이 모자라면 끝 장면을 늘리고 넘치면 자른다 — 경계를 마디에 정확히 맞추려고.

    cuts 의 t0 · t1 은 노래 시각(초). song_offset 은 노래에서 첫 컷 t0 에 해당하는 자리(보통 첫 t0 과 같다).
    """
    found = validate_cuts(cuts)
    if found["errors"]:
        raise MvError("컷 표에 흠이 있어 붙이지 않았다: " + " · ".join(found["errors"]))
    width, height = size
    counts = frame_bounds(cuts)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mv_") as tmp_raw:
        tmp = Path(tmp_raw)
        parts = []
        for index, (cut, count) in enumerate(zip(cuts, counts)):
            seconds = count / FPS
            part = tmp / f"p{index:03d}.mp4"
            if str(cut["file"]) == BLACK:
                src = ["-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r={FPS}"]
            else:
                src = ["-i", str(cut["file"])]
            done = _run([exe, "-hide_banner", "-loglevel", "error", "-y", *src, "-vf",
                         f"fps={FPS},scale={width}:{height},setsar=1,tpad=stop_mode=clone:stop_duration={seconds}",
                         "-frames:v", str(count), "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(part)])
            if done.returncode != 0 or not part.is_file():
                raise MvError(f"{cut.get('shot') or cut['file']} 를 못 잘랐다: {(done.stderr or '')[-300:]}")
            parts.append(part)
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
        video = tmp / "video.mp4"
        done = _run([exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
                     "-c", "copy", str(video)])
        if done.returncode != 0:
            raise MvError(f"이어 붙이기 실패: {(done.stderr or '')[-300:]}")
        length = sum(counts) / FPS
        fade = min(fade_out, length / 4)
        done = _run([exe, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-ss", f"{song_offset:.3f}",
                     "-t", f"{length:.3f}", "-i", str(song), "-af", f"afade=t=out:st={max(0.0, length - fade):.3f}:d={fade:.3f}",
                     "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)])
        if done.returncode != 0 or not out.is_file():
            raise MvError(f"노래 깔기 실패: {(done.stderr or '')[-300:]}")
    return {"path": str(out), "cuts": len(cuts), "frames": sum(counts), "duration_sec": round(sum(counts) / FPS, 3),
            "warnings": found["warnings"]}


# ── 컷 표 짜기(설계 §6 · §7-2 mv_cut_plan) ───────────────────────────
#: 컷은 마디보다 이만큼 일찍 끊는다(11-25 손 컷 표 · music-video-director-skill 「박자보다 한 장 일찍」 → 우리는 2장).
EARLY_FRAMES = 2


def bar_grid(beats: list[float], *, first_bar_at: float | None = None, beats_per_bar: int = 4,
             until: float | None = None) -> list[float]:
    """잰 박자 → 마디 시각(순수 함수). first_bar_at 에 가장 가까운 박이 한 마디의 첫 박 · 앞뒤로 마디를 넓힌다.

    잰 박이 끝나는 곳 뒤(노래 끝 쪽 · 소리가 작아 못 잰 곳)는 박 간격 가운데값으로 늘린다 — until 초까지.
    """
    if len(beats) < 2:
        raise MvError("박자가 2개보다 적다 — 박자가 뚜렷하지 않은 노래")
    arr = np.asarray(beats, dtype=np.float64)
    anchor = int(np.argmin(np.abs(arr - first_bar_at))) if first_bar_at is not None else 0
    bars = list(arr[anchor % beats_per_bar::beats_per_bar])
    period = float(np.median(np.diff(arr))) * beats_per_bar
    while bars[0] - period > -1e-6:
        bars.insert(0, bars[0] - period)
    end = until if until is not None else float(arr[-1])
    while bars[-1] + period <= end + period:
        bars.append(bars[-1] + period)
    return [round(float(b), 3) for b in bars]


def plan_cuts(bars: list[float], sequence: list[dict[str, Any]], *, start: float = 0.0, end: float,
              early_frames: int = EARLY_FRAMES, fps: int = FPS) -> list[dict[str, Any]]:
    """장면 순서표 → 컷 표(순수 함수).

    sequence 한 줄 = {"shot": 이름 또는 "BLACK", "bars": 마디 수} · {"shot", "until": 초} · {"shot", "until": "end"}.
    마디로 적은 컷은 「다음 마디 시각 - 2장」에서 끝난다. 첫 줄은 start 에서 시작한다.
    """
    if not sequence:
        raise MvError("장면 순서표가 비었다")
    early = early_frames / fps
    cuts: list[dict[str, Any]] = []
    t = float(start)
    for index, item in enumerate(sequence):
        shot = str(item.get("shot") or "").strip()
        if not shot:
            raise MvError(f"sequence[{index}] 에 shot 이 없다")
        if "bars" in item:
            n = int(item["bars"])
            if n < 1:
                raise MvError(f"{shot}: bars 는 1 이상")
            # 지금 시각 다음에 오는 마디 경계부터 n 개째
            future = [b for b in bars if b - early > t + 1e-3]
            if len(future) < n:
                raise MvError(f"{shot}: 노래 끝까지 마디가 {len(future)}개뿐인데 {n}마디를 달라 했다")
            stop = future[n - 1] - early
        elif item.get("until") == "end":
            stop = float(end)
        elif "until" in item:
            stop = float(item["until"])
        else:
            raise MvError(f"{shot}: bars 나 until 이 있어야 한다")
        stop = min(stop, float(end))
        if stop - t <= 1e-3:
            raise MvError(f"{shot}: 끝 시각 {stop:.3f} 이 시작 {t:.3f} 보다 앞이다")
        cuts.append({"shot": shot, "file": BLACK if shot == BLACK else "", "t0": round(t, 3), "t1": round(stop, 3)})
        t = stop
    if abs(t - float(end)) > 0.05:
        cuts[-1]["note"] = f"노래 끝 {end:.2f}초까지 {end - t:.2f}초가 남는다 — 마지막 줄을 until: end 로"
    return cuts
