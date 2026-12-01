"""곡 설계도 — 마디 → 초 · 목소리 들어올 시각 · 줄 수 · 글자 수 · 가사 검사 · 굽기 막기 (2026-11-25 밤 · 대표
「레퍼런스 정보를 바탕으로 가사를 짜야 · 목소리 들어오는 타이밍까지」).

정답 표본: 「미녀와 야수」(더로즈) 공개 정보 — SongBPM 원문 146 BPM · 4/4 · 코드 사이트 원문 전주 8마디(F Bb Dm C ×2).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from alture_jarvis.gensong import plan as P
from alture_jarvis.gensong_tools import GenSongTools

REF = {"song": "미녀와 야수 - The Rose", "sources": ["https://songbpm.com/@the-rose/beauty-and-the-beast-Swp7GkoZKo"],
       "favorite_moment": "처음 반주가 기가 막힘", "facts": {"key": "F major"}}
SECTIONS = [
    {"name": "Intro", "bars": 8, "sing": False, "mood": "bright guitar riff"},
    {"name": "Verse 1", "bars": 8, "mood": "warm longing"},
    {"name": "Chorus 1", "bars": 8, "mood": "soaring full band"},
    {"name": "Outro", "bars": 4, "sing": False},
]
GOOD = """[Intro - bright guitar riff, 8 bars]

[Verse 1 - warm longing, 8 bars]
새벽 네 시의 정류장
첫차는 아직 오지 않아
입김만 하얗게 흩어져
너의 이름을 불러 봐

[Chorus 1 - soaring full band, 8 bars]
기다릴게 끝까지 여기
불빛이 다 꺼진다 해도
여기 서 있을게 너를
너는 그냥 와 줘 Stay

[Outro, 4 bars]

