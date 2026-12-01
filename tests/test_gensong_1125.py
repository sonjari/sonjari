"""노래 팩 — 요청 json · 굽기 판 · 길이 검사 · 귀 숫자 · 구간 다시 · 모델 폴더 묶기 (2026-11-25 · 설계 §3 · §7).

실물 확인(시험 밖 · 11-25): 제품 코드로 r6040 요청을 다시 구우니 대표가 고른 곡과 파일 지문까지 같았다(08d6e8a2) ·
빈 폴더에 푼 실행기 압축(acestep-vk-win-x64.zip)으로 20초 곡 11초.
"""
from __future__ import annotations

import json
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from alture_jarvis.gensong import runner as R
from alture_jarvis.gensong_tools import GenSongTools

REF = {"song": "I Don't Know You - The Rose", "sources": ["https://songbpm.com/@the-rose/i-dont-know-you"],
       "favorite_moment": "처음 반주 → 반주에 터지는 느낌"}
R6040 = {  # 11-25 대표가 고른 곡의 요청 칸(가사 줄임)
    "caption": "Emotive Korean male indie rock vocal, airy falsetto to raw powerful belt. Atmospheric indie rock, 98 BPM.",
    "lyrics": "[Intro - shimmering guitar arpeggio, slow swell]\n\n[Verse 1 - soft intimate]\n불 꺼진 창가에 기대어\n\n[End]",
    "duration": 160, "bpm": 98, "keyscale": "A major", "timesignature": 4, "language": "ko",
}


def test_request_matches_the_chosen_song_fields() -> None:
    req = R.make_request(**R6040, seed=604, model_name="acestep-v15-turbo-Q8_0.gguf")
    assert req["audio_codes"] == "" and req["inference_steps"] == 8 and req["guidance_scale"] == 1.0 and req["shift"] == 3.0
    assert req["timesignature"] == "4" and req["lm_seed"] == 604 and req["output_format"] == "wav16"
    assert "task_type" not in req


@pytest.mark.parametrize("change, word", [
    ({"caption": "rock"}, "너무 짧다"), ({"lyrics": " "}, "비었다"), ({"duration": 5}, "10~240"),
    ({"bpm": 300}, "40~220"), ({"timesignature": 5}, "timesignature"),
])
def test_bad_requests_say_why(change: dict, word: str) -> None:
    with pytest.raises(R.GenSongError, match=word):
        R.make_request(**{**R6040, **change}, seed=1, model_name="m.gguf")


def test_repaint_window_must_sit_inside_the_song() -> None:
    req = R.make_request(**R6040, seed=1, model_name="m.gguf", repaint=(110, 150))
    assert req["task_type"] == "repaint" and req["repainting_start"] == 110.0
    with pytest.raises(R.GenSongError, match="구간"):
        R.make_request(**R6040, seed=1, model_name="m.gguf", repaint=(150, 170))


def _wav(path: Path, seconds: float, *, quiet_until: float = 0.0, rate: int = 8000) -> Path:
    t = np.arange(int(seconds * rate)) / rate
    y = 0.5 * np.sin(2 * np.pi * 220 * t)
    y[t < quiet_until] *= 0.02
    data = (np.stack([y, y], axis=1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.tobytes())
    return path


def test_ear_numbers_find_the_quiet_intro_and_the_drop(tmp_path: Path) -> None:
    ear = R.ear_numbers(_wav(tmp_path / "a.wav", 30, quiet_until=14))
    assert ear["first_8s_mean_db"] < -25 and ear["first_loud_sec"] == 14 and ear["biggest_jump_sec"] == 14
    assert ear["loud_share"] == pytest.approx(16 / 30, abs=0.04)


def _models(root: Path, *, split: bool) -> list[Path]:
    for role, name in R.FILES.items():
        folder = root / (role if split else "one")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"w" * 10)
    return [root]


def _runner(tmp_path: Path, *, seconds: float = 160.0, fail: set[int] | None = None, split: bool = False,
            calls: list | None = None) -> R.SongRunner:
    bins = tmp_path / "bin"
    bins.mkdir()
    (bins / "ace-synth.exe").write_bytes(b"x")

    def run(cmd: list[str], **kw: Any) -> Any:
        if calls is not None:
            calls.append(cmd)
        req_path = Path(cmd[cmd.index("--request") + 1])
        seed = json.loads(req_path.read_text(encoding="utf-8"))["seed"]

        class Done:
            returncode = 1 if fail and seed in fail else 0
            stdout, stderr = "log", ""

        if not Done.returncode:
            _wav(req_path.with_name(req_path.stem + "0.wav"), seconds)
        return Done()

    return R.SongRunner(tmp_path / "out", [bins], _models(tmp_path / "models", split=split), run=run)


def _wait(runner: R.SongRunner, job_id: str) -> dict[str, Any]:
    for _ in range(300):
        found = runner.get(job_id)
        if found and found["state"] == "done":
            return found
        time.sleep(0.02)
    raise AssertionError("판이 안 끝났다")


