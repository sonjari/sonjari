# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gensong pack)
"""곡 설계도(2026-11-25 밤 · 대표 「레퍼런스 정보를 바탕으로 가사를 짜야 · 목소리 들어오는 타이밍까지」).

순서: 레퍼런스 공개 정보(손자리 조사 · 원문 대조) → **설계도**(구간마다 마디 → 초 → 목소리 들어올 시각 →
줄 수 · 한 줄 글자 수) → 그 칸에 맞춰 가사 → 굽기. 계산은 답이 하나라 코드로 한다(안내문으로 두지 않는다 · 사고 R).
모델 없음 · 순수 함수.
"""
from __future__ import annotations

import re
from typing import Any

MAX_BARS = 64
TAIL_SEC = 4.0  # 마지막 구간 뒤 여유(끝이 잘리지 않게 · 조사: 10~15초 버퍼 권함 → 끝 [Outro] 마디와 합쳐 씀)
TAG_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
HANGUL_RE = re.compile(r"[가-힣]")
LATIN_WORD_RE = re.compile(r"[A-Za-z']+")
VOWEL_GROUP_RE = re.compile(r"[aeiouy]+", re.I)


class PlanError(ValueError):
    pass


def _base_name(tag: str) -> str:
    """「Verse 1 - soft intimate, 8 bars」 · 「Outro, 4 bars」 → 「verse 1」 · 「outro」."""
    return " ".join(tag.split(" - ", 1)[0].split(",", 1)[0].lower().split())


def line_bars(bar_sec: float) -> int:
    """한 줄이 몇 마디를 차지하나 — 빠른 곡(마디 2.5초 미만)은 2마디에 한 줄, 느린 곡은 1마디에 한 줄."""
    return 2 if bar_sec < 2.5 else 1


def syllable_range(beats_per_line: int, bpm: int) -> tuple[int, int]:
    """한 줄 글자(음절) 수 범위. 조사(r/LocalLLaMA 프롬프트 요령): 한 줄 6~10음절이 자연스럽다.
    박 수로 늘리고 줄이되, 빠른 곡은 한 박에 덜 넣는다."""
    per_beat = (0.7, 1.3) if bpm >= 120 else (0.9, 1.6)
    lo = max(4, round(beats_per_line * per_beat[0]))
    hi = max(lo + 2, round(beats_per_line * per_beat[1]))
    return lo, hi


def count_syllables(line: str) -> int:
    """한글 글자 수 + 영어 낱말의 모음 덩어리 수(대략)."""
    n = len(HANGUL_RE.findall(line))
    for word in LATIN_WORD_RE.findall(line):
        n += max(1, len(VOWEL_GROUP_RE.findall(word)))
    return n


