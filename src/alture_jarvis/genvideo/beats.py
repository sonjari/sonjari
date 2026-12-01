# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""노래 박자 재기 — numpy 만(librosa · scipy · torch 없음) (2026-11-25 · 설계 §7-5).

왜 직접 재나: 노래 모델은 요청한 박자를 안 지킨다(11-25 r6040: 98 BPM 요청 → 실제 129). 컷은 **잰 박자**에만 붙인다.
제품 venv 에 librosa 가 없고 귀(Demucs · torch 1.7GB)는 첫 판에서 뺐다(대표 11-25) → 가벼운 길을 손으로 짠다.

방식(librosa 의 beat_track 과 같은 뼈대 · Ellis 2007 「Beat Tracking by Dynamic Programming」):
1. 소리 세기 변화(스펙트럼 flux · 로그 세기) → 시작 세기 곡선
2. 그 곡선의 자기상관 + 120 BPM 언저리를 조금 더 믿는 가중 → 빠르기
3. 「박자 간격이 일정할수록 · 시작 세기가 클수록 좋다」를 동적 계획법으로 → 박자 시각

**요청 BPM(bpm_hint)은 박자 자체로 쓰지 않는다** — 잰 빠르기의 절반 · 두 배 가운데 어느 것을 고를지(옥타브)만 정한다.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

SR = 22050
N_FFT = 2048
HOP = 512
FPS_ENV = SR / HOP  # 시작 세기 곡선의 초당 칸 수(약 43)
BPM_LO, BPM_HI = 60.0, 200.0
#: 빠르기 가중(로그 정규 · 120 BPM 가운데 · 폭 1 옥타브) — librosa 기본과 같은 결.
PRIOR_CENTER, PRIOR_OCTAVES = 120.0, 1.0
#: 동적 계획법에서 간격이 흔들리는 것을 얼마나 싫어하나(librosa 기본 100).
TIGHTNESS = 100.0
#: 박이 뚜렷하다고 볼 빠르기 점수(1등 후보의 가중 자기상관). 11-25 양방향: 노래 6곡 0.26~0.46 · 흰 잡음 · 들쭉 잡음 8개 0.06~0.16 ·
#   두 박 재기가 서로 갈린 노래 2곡(s6600 0.17 · s2200 0.08)도 아래로 — 그런 노래는 막지 않고 「박이 뚜렷하지 않다」고 알린다.
#   동적 계획법은 잡음에도 고른 간격을 만들어서(고른 박 비율 1.0) 간격으로는 못 가른다.
CLEAR_STRENGTH = 0.2
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class BeatError(ValueError):
    pass