[End]"""


def _plan() -> dict:
    return P.make_plan(bpm=146, timesignature=4, sections=SECTIONS, reference=REF)


def test_eight_bar_intro_at_146_puts_the_voice_at_13_seconds() -> None:
    plan = _plan()
    assert plan["bar_sec"] == pytest.approx(60 / 146 * 4, abs=1e-3)
    assert plan["vocal_in_s"] == pytest.approx(13.15, abs=0.01)  # 8마디 × 1.644초
    assert [s["start_s"] for s in plan["sections"]] == pytest.approx([0, 13.15, 26.3, 39.45], abs=0.01)
    assert plan["duration"] == pytest.approx(28 * 60 / 146 * 4 + P.TAIL_SEC, abs=0.1)
    verse = plan["sections"][1]
    assert verse["lines"] == 4 and verse["syllables_per_line"] == [6, 10]  # 빠른 곡: 2마디에 한 줄 · 조사 6~10음절


def test_slow_song_gets_a_line_per_bar_and_more_syllables() -> None:
    slow = P.make_plan(bpm=73, timesignature=4, sections=[{"name": "Verse 1", "bars": 4}], reference=REF)
    assert slow["line_bars"] == 1 and slow["sections"][0]["lines"] == 4 and slow["sections"][0]["syllables_per_line"] == [4, 6]
    assert slow["vocal_in_s"] == 0.0


@pytest.mark.parametrize("ref, word", [
    ({}, "favorite_moment"),
    ({**REF, "sources": []}, "sources"),
    ({"none": True}, "reason"),
])
def test_reference_is_required_unless_explicitly_none(ref: dict, word: str) -> None:
    with pytest.raises(P.PlanError, match=word):
        P.make_plan(bpm=146, timesignature=4, sections=SECTIONS, reference=ref)
    ok = P.make_plan(bpm=146, timesignature=4, sections=SECTIONS, reference={"none": True, "reason": "사람이 레퍼런스 없이 가자고 함"})
    assert ok["reference"]["none"] is True


@pytest.mark.parametrize("sections, word", [
    ([{"name": "Intro", "bars": 8, "sing": False}], "부르는 구간"),
    ([{"name": "Verse", "bars": 0}], "bars"),
    ([{"name": "Chorus", "bars": 4}, {"name": "chorus", "bars": 4}], "겹친다"),
    ([{"name": "[Verse]", "bars": 4}], "name"),
])
def test_bad_sections_say_why(sections: list, word: str) -> None:
    with pytest.raises(P.PlanError, match=word):
        P.make_plan(bpm=146, timesignature=4, sections=sections, reference=REF)


def test_lyrics_that_follow_the_plan_pass() -> None:
    assert P.check_lyrics(_plan(), GOOD) == {"ok": True, "problems": []}


@pytest.mark.parametrize("change, word", [
    (lambda g: g.replace("[Verse 1 - warm longing, 8 bars]", "[Chorus 1 - x]").replace("[Chorus 1 - soaring full band, 8 bars]", "[Verse 1 - y]"), "순서"),
    (lambda g: g.replace("너의 이름을 불러 봐\n", ""), None),  # 한 줄 빠짐(±1)은 통과
    (lambda g: g.replace("입김만 하얗게 흩어져\n너의 이름을 불러 봐\n", ""), "줄 수"),
    (lambda g: g.replace("새벽 네 시의 정류장", "새벽 네 시의 정류장에서 나는 오늘도 혼자서 너를 기다리고 있어"), "자 —"),
    (lambda g: g.replace("[Intro - bright guitar riff, 8 bars]\n", "[Intro - bright guitar riff, 8 bars]\n라라라 라라라 라라\n"), "반주 구간"),
    (lambda g: g.replace("새벽 네 시의 정류장", "(한 줄 6~10자)"), "자 —"),  # 틀을 안 채운 줄
])
def test_lyrics_off_the_plan_are_caught(change, word) -> None:
    out = P.check_lyrics(_plan(), change(GOOD))
    if word is None:
        assert out["ok"], out
    else:
        assert not out["ok"] and any(word in p for p in out["problems"]), out


def test_skeleton_has_one_slot_per_planned_line() -> None:
    sk = _plan()["lyrics_skeleton"]
    assert sk.count("(한 줄 6~10자)") == 8 and sk.startswith("[Intro - bright guitar riff, 8 bars]") and sk.endswith("[End]")
    assert not P.check_lyrics(_plan(), sk)["ok"]  # 빈 틀 그대로는 못 굽는다


def test_syllable_count_reads_korean_and_english() -> None:
    assert P.count_syllables("너는 그냥 와 줘 Stay with me") == 6 + 3


# ── 도구: 설계도 없이는 안 굽는다 ─────────────────────────────────
class _Config:
    def __init__(self, root: Path) -> None:
        self.data_dir = root / "data"
        self.documents_dir = root / "docs"
        self.output_dir = root / "outputs"


class _Packs:
    def is_enabled(self, pack_id: str) -> bool:
        return pack_id == "gensong"


class _Runner:
    def __init__(self, root: Path) -> None:
        self.out_root = root
        self.submitted: list = []

    def ready(self) -> dict:
        return {"ok": True, "files": {"dit": "acestep-v15-turbo-Q8_0.gguf"}}

    def submit(self, requests, *, title="", plan=None, **kw):
        self.submitted.append((requests, plan))
        return "gs_test"


def _tools(tmp_path: Path) -> GenSongTools:
    tools = GenSongTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    tools._runner = _Runner(tmp_path / "gensong")
    return tools


CAPTION = "Emotive Korean male rock vocal, bright clean guitar riff intro, 146 BPM. Wide live band mix."


def test_batch_without_a_plan_is_refused(tmp_path: Path) -> None:
    tools = _tools(tmp_path)
    out = tools.gen_song_batch({"caption": CAPTION, "lyrics": GOOD, "duration": 60, "bpm": 146})
    assert out["ok"] is False and "plan_required" in out["error"] and tools.runner.submitted == []
    out = tools.gen_song_batch({"plan_id": "sp_0000000000", "caption": CAPTION, "lyrics": GOOD})
    assert out["ok"] is False and "plan_not_found" in out["error"]


def test_plan_then_batch_takes_length_tempo_and_key_from_the_plan(tmp_path: Path) -> None:
    tools = _tools(tmp_path)
    plan = tools.gen_song_plan({"reference": REF, "bpm": 146, "sections": SECTIONS})
    assert plan["ok"] and plan["plan_id"].startswith("sp_") and plan["vocal_in_s"] == pytest.approx(13.15, abs=0.01)
    saved = json.loads((tmp_path / "gensong" / "plans" / f"{plan['plan_id']}.json").read_text(encoding="utf-8"))
    assert saved["reference"]["favorite_moment"] == "처음 반주가 기가 막힘"
    out = tools.gen_song_batch({"plan_id": plan["plan_id"], "caption": CAPTION, "lyrics": GOOD, "seeds": [801, 802]})
    assert out["ok"], out
    requests, summary = tools.runner.submitted[0]
    assert [r["duration"] for r in requests] == [plan["duration"]] * 2 and requests[0]["bpm"] == 146
    assert requests[0]["keyscale"] == "F major" and requests[0]["timesignature"] == "4"
    assert summary["vocal_in_s"] == plan["vocal_in_s"] and summary["lyrics_check"]["ok"] and "override_reason" not in summary


def test_off_plan_lyrics_are_refused_unless_a_person_overrides(tmp_path: Path) -> None:
    tools = _tools(tmp_path)
    plan = tools.gen_song_plan({"reference": REF, "bpm": 146, "sections": SECTIONS})
    bad = GOOD.replace("입김만 하얗게 흩어져\n너의 이름을 불러 봐\n", "")
    out = tools.gen_song_batch({"plan_id": plan["plan_id"], "caption": CAPTION, "lyrics": bad})
    assert out["ok"] is False and "lyrics_off_plan" in out["error"] and out["problems"] and tools.runner.submitted == []
    out = tools.gen_song_batch({"plan_id": plan["plan_id"], "caption": CAPTION, "lyrics": bad, "override_reason": "대표가 짧은 절로 가자고 함"})
    assert out["ok"] and tools.runner.submitted[0][1]["override_reason"] == "대표가 짧은 절로 가자고 함"


def test_plan_too_long_for_the_runner_is_refused(tmp_path: Path) -> None:
    out = _tools(tmp_path).gen_song_plan({"reference": REF, "bpm": 60, "sections": [{"name": "Verse 1", "bars": 64}]})
    assert out["ok"] is False and "10~240" in out["error"]
