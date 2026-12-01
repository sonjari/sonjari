"""모양용 그림 무늬 빼기(gen3d/shape_clean.py · 11-24 · 실험기록 §12) — 줄은 밝아지고 눈 · 윤곽은 그대로 · 무늬 없는 그림은 거의 그대로."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image

from alture_jarvis.gen3d.shape_clean import clean, clean_file


def _cat(stripes: bool = True) -> np.ndarray:
    h = w = 512
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.ones((h, w, 3), np.float32)                     # 흰 바탕
    body = ((xx - 256) / 170) ** 2 + ((yy - 280) / 200) ** 2 < 1
    img[body] = 0.75                                          # 회색 몸
    if stripes:
        band = body & ((yy // 14) % 3 == 0) & (np.abs(xx - 256) > 30)
        img[band] = 0.35                                      # 어두운 줄무늬(가로)
    eye = ((xx - 210) ** 2 + (yy - 200) ** 2) < 14 ** 2
    img[eye] = (0.35, 0.65, 0.35)                             # 초록 눈(채도 높음)
    pupil = ((xx - 300) ** 2 + (yy - 200) ** 2) < 8 ** 2
    img[pupil] = 0.03                                         # 아주 어두운 눈동자
    return img


def _lum(a):
    return a @ np.array([0.299, 0.587, 0.114], np.float32)


def test_stripes_lifted_eyes_and_rim_kept():
    src = _cat()
    out, info = clean(src)
    yy, xx = np.mgrid[0:512, 0:512]
    body = ((xx - 256) / 170) ** 2 + ((yy - 280) / 200) ** 2 < 1
    band = body & ((yy // 14) % 3 == 0) & (np.abs(xx - 256) > 30)
    inner = ((xx - 256) / 150) ** 2 + ((yy - 280) / 180) ** 2 < 1
    lifted = (_lum(out) - _lum(src))[band & inner].mean()
    assert lifted > 0.08                                      # 줄무늬가 확실히 밝아짐
    eye = ((xx - 210) ** 2 + (yy - 200) ** 2) < 10 ** 2
    pupil = ((xx - 300) ** 2 + (yy - 200) ** 2) < 5 ** 2
    assert np.abs(out[eye] - src[eye]).max() < 0.02          # 초록 눈 그대로
    assert np.abs(out[pupil] - src[pupil]).max() < 0.02      # 눈동자 그대로
    import cv2
    # 바깥 2화소 띠(512 그림에서 코드는 바깥 3화소를 지킨다)
    rim = body & ~cv2.erode(body.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    assert np.abs(_lum(out) - _lum(src))[rim].mean() < 0.01  # 테두리 띠는 그대로(배경 지우기가 윤곽을 안 깎게)
    bg = ~(((xx - 256) / 180) ** 2 + ((yy - 280) / 210) ** 2 < 1)
    assert np.abs(out[bg] - src[bg]).max() < 1e-6            # 바탕 안 건드림
    assert info["changed_share_of_subject"] > 0.1


def test_plain_picture_barely_changes():
    # 반례: 무늬 없는 그림(11-24 구름 고양이 실물에선 5.7% · 탁이 22%)
    src = _cat(stripes=False)
    out, info = clean(src)
    assert info["changed_share_of_subject"] < 0.03
    assert np.abs(_lum(out) - _lum(src)).max() < 0.05


def test_never_darkens():
    src = _cat()
    out, _ = clean(src)
    assert (_lum(out) >= _lum(src) - 1e-3).all()             # 들어 올리기만


def test_file_roundtrip_keeps_alpha_and_is_deterministic(tmp_path: Path):
    rgba = np.concatenate([_cat(), np.ones((512, 512, 1), np.float32)], axis=2)
    rgba[:40, :, 3] = 0                                        # 투명한 위쪽
    Image.fromarray((rgba * 255).astype(np.uint8), "RGBA").save(tmp_path / "in.png")
    a = clean_file(tmp_path / "in.png", tmp_path / "a.png")
    clean_file(tmp_path / "in.png", tmp_path / "b.png")
    assert hashlib.sha256((tmp_path / "a.png").read_bytes()).digest() == hashlib.sha256((tmp_path / "b.png").read_bytes()).digest()
    out = np.asarray(Image.open(tmp_path / "a.png"))
    assert out.shape[2] == 4 and (out[:40, :, 3] == 0).all()
    assert "프린트" in a["color_note"]


def test_gen_3d_passes_shape_clean_flag(tmp_path: Path):
    from types import SimpleNamespace

    from alture_jarvis.gen3d_tools import Gen3DTools

    seen = {}

    class _Runner:
        def submit(self, image, **kw):
            seen.update(kw)
            return "g3_x"

        def _notify(self, job_id):
            pass

    img = tmp_path / "a.png"
    Image.fromarray((_cat() * 255).astype(np.uint8)).save(img)
    packs = SimpleNamespace(is_enabled=lambda pid: True)
    cfg = SimpleNamespace(data_dir=tmp_path / "d", documents_dir=tmp_path / "docs", output_dir=tmp_path / "o",
                          gen3d_bin_dir="", gen3d_models_dir="")
    tools = Gen3DTools(cfg, resolve=lambda raw: Path(raw), packs=packs)
    tools._runner = _Runner()
    for given, want in ((True, True), ("true", True), ("false", False), (None, False)):
        seen.clear()
        assert tools.gen_3d({"image_path": str(img), "shape_clean": given})["ok"]
        assert seen["shape_clean"] is want


def test_shape_clean_only_for_pixal3d(tmp_path: Path, monkeypatch):
    # 11-24 trellis.cpp(TRELLIS.2) 실측: 무늬 뺀 탁이가 옆으로 돌아앉음 → TRELLIS.2 에선 건너뛰고 원래 그림으로
    from alture_jarvis.gen3d.runner import Gen3DRunner

    img = tmp_path / "a.png"
    Image.fromarray((_cat() * 255).astype(np.uint8)).save(img)
    from alture_jarvis.gen3d.runner import PIXAL3D_FILES

    (tmp_path / "models").mkdir()
    for name in PIXAL3D_FILES:
        (tmp_path / "models" / name).write_bytes(b"x")
    r = Gen3DRunner(tmp_path / "out", tmp_path / "bin", tmp_path / "models")
    monkeypatch.setattr(r, "ready", lambda: [])
    monkeypatch.setattr(r, "memory_problems", lambda *a, **k: [])
    monkeypatch.setattr(r, "_start_next_locked", lambda: None)
    jt = r.submit(img, model="trellis", shape_clean=True)
    job = r._jobs[jt]
    assert job.image == img and job.shape_clean["skipped"] is True
    jp = r.submit(img, model="pixal3d", shape_clean=True)
    job = r._jobs[jp]
    assert job.image.name == "shape_input.png" and job.image.is_file() and "changed_share_of_subject" in job.shape_clean