def load_mono(path: Path, exe: str, sr: int = SR, timeout: float = 300) -> np.ndarray:
    out = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, timeout=timeout, check=False, creationflags=_NO_WINDOW)
    raw = out.stdout or b""
    return np.frombuffer(raw[: len(raw) // 4 * 4], dtype=np.float32).copy()


def onset_envelope(y: np.ndarray, sr: int = SR) -> np.ndarray:
    """시작 세기 곡선(순수 함수) — 칸 t 의 가운데 = t × HOP / sr 초."""
    if len(y) < N_FFT:
        return np.zeros(0, np.float32)
    pad = N_FFT // 2
    y = np.pad(y.astype(np.float32), (pad, pad))
    count = 1 + (len(y) - N_FFT) // HOP
    window = np.hanning(N_FFT).astype(np.float32)
    env = np.zeros(count, np.float32)
    prev = None
    for start in range(0, count, 512):  # 큰 곡도 메모리를 적게 쓰게 덩어리로
        stop = min(count, start + 512)
        idx = np.arange(start, stop)[:, None] * HOP + np.arange(N_FFT)[None, :]
        mag = np.abs(np.fft.rfft(y[idx] * window, axis=1))
        logmag = np.log1p(1000.0 * mag / N_FFT).astype(np.float32)
        if prev is not None:
            logmag_full = np.vstack([prev[None, :], logmag])
        else:
            logmag_full = np.vstack([logmag[:1], logmag])
        flux = np.maximum(0.0, np.diff(logmag_full, axis=0)).mean(axis=1)
        env[start:stop] = flux
        prev = logmag[-1]
    # 느린 바탕(소리 크기 자체)을 빼서 「갑자기 커짐」만 남긴다
    k = int(FPS_ENV)  # 약 1초 이동 평균
    base = np.convolve(env, np.ones(k, np.float32) / k, mode="same")
    env = np.maximum(0.0, env - base)
    peak = float(env.max()) if env.size else 0.0
    return env / peak if peak > 0 else env


def tempo_candidates(env: np.ndarray, fps: float = FPS_ENV) -> list[tuple[float, float]]:
    """(빠르기 BPM, 점수) 내림차순(순수 함수). 자기상관 × 120 언저리 가중."""
    if env.size < fps * 8:
        return []
    x = env - env.mean()
    spec = np.fft.rfft(x, n=2 * len(x))
    ac = np.fft.irfft(np.abs(spec) ** 2)[: len(x)]
    ac = ac / (ac[0] + 1e-9)
    lags = np.arange(len(ac))
    with np.errstate(divide="ignore"):
        bpm = 60.0 * fps / lags
    ok = (bpm >= BPM_LO) & (bpm <= BPM_HI)
    prior = np.exp(-0.5 * (np.log2(np.where(ok, bpm, 1.0) / PRIOR_CENTER) / PRIOR_OCTAVES) ** 2)
    score = np.where(ok, ac * prior, -np.inf)
    out: list[tuple[float, float]] = []
    for lag in np.argsort(-score)[:40]:
        if not np.isfinite(score[lag]):
            break
        # 이웃 칸으로 포물선 맞춤 → 칸보다 고운 간격
        if 1 <= lag < len(ac) - 1:
            a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
            shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
        else:
            shift = 0.0
        value = 60.0 * fps / (lag + float(np.clip(shift, -0.5, 0.5)))
        if all(abs(value - v) / v > 0.03 for v, _ in out):
            out.append((round(value, 2), round(float(score[lag]), 4)))
        if len(out) >= 5:
            break
    return out


def pick_tempo(candidates: list[tuple[float, float]], bpm_hint: float | None = None) -> float | None:
    """가장 높은 점수 빠르기 — bpm_hint 가 있으면 그 절반 · 두 배 가운데 hint 에 가장 가까운 것(옥타브만 고른다)."""
    if not candidates:
        return None
    best = candidates[0][0]
    if not bpm_hint:
        return best
    # 실제로 잡힌 후보와 그 절반 · 두 배만 — 아무 배수나 곱하면 없는 빠르기를 만든다(r6020: 130 × 2/3 = 86.7 을 고를 뻔함)
    options = [(value * m, rank) for rank, (value, _) in enumerate(candidates) for m in (0.5, 1.0, 2.0)]
    options = [(o, rank) for o, rank in options if BPM_LO / 1.5 <= o <= BPM_HI * 1.2]
    return min(options, key=lambda item: (round(abs(np.log2(item[0] / bpm_hint)), 2), item[1]))[0]


def track(env: np.ndarray, bpm: float, fps: float = FPS_ENV, tightness: float = TIGHTNESS) -> np.ndarray:
    """박자 칸(순수 함수 · 동적 계획법). 돌려주는 값은 env 칸 번호."""
    if env.size == 0 or not bpm:
        return np.zeros(0, int)
    period = 60.0 * fps / bpm
    local = np.convolve(env, np.exp(-0.5 * (np.arange(-int(period), int(period) + 1) * 32.0 / period) ** 2), mode="same")
    score = local.astype(np.float64).copy()
    back = -np.ones(len(env), int)
    window = np.arange(-int(round(2 * period)), -int(round(period / 2)) + 1)
    penalty = -tightness * np.log(-window / period) ** 2
    for t in range(len(env)):
        idx = t + window
        valid = idx >= 0
        if not valid.any():
            continue
        cand = score[idx[valid]] + penalty[valid]
        j = int(np.argmax(cand))
        if cand[j] > 0:
            score[t] = local[t] + cand[j]
            back[t] = idx[valid][j]
    # 끝 언저리(마지막 한 간격)에서 점수가 높은 칸부터 거꾸로 따라간다 — 다만 소리가 끝난 뒤 칸은 빼고
    tail = max(0, len(env) - int(round(period)) - 1)
    live = np.where(local > 0.05 * local.max())[0]
    last_live = int(live[-1]) if live.size else len(env) - 1
    end_region = np.arange(min(tail, last_live), last_live + 1)
    t = int(end_region[np.argmax(score[end_region])]) if end_region.size else int(np.argmax(score))
    beats = [t]
    while back[t] >= 0:
        t = int(back[t])
        beats.append(t)
    beats = np.array(beats[::-1])
    # 소리가 거의 없는 앞뒤(무음 · 반주 전) 박자는 뺀다
    strong = local[beats] > 0.1 * np.median(local[beats]) if beats.size else beats
    return beats[strong] if beats.size else beats


def loudness_map(y: np.ndarray, sr: int = SR, step: float = 0.5) -> list[float]:
    """step 초마다 소리 세기(가장 큰 칸 대비 dB · 순수 함수) — 조용함 → 터짐 자리를 사람 · 클로드가 고르게."""
    n = int(sr * step)
    if len(y) < n:
        return []
    count = len(y) // n
    rms = np.sqrt((y[: count * n].reshape(count, n).astype(np.float64) ** 2).mean(axis=1)) + 1e-9
    db = 20 * np.log10(rms / rms.max())
    return [round(float(v), 1) for v in db]


def analyse(path: Path, exe: str, *, bpm_hint: float | None = None) -> dict[str, Any]:
    y = load_mono(path, exe)
    if y.size < SR * 8:
        raise BeatError("노래가 8초보다 짧거나 못 읽었다")
    env = onset_envelope(y)
    cands = tempo_candidates(env)
    bpm = pick_tempo(cands, bpm_hint)
    if bpm is None:
        raise BeatError("빠르기를 못 찾았다(박자가 뚜렷하지 않은 노래)")
    frames = track(env, bpm)
    beats = [round(float(f) * HOP / SR, 3) for f in frames]
    strength = float(cands[0][1]) if cands else 0.0
    agrees = None if not bpm_hint else bool(abs(np.log2(bpm / bpm_hint)) < 0.045)  # 약 3%
    return {"bpm": round(float(bpm), 2), "bpm_candidates": [(float(v), float(s)) for v, s in cands], "bpm_hint": bpm_hint, "agrees_with_hint": agrees,
            "beats": beats, "beat_strength": round(strength, 3), "beat_clear": strength >= CLEAR_STRENGTH,
            "duration_sec": round(len(y) / SR, 3), "loudness_db_per_half_sec": loudness_map(y)}