def make_plan(*, bpm: int, timesignature: int, sections: list[dict[str, Any]], reference: dict[str, Any]) -> dict[str, Any]:
    ref = dict(reference or {})
    if ref.get("none"):
        if len(str(ref.get("reason") or "").strip()) < 4:
            raise PlanError("reference.none 이면 reason(왜 레퍼런스가 없는지)을 적는다")
    else:
        missing = [k for k in ("song", "favorite_moment") if not str(ref.get(k) or "").strip()]
        if missing or not ref.get("sources"):
            raise PlanError("reference 에 song(곡 · 가수) · sources(공개 정보 원문 주소 · 손자리 조사를 원문과 대조한 것) · "
                            "favorite_moment(사람이 그 곡에서 좋아하는 순간 한마디)가 있어야 한다. 없으면 사람에게 먼저 묻는다. "
                            f"빠진 것: {', '.join(missing) or 'sources'}")
    bpm, ts = int(bpm), int(timesignature or 4)
    if not 40 <= bpm <= 220:
        raise PlanError("bpm 은 40~220")
    if ts not in (2, 3, 4, 6):
        raise PlanError("timesignature 는 2 · 3 · 4 · 6")
    if not sections:
        raise PlanError("sections 가 비었다")
    bar_sec = 60.0 / bpm * ts
    per_line = line_bars(bar_sec)
    out, t, vocal_in, names = [], 0.0, None, []
    for i, s in enumerate(sections):
        name = " ".join(str(s.get("name") or "").split())
        bars = int(s.get("bars") or 0)
        if not name or "[" in name or "]" in name:
            raise PlanError(f"sections[{i}].name 이 비었거나 [ ] 가 들어 있다")
        if not 1 <= bars <= MAX_BARS:
            raise PlanError(f"sections[{i}].bars 는 1~{MAX_BARS}")
        base = _base_name(name)
        if base in names:
            raise PlanError(f"구간 이름 「{name}」이 겹친다 — Chorus 1 · Chorus 2 처럼 번호를 붙인다")
        names.append(base)
        sing = bool(s.get("sing", True))
        mood = " ".join(str(s.get("mood") or "").replace("(", " ").replace(")", " ").split())
        row: dict[str, Any] = {"name": name, "bars": bars, "sing": sing, "start_s": round(t, 2),
                               "end_s": round(t + bars * bar_sec, 2), "tag": f"[{name}{' - ' + mood if mood else ''}, {bars} bars]"}
        if sing:
            lines = max(1, bars // per_line)
            lo, hi = syllable_range(per_line * ts, bpm)
            row.update(lines=lines, syllables_per_line=[lo, hi])
            if vocal_in is None:
                vocal_in = row["start_s"]
        out.append(row)
        t += bars * bar_sec
    duration = round(t + TAIL_SEC, 1)
    if vocal_in is None:
        raise PlanError("부르는 구간(sing: true)이 하나도 없다 — 반주만이면 노래 팩 대신 [Instrumental] 한 줄로")
    skeleton = []
    for row in out:
        skeleton.append(row["tag"])
        if row["sing"]:
            lo, hi = row["syllables_per_line"]
            skeleton += [f"(한 줄 {lo}~{hi}자)"] * row["lines"]
        skeleton.append("")
    skeleton.append("[End]")
    return {"bpm": bpm, "timesignature": ts, "bar_sec": round(bar_sec, 3), "line_bars": per_line,
            "sections": out, "vocal_in_s": vocal_in, "duration": duration, "reference": ref,
            "lyrics_skeleton": "\n".join(skeleton)}


def parse_lyrics(lyrics: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for raw in str(lyrics or "").splitlines():
        m = TAG_RE.match(raw)
        if m:
            blocks.append({"tag": m.group(1).strip(), "lines": []})
        elif raw.strip() and blocks:
            blocks[-1]["lines"].append(raw.strip())
    return blocks


def check_lyrics(plan: dict[str, Any], lyrics: str) -> dict[str, Any]:
    """가사가 설계도와 맞나 — 구간 순서 · 줄 수(±1) · 한 줄 글자 수. 틀린 곳을 말로 돌려준다."""
    blocks = [b for b in parse_lyrics(lyrics) if _base_name(b["tag"]) != "end"]
    problems: list[str] = []
    want = [_base_name(s["name"]) for s in plan["sections"]]
    got = [_base_name(b["tag"]) for b in blocks]
    if got != want:
        problems.append(f"구간 순서가 설계도와 다르다 — 설계도 {want} · 가사 {got}")
    for sec, block in zip(plan["sections"], blocks):
        if _base_name(block["tag"]) != _base_name(sec["name"]):
            continue
        if not sec["sing"]:
            if block["lines"]:
                problems.append(f"[{sec['name']}] 은 반주 구간인데 가사가 {len(block['lines'])}줄 있다")
            continue
        if abs(len(block["lines"]) - sec["lines"]) > 1:
            problems.append(f"[{sec['name']}] 줄 수 {len(block['lines'])} — 설계도 {sec['lines']}줄({sec['bars']}마디)")
        lo, hi = sec["syllables_per_line"]
        for line in block["lines"]:
            n = count_syllables(line)
            if not lo - 1 <= n <= hi + 1:
                problems.append(f"[{sec['name']}] 「{line}」 {n}자 — 한 줄 {lo}~{hi}자")
    return {"ok": not problems, "problems": problems[:20]}
