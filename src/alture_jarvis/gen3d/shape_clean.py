# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""모양용 그림 무늬 빼기 (2026-11-24 · 실험기록 §12 · 설계 `docs/설계_3D3차_전체정리_2026-11-24.ko.md` §1-D).

뿌리: 3D 생성기가 털 줄무늬 같은 **밝기 무늬를 모양(골 · 지느러미)으로 만든다**. 대조판은 이마 빗살 · 몸 골이 그대로,
무늬를 옅게 한 그림을 모양 단계에 넣은 판은 빗살이 거의 사라짐(씨앗 하나 · n=1 — 확정 전).
전부 흐리면(센 판) 눈두덩까지 사라졌다 → **약한 판**: 어두운 줄만 주변 밝기로 들어 올리고(밝은 곳은 안 건드림),
채도가 높은 곳(초록 눈 · 분홍 코 · 귀)과 아주 어두운 곳(눈동자)은 지킨다.
더해 **대상 테두리 띠는 손대지 않는다** — 흰 바탕 사진에서 윤곽선이 밝아져 배경 지우기가 윤곽을 깎지 않게.

결정론(같은 그림 → 같은 바이트) · 순수 함수 · opencv + numpy 만.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

#: 11-24 약한 판 값(§12 표 · 278초 판) — 바꾸면 실험기록에 근거를 남긴다.
SIGMA_PX_AT_1024 = 9.0
KEEP_SAT = 0.22
KEEP_DARK = 0.12
#: 테두리 띠(화소 · 1024 기준) — 이 안쪽만 손댄다.
RIM_PX_AT_1024 = 6


def subject_mask(rgb: np.ndarray, alpha: np.ndarray | None) -> np.ndarray:
    """대상 자리(0/1). 알파가 있으면 그대로 · 없으면 「흰 바탕에서 먼 곳」(밝고 무채색이 아닌 곳) + 구멍 메우기."""
    import cv2

    if alpha is not None and (alpha < 250).any():
        m = (alpha > 128).astype(np.uint8)
    else:
        lum = rgb.mean(axis=2)
        sat = rgb.max(axis=2) - rgb.min(axis=2)
        m = ((lum < 0.94) | (sat > 0.08)).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        # 바깥과 이어지지 않은 빈칸(대상 안의 흰 털)은 대상
        flood = m.copy()
        h, w = flood.shape
        ff = np.zeros((h + 2, w + 2), np.uint8)
        cv2.floodFill(flood, ff, (0, 0), 2)
        m = ((flood != 2)).astype(np.uint8)
    return m


def clean(rgb: np.ndarray, alpha: np.ndarray | None = None) -> tuple[np.ndarray, dict[str, Any]]:
    """rgb: H×W×3 float 0~1. 돌려줌: (모양용 rgb, 잰 것)."""
    import cv2

    h, w = rgb.shape[:2]
    scale = max(h, w) / 1024.0
    sigma = max(3.0, SIGMA_PX_AT_1024 * scale)
    rim = max(2, int(round(RIM_PX_AT_1024 * scale)))
    mask = subject_mask(rgb, alpha).astype(np.float32)
    inner = cv2.erode(mask.astype(np.uint8), np.ones((2 * rim + 1, 2 * rim + 1), np.uint8)).astype(np.float32)
    lum = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    k = int(sigma * 6) | 1
    ls = cv2.GaussianBlur(lum * mask, (k, k), sigma) / np.maximum(cv2.GaussianBlur(mask, (k, k), sigma), 1e-4)
    target = np.maximum(lum, ls)                     # 들어 올리기만(밝은 곳은 그대로)
    hsv = cv2.cvtColor((np.clip(rgb, 0, 1) * 255).astype(np.uint8), cv2.COLOR_RGB2HSV)
    sat = hsv[..., 1] / 255.0
    keep = ((sat > KEEP_SAT) | (lum < KEEP_DARK)).astype(np.uint8)
    # 11-24 시험: 7 칸만 넓히면 흐림 뒤 눈 가장자리가 반만 지켜져 눈 윤곽이 0.09 밝아졌다 → 11 칸
    keep = cv2.dilate(keep, np.ones((11, 11), np.uint8)).astype(np.float32)
    keep = cv2.GaussianBlur(keep, (15, 15), 4)
    touch = inner * (1.0 - np.clip(keep, 0, 1))      # 손대는 정도(0~1)
    new = lum + (target - lum) * touch
    out = np.clip(rgb * (new / np.maximum(lum, 0.02))[..., None], 0, 1)
    changed = np.abs(new - lum) > 0.02
    info = {"sigma_px": round(sigma, 1), "rim_px": rim, "subject_share": round(float(mask.mean()), 3),
            "changed_share_of_subject": round(float(changed.sum() / max(mask.sum(), 1)), 3),
            "mean_lift": round(float((new - lum)[mask > 0].mean()) if mask.any() else 0.0, 4),
            "kept_share": round(float((keep > 0.5)[mask > 0].mean()) if mask.any() else 0.0, 3)}
    return out, info


def clean_file(src: Path, dst: Path) -> dict[str, Any]:
    """그림 파일 → 모양용 그림 파일(PNG · 알파 보존)."""
    from PIL import Image

    im = Image.open(src)
    has_alpha = im.mode in ("RGBA", "LA") or "transparency" in im.info
    im = im.convert("RGBA")
    arr = np.asarray(im).astype(np.float32) / 255.0
    alpha = (arr[..., 3] * 255).astype(np.uint8) if has_alpha else None
    out, info = clean(arr[..., :3], alpha)
    res = np.concatenate([out, arr[..., 3:4]], axis=2) if has_alpha else out
    Image.fromarray((res * 255 + 0.5).astype(np.uint8), "RGBA" if has_alpha else "RGB").save(dst)
    return {**info, "from": Path(src).name, "to": Path(dst).name,
            "why": "털 줄무늬 같은 밝기 무늬가 3D 모양(골 · 지느러미)으로 새는 것을 막는다(11-24 §12 · n=1)",
            "color_note": "색도 이 그림에서 칠해져 무늬가 옅다 — 프린트(한 색)에는 상관없음 · 색 판은 원래 사진 다시 칠하기가 따로(준비 중)"}