def test_a_batch_bakes_each_seed_and_checks_the_length(tmp_path: Path) -> None:
    calls: list = []
    runner = _runner(tmp_path, fail={602}, calls=calls)
    reqs = [R.make_request(**R6040, seed=s, model_name="m.gguf") for s in (601, 602, 603)]
    done = _wait(runner, runner.submit(reqs))
    states = [(s["seed"], s["state"], s.get("length_ok")) for s in done["songs"]]
    assert states == [(601, "done", True), (602, "failed", None), (603, "done", True)]
    assert "ace_synth_failed" in done["songs"][1]["error"]
    assert all("--ref-audio" not in c for c in calls)  # 음색 참조(목소리 복제)는 안 쓴다
    assert "db_per_sec" not in done["songs"][0]["ear"]  # 후보가 여럿이면 요약만


def test_a_wrong_length_is_marked_not_hidden(tmp_path: Path) -> None:
    runner = _runner(tmp_path, seconds=120.0)
    done = _wait(runner, runner.submit([R.make_request(**R6040, seed=1, model_name="m.gguf")]))
    assert done["songs"][0]["length_ok"] is False and done["songs"][0]["seconds"] == 120.0


def test_split_model_folders_are_joined_by_hard_links(tmp_path: Path) -> None:
    calls: list = []
    runner = _runner(tmp_path, split=True, calls=calls)
    view = runner.models_dir()
    assert {p.name for p in view.iterdir()} == set(R.FILES.values())
    assert all((view / name).stat().st_nlink >= 2 for name in R.FILES.values())  # 복사가 아니라 같은 파일
    _wait(runner, runner.submit([R.make_request(**R6040, seed=1, model_name="m.gguf")]))
    assert calls[0][calls[0].index("--models") + 1] == str(view)


def test_not_ready_names_what_is_missing(tmp_path: Path) -> None:
    runner = R.SongRunner(tmp_path / "out", [tmp_path / "nobin"], [tmp_path / "nomodels"])
    state = runner.ready()
    assert state["ok"] is False and any("ace-synth" in p for p in state["problems"]) and any("모델 파일" in p for p in state["problems"])
    with pytest.raises(R.GenSongError, match="not_ready"):
        runner.submit([R.make_request(**R6040, seed=1, model_name="m.gguf")])


# ── 도구 ────────────────────────────────────────────────────────────
class _Config:
    def __init__(self, root: Path) -> None:
        self.data_dir = root / "data"
        self.documents_dir = root / "docs"
        self.output_dir = root / "outputs"


class _Packs:
    def __init__(self, on: bool = True) -> None:
        self.on = on

    def is_enabled(self, pack_id: str) -> bool:
        return self.on and pack_id == "gensong"


def test_tools_are_hidden_and_refused_when_the_pack_is_off(tmp_path: Path) -> None:
    off = GenSongTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs(False))
    assert off.active_ollama_tools == []
    with pytest.raises(PermissionError, match="pack_disabled"):
        off.gen_song_check({})
    on = GenSongTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    assert [t["function"]["name"] for t in on.active_ollama_tools] == ["gen_song_check", "gen_song_plan", "gen_song_batch",
                                                                      "gen_song_status", "gen_song_repaint"]


def test_batch_then_status_then_repaint_through_the_tools(tmp_path: Path) -> None:
    tools = GenSongTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    calls: list = []
    tools._runner = _runner(tmp_path, calls=calls)
    plan = tools.gen_song_plan({"reference": REF, "bpm": 98, "sections": [
        {"name": "Intro", "bars": 4, "sing": False, "mood": "shimmering guitar arpeggio, slow swell"},
        {"name": "Verse 1", "bars": 2, "mood": "soft intimate"}]})
    assert plan["ok"], plan
    song = {"plan_id": plan["plan_id"], "caption": R6040["caption"], "lyrics": "[Intro]\n\n[Verse 1]\n불 꺼진 창가에 기대어\n\n[End]"}
    bad = tools.gen_song_batch({**song, "seeds": [1, 1]})
    assert bad["ok"] is False and "겹치지" in bad["error"]
    out = tools.gen_song_batch({**song, "seeds": [604, 605], "title": "Stay"})
    assert out["ok"], out
    status = _wait(tools.runner, out["job_id"]) and tools.gen_song_status({"job_id": out["job_id"]})
    assert status["ok"] and "request" not in status["songs"][0] and status["songs"][0]["settings"]["bpm"] == 98
    again = tools.gen_song_repaint({"job_id": out["job_id"], "seed": 604, "start": 5, "end": 10})
    assert again["ok"], again
    _wait(tools.runner, again["job_id"])
    last = calls[-1]
    req = json.loads(Path(last[last.index("--request") + 1]).read_text(encoding="utf-8"))
    assert "--src-audio" in last and req["task_type"] == "repaint" and req["lm_seed"] == 604
    missing = tools.gen_song_repaint({"job_id": out["job_id"], "seed": 999, "start": 1, "end": 2})
    assert missing["ok"] is False and "999" in missing["error"]
