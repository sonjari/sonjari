"""뮤비 컷 표 — 박 재기(numpy) · 마디 격자 · 순서표 → 컷 (2026-11-25 · 설계 §3-18 · §7-2).

정답을 아는 합성 딸깍 소리로 잰다(빠르기 · 박 위치). 11-25 에 실제로 걸린 것:
- 아무 배수나 곱해 빠르기 갈래를 고르면 없는 빠르기(r6020: 130 × 2/3 = 86.7)를 고른다 → 잡힌 후보와 그 절반 · 두 배에서만.
- 잡음에도 동적 계획법은 고른 간격을 만든다 → 「박이 뚜렷한가」는 빠르기 점수로(노래 0.26~0.46 · 잡음 0.06~0.16).
- 손으로 만든 49컷 표를 같은 박 · 같은 순서표로 다시 짜면 49/49 같아야 한다.
"""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from alture_jarvis.genvideo import beats as B
from alture_jarvis.genvideo import mv
from alture_jarvis.genvideo_tools import GenVideoTools
from alture_jarvis.video_read.scan import ffmpeg_exe


def _clicks(bpm: float, dur: float = 30.0, offset: float = 0.3, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    sr = B.SR
    rng = np.random.default_rng(seed)
    y = rng.normal(0, 0.02, int(sr * dur)).astype(np.float32)
    truth = np.arange(offset, dur, 60.0 / bpm)
    n = int(0.03 * sr)
    click = (np.sin(2 * np.pi * 1500 * np.arange(n) / sr) * np.exp(-np.arange(n) / (0.005 * sr))).astype(np.float32)
    for i, x in enumerate(truth):
        s = int(x * sr)
        y[s: s + n] += (1.0 if i % 4 == 0 else 0.6) * click[: len(y) - s]
    return y, truth


@pytest.mark.parametrize("bpm", [72, 98, 120, 129, 150])
def test_clicks_give_the_tempo_and_beats_within_one_video_frame(bpm: float) -> None:
    y, truth = _clicks(bpm)
    env = B.onset_envelope(y)
    cands = B.tempo_candidates(env)
    chosen = B.pick_tempo(cands, bpm)
    assert abs(chosen - bpm) / bpm < 0.01
    est = B.track(env, chosen) * B.HOP / B.SR
    err = np.array([np.min(np.abs(est - x)) for x in truth if x > 1])
    assert np.median(err) < 0.025 and err.max() < 1 / 24  # 영상 한 장(42ms) 안
    assert cands[0][1] >= B.CLEAR_STRENGTH


def test_noise_is_not_called_a_clear_beat() -> None:
    for seed in range(3):
        rng = np.random.default_rng(seed)
        y = rng.normal(0, 0.3, B.SR * 40).astype(np.float32)
        assert B.tempo_candidates(B.onset_envelope(y))[0][1] < B.CLEAR_STRENGTH
        level = np.repeat(rng.uniform(0.05, 1, 400), int(B.SR * 0.1)).astype(np.float32)
        lumpy = (rng.normal(0, 1, len(level)) * level).astype(np.float32)
        assert B.tempo_candidates(B.onset_envelope(lumpy))[0][1] < B.CLEAR_STRENGTH


def test_the_hint_only_picks_among_found_candidates_not_any_ratio() -> None:
    r6020 = [(130.11, 0.41), (98.35, 0.30), (197.13, 0.2), (78.36, 0.1)]  # 11-25 실측 후보
    assert B.pick_tempo(r6020, 98) == pytest.approx(98.35)  # 옛 방식은 130 × 2/3 = 86.7 을 골랐다
    b5030 = [(143.9, 0.46), (71.91, 0.3)]
    assert B.pick_tempo(b5030, 72) == pytest.approx(71.93, abs=0.05)  # 1등의 절반(71.95) 이나 2등(71.91) — 같은 갈래
    assert B.pick_tempo(b5030, None) == pytest.approx(143.9)  # 힌트 없으면 1등
    assert B.pick_tempo([(100.0, 0.3)], 49) == pytest.approx(50.0)  # 절반은 된다
    assert B.pick_tempo([], 98) is None


# ── 마디 격자 · 컷 표 ───────────────────────────────────────────────
def test_bar_grid_anchors_on_the_first_bar_and_extends_both_ways() -> None:
    beats = [round(10 + i * 0.5, 3) for i in range(40)]  # 10초부터 120 BPM
    grid = mv.bar_grid(beats, first_bar_at=11.0, until=40.0)
    assert 11.0 in grid and all(abs(b - a - 2.0) < 1e-6 for a, b in zip(grid, grid[1:]))
    assert grid[0] < 2.0  # 박 없는 앞(반주)도 마디로 넓힘
    assert grid[-1] >= 40.0  # 잰 박 뒤(29.5초 이후)도 넓힘
    waltz = mv.bar_grid(beats, first_bar_at=10.0, beats_per_bar=3, until=20.0)
    assert abs(waltz[1] - waltz[0] - 1.5) < 1e-6


def test_cuts_end_two_frames_before_the_bar_and_fill_the_song() -> None:
    bars = [i * 2.0 for i in range(20)]
    seq = [{"shot": "I1", "until": 3.0}, {"shot": "P1", "bars": 2}, {"shot": mv.BLACK, "bars": 1},
           {"shot": "P2", "bars": 1}, {"shot": "O1", "until": "end"}]
    cuts = mv.plan_cuts(bars, seq, end=20.0)
    early = mv.EARLY_FRAMES / mv.FPS
    assert [c["shot"] for c in cuts] == ["I1", "P1", "BLACK", "P2", "O1"]
    assert cuts[1]["t1"] == pytest.approx(6.0 - early, abs=1e-3)  # 3초 뒤 첫 마디 4초 → 2마디째 6초
    assert cuts[2]["t1"] == pytest.approx(8.0 - early, abs=1e-3) and cuts[2]["file"] == mv.BLACK
    assert cuts[-1]["t1"] == 20.0
    filled = [{**c, "file": c["file"] or "x.mp4"} for c in cuts]
    assert mv.validate_cuts(filled)["errors"] == []


@pytest.mark.parametrize("seq, word", [
    ([{"shot": "A", "bars": 50}], "마디가"),
    ([{"shot": "A"}], "bars 나 until"),
    ([{"shot": "A", "until": 5}, {"shot": "B", "until": 4}], "앞이다"),
    ([{"bars": 1}], "shot 이 없다"),
    ([], "비었다"),
])
def test_a_bad_sequence_says_why(seq: list, word: str) -> None:
    with pytest.raises(mv.MvError, match=word):
        mv.plan_cuts([i * 2.0 for i in range(10)], seq, end=20.0)


def test_the_hand_made_49_cut_table_is_rebuilt_exactly() -> None:
    """11-25 손 컷 표의 앞부분(실제 드럼 박 · 순서표) — 같은 박 · 같은 표로 다시 짜면 같아야 한다."""
    beats = [14.257 + i * 0.4643 for i in range(60)]  # grid.json 앞 박과 같은 간격(129.2 BPM)
    bars = mv.bar_grid(beats, first_bar_at=beats[0], until=60.0)
    seq = [{"shot": "I1", "until": 4.9}, {"shot": "I2", "until": 9.8}, {"shot": "I3", "until": round(beats[0] - 2 / 24, 3)},
           {"shot": "P1", "bars": 2}, {"shot": "P2", "bars": 2}]
    cuts = mv.plan_cuts(bars, seq, end=60.0)
    assert cuts[2]["t1"] == pytest.approx(14.174, abs=1e-3)  # 손 컷 표 I3 끝
    assert cuts[3]["t1"] == pytest.approx(beats[8] - 2 / 24, abs=2e-3)  # P1 = 두 마디
    assert cuts[4]["t1"] == pytest.approx(beats[16] - 2 / 24, abs=2e-3)


# ── 도구(실제 ffmpeg) ──────────────────────────────────────────────
class _Config:
    def __init__(self, root: Path) -> None:
        self.data_dir = root / "data"
        self.documents_dir = root / "docs"
        self.output_dir = root / "outputs"
        self.genvideo_bin_dir = self.genvideo_models_dir = self.genvideo_ltx_dir = ""
        self.genvideo_gpu = self.genvideo_busy_cmd = ""


class _Packs:
    def is_enabled(self, pack_id: str) -> bool:
        return pack_id == "genvideo"


def _wav(path: Path, y: np.ndarray) -> Path:
    data = (np.clip(y, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(B.SR)
        w.writeframes(data.tobytes())
    return path


@pytest.mark.skipif(ffmpeg_exe() is None, reason="ffmpeg 없음")
def test_the_tool_plans_cuts_from_a_real_file(tmp_path: Path) -> None:
    y, _ = _clicks(120, dur=40, offset=1.0)
    song = _wav(tmp_path / "song.wav", y)
    tools = GenVideoTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    seq: list[dict[str, Any]] = [{"shot": "I1", "until": 3.0}, {"shot": "P1", "bars": 2}, {"shot": "P2", "bars": 2},
                                 {"shot": "O1", "until": "end"}]
    out = tools.mv_cut_plan({"song": str(song), "sequence": seq, "bpm_hint": 120, "first_bar_at": 1.0})
    assert out["ok"], out
    assert out["agrees_with_hint"] is True and out["beat_clear"] is True and out["bar_sec"] == pytest.approx(2.0, abs=0.03)
    assert [c["shot"] for c in out["cuts"]] == ["I1", "P1", "P2", "O1"] and out["errors"] == []
    assert out["cuts"][-1]["t1"] == pytest.approx(40.0, abs=0.05)
    wrong = tools.mv_cut_plan({"song": str(song), "sequence": seq, "bpm_hint": 87})  # 맞는 갈래가 없는 요청
    assert wrong["ok"] and wrong["agrees_with_hint"] is False
    bad = tools.mv_cut_plan({"song": str(song), "sequence": seq, "beats_per_bar": 5})
    assert bad["ok"] is False and "beats_per_bar" in bad["error"]
