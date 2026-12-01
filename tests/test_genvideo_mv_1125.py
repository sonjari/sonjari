"""뮤비 모드 — 컷 표 검사 · 장 단위 누적 · 붙인 뒤 점검 (2026-11-25 · 설계 §7-3 · §7-6).

11-25 손으로 만든 158초 뮤비에서 실제로 걸린 함정을 시험으로 박는다:
- 4.9초 컷마다 반올림하면 끝에서 0.16초 늦었다 → 누적 시각을 장으로 끊는다.
- 빠진 장면 · 같은 장면 두 번 · 틈 · 겹침은 붙이기 전에 멈춘다.
- 한 컷을 0.5초 민 판을 점검이 「경계에서 안 바뀜」 · 「밀린 자리 튐」 두 곳으로 잡았다.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from alture_jarvis.genvideo import mv
from alture_jarvis.genvideo_tools import GenVideoTools
from alture_jarvis.video_read.scan import ffmpeg_exe


def _cuts(n: int = 5, step: float = 4.9, start: float = 0.0, black: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    return [{"shot": f"S{i}", "file": mv.BLACK if i in black else f"S{i}.mp4",
             "t0": round(start + i * step, 6), "t1": round(start + (i + 1) * step, 6)} for i in range(n)]


# ── 컷 표 ────────────────────────────────────────────────────────────
def test_a_clean_table_has_no_errors() -> None:
    assert mv.validate_cuts(_cuts())["errors"] == []


@pytest.mark.parametrize("change, word", [
    (lambda c: c[2].update(t0=c[2]["t0"] + 0.5), "틈"),
    (lambda c: c[2].update(t0=c[2]["t0"] - 0.5), "겹침"),
    (lambda c: c[3].update(shot="S1"), "같은 장면 두 번"),
    (lambda c: c[1].update(file=""), "안 골랐다"),
    (lambda c: c[1].update(t1=c[1]["t0"]), "0 이하"),
    (lambda c: c[1].update(t0=None), "숫자가 아니다"),
])
def test_a_broken_table_is_refused_with_the_reason(change: Any, word: str) -> None:
    cuts = _cuts()
    change(cuts)
    errors = mv.validate_cuts(cuts)["errors"]
    assert errors and any(word in e for e in errors), errors


def test_black_may_repeat_and_a_short_moving_cut_is_only_a_warning() -> None:
    cuts = _cuts(5, black=(1, 3))
    assert mv.validate_cuts(cuts)["errors"] == []
    short = [{"shot": "A", "file": "a.mp4", "t0": 0, "t1": 1.2}, {"shot": "B", "file": "b.mp4", "t0": 1.2, "t1": 6.0}]
    found = mv.validate_cuts(short)
    assert found["errors"] == [] and any("A" in w and "2.5" in w for w in found["warnings"])


def test_cumulative_frames_do_not_drift_like_per_cut_rounding_did() -> None:
    cuts = _cuts(10, 4.9)
    counts = mv.frame_bounds(cuts)
    assert sum(counts) == round(49.0 * mv.FPS) == 1176
    naive = sum(round(4.9 * mv.FPS) for _ in cuts)  # 11-25 첫 판 방식
    assert naive - sum(counts) == 4  # 4장 = 0.167초 — 실제로 본 0.16초 밀림
    pos = np.cumsum([0, *counts])[:-1]
    assert [int(p) for p in pos] == [round(c["t0"] * mv.FPS) for c in cuts]


# ── 붙인 뒤 점검(합성 숫자) ───────────────────────────────────────────
def _video(cuts: list[dict[str, Any]], shift: dict[int, int] | None = None, black_level: float = 0.0,
           flash: tuple[int, int] | None = None) -> np.ndarray:
    """컷마다 다른 무늬의 고요한 화면 — shift = {컷 번호: 실제로 늦게 바뀐 장 수} · flash = (컷 번호, 그 컷 안 장) 부터 조명만 밝아짐."""
    shift = shift or {}
    base = round(cuts[0]["t0"] * mv.FPS)
    total = round(cuts[-1]["t1"] * mv.FPS) - base
    frames = np.zeros((total, 60, 104), np.float32)
    bounds = [round(c["t0"] * mv.FPS) - base + shift.get(i, 0) for i, c in enumerate(cuts)] + [total]
    for i, cut in enumerate(cuts):
        if cut["file"] == mv.BLACK:
            frames[bounds[i]: bounds[i + 1]] = black_level
            continue
        pattern = np.random.default_rng(i).uniform(20, 200, (60, 104)).astype(np.float32)
        frames[bounds[i]: bounds[i + 1]] = pattern
        if flash and flash[0] == i:  # 같은 무늬 · 밝기와 대비만 바뀜(무대 조명 번쩍임)
            frames[bounds[i] + flash[1]: bounds[i + 1]] = np.clip(pattern * 1.35 + 30, 0, 255)
    return frames


def _check(frames: np.ndarray, cuts: list[dict[str, Any]], audio: bool = True) -> dict[str, Any]:
    return mv.check_numbers(frames, cuts, end=cuts[-1]["t1"], has_audio=audio)


def test_a_clean_video_passes() -> None:
    cuts = _cuts(6, black=(2,))
    out = _check(_video(cuts), cuts)
    assert out["ok"], out["problems"]


def test_a_cut_shifted_half_a_second_is_caught_twice() -> None:
    cuts = _cuts(6)
    out = _check(_video(cuts, shift={3: 12}), cuts)  # 0.5초 = 12장 늦게 바뀜
    joined = " ".join(out["problems"])
    assert not out["ok"] and "안 바뀐다" in joined and "튐" in joined


def test_a_stage_light_flash_inside_a_cut_is_not_a_jump() -> None:
    """11-25 v2: 밝기 차로 재니 조명 번쩍임 셋(P8 62.0 · 63.5 · P19 117.9초)을 튐으로 잡았다 — 모양 차로 바꿨다."""
    cuts = _cuts(5)
    frames = _video(cuts, flash=(2, 30))
    bright = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    assert bright.max() > 25  # 옛 기준(밝기 차 25)이면 걸렸을 크기
    out = _check(frames, cuts)
    assert out["ok"], out["problems"]


def test_a_bright_black_cut_no_sound_and_wrong_length_are_named() -> None:
    cuts = _cuts(4, black=(1,))
    out = _check(_video(cuts, black_level=30)[:-12], cuts, audio=False)
    joined = " ".join(out["problems"])
    assert "검지 않다" in joined and "소리" in joined and "길이" in joined


def test_cuts_that_start_late_in_the_song_are_checked_from_zero() -> None:
    cuts = _cuts(4, start=30.0)
    out = _check(_video(cuts), cuts)
    assert out["ok"], out["problems"]
    out = _check(_video(cuts, shift={2: 12}), cuts)
    assert not out["ok"]


# ── 실제 ffmpeg 로 붙이고 점검 ───────────────────────────────────────
@pytest.mark.skipif(ffmpeg_exe() is None, reason="ffmpeg 없음")
def test_assemble_real_clips_then_check_and_catch_a_shift(tmp_path: Path) -> None:
    exe = ffmpeg_exe()
    clips = []
    for i, source in enumerate(["testsrc", "smptebars", "rgbtestsrc"]):
        clip = tmp_path / f"c{i}.mp4"
        subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"{source}=s=320x180:r=24:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)], check=True, timeout=120)
        clips.append(clip)
    song = tmp_path / "song.wav"
    subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=12", str(song)],
                   check=True, timeout=60)
    cuts = [{"shot": "A", "file": str(clips[0]), "t0": 1.0, "t1": 3.45},  # 2초 시안을 늘려 씀(끝 장면 늘리기)
            {"shot": "K", "file": mv.BLACK, "t0": 3.45, "t1": 4.0},
            {"shot": "B", "file": str(clips[1]), "t0": 4.0, "t1": 5.9},
            {"shot": "C", "file": str(clips[2]), "t0": 5.9, "t1": 8.35}]
    out = tmp_path / "mv.mp4"
    made = mv.assemble(cuts, song, out, exe=exe, size=(208, 120), song_offset=1.0)
    assert made["frames"] == round(8.35 * 24) - round(1.0 * 24)
    check = mv.check_video(out, cuts, end=8.35, exe=exe)
    assert check["ok"], check["problems"]
    moved = [dict(c) for c in cuts]  # 표만 0.5초 민 것 → 점검이 잡는다
    moved[2]["t0"] += 0.5
    moved[1]["t1"] += 0.5
    assert not mv.check_video(out, moved, end=8.35, exe=exe)["ok"]


def test_assemble_refuses_a_broken_table_before_touching_ffmpeg(tmp_path: Path) -> None:
    cuts = _cuts(3)
    cuts[2]["shot"] = "S0"
    with pytest.raises(mv.MvError, match="같은 장면 두 번"):
        mv.assemble(cuts, tmp_path / "s.wav", tmp_path / "o.mp4", exe="ffmpeg-that-does-not-exist")


# ── 도구 ────────────────────────────────────────────────────────────
class _Config:
    def __init__(self, root: Path) -> None:
        self.data_dir = root / "data"
        self.documents_dir = root / "docs"
        self.output_dir = root / "outputs"
        self.genvideo_bin_dir = self.genvideo_models_dir = self.genvideo_ltx_dir = ""
        self.genvideo_gpu = self.genvideo_busy_cmd = ""


class _Packs:
    def __init__(self, on: bool) -> None:
        self.on = on

    def is_enabled(self, pack_id: str) -> bool:
        return self.on and pack_id == "genvideo"


def test_mv_tools_are_refused_when_the_pack_is_off_and_paths_go_through_the_file_check(tmp_path: Path) -> None:
    off = GenVideoTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs(False))
    with pytest.raises(PermissionError, match="pack_disabled"):
        off.mv_check({"video": "x.mp4", "cuts": []})

    def refuse(raw: str) -> Path:
        raise PermissionError("path_outside_allowed_roots")

    on = GenVideoTools(_Config(tmp_path), resolve=refuse, packs=_Packs(True))
    with pytest.raises(PermissionError, match="outside"):
        on.mv_assemble({"song": "C:/secret/song.wav", "cuts": _cuts(2)})


def test_mv_assemble_returns_a_reason_for_a_bad_table_not_a_crash(tmp_path: Path) -> None:
    song = tmp_path / "s.wav"
    song.write_bytes(b"RIFF")
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    tools = GenVideoTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs(True))
    bad = [{"shot": "A", "file": str(clip), "t0": 0, "t1": 3}, {"shot": "A", "file": str(clip), "t0": 3, "t1": 6}]
    out = tools.mv_assemble({"song": str(song), "cuts": bad})
    assert out["ok"] is False and "같은 장면 두 번" in out["error"]
    out = tools.mv_assemble({"song": str(song), "cuts": [{"shot": "A", "file": str(clip), "t0": None, "t1": 3}]})
    assert out["ok"] is False
    not_video = tmp_path / "a.txt"
    not_video.write_text("x")
    out = tools.mv_check({"video": str(not_video), "cuts": _cuts(2)})
    assert out["ok"] is False and "파일이 아니다" in out["error"]


def test_mv_assemble_names_the_bad_table_even_without_ffmpeg(tmp_path: Path, monkeypatch) -> None:
    """12-02 공개 CI(ffmpeg 없음): 표 흠보다 「ffmpeg 가 없다」가 먼저 나와 고칠 곳을 잘못 알려 줬다."""
    song = tmp_path / "s.wav"
    song.write_bytes(b"RIFF")
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    tools = GenVideoTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs(True))

    def no_ffmpeg():
        raise OSError("ffmpeg 가 없다")

    monkeypatch.setattr(tools, "_ffmpeg", no_ffmpeg)
    bad = [{"shot": "A", "file": str(clip), "t0": 0, "t1": 3}, {"shot": "A", "file": str(clip), "t0": 3, "t1": 6}]
    out = tools.mv_assemble({"song": str(song), "cuts": bad})
    assert out["ok"] is False and "같은 장면 두 번" in out["error"]
