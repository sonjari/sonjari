# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gensong pack)
"""노래 팩 도구 — gen_song_check · batch · status · repaint (2026-11-25 · 설계 `docs/설계_노래팩_뮤비모드_2026-11-25.ko.md` §7).

나눔(대표 11-25 확정): 가사 · 스타일 글 = 클로드 · 굽기 · 재기 = 손자리 · 고르기 = 사람.
- 팩(`gensong`)이 꺼져 있으면 목록에도 안 끼고 불러도 거절한다(영상 팩과 같은 결).
- 윈도우(Vulkan 판 실행기)만 쟀다 — 맥은 아직(`tool_gateway._PLATFORM_ONLY`).
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import JarvisConfig
from .gensong.plan import PlanError, check_lyrics, make_plan
from .gensong.runner import DURATION_MAX, DURATION_MIN, MAX_SEEDS, GenSongError, SongRunner, make_request
from .models import RiskLevel
from .pack_attach import ATTACH_INSTRUCTION, ResultAttach
from .tool_gateway import ToolGateway, ToolSpec

PACK_ID = "gensong"
AUDIO_EXT = {".wav", ".mp3", ".flac"}

_SONG_FIELDS = {
    "caption": {"type": "string", "description": (
        "스타일 글(영어) — 목소리 먼저 → 장르 · 악기 → 만듦새(11-25 규칙 · 같은 뜻 낱말 겹치지 않기). 실존 가수 · 밴드 이름 금지. "
        "예: Emotive Korean male indie rock vocal, airy falsetto to raw belt. Atmospheric indie rock, shimmering clean guitar "
        "arpeggio intro, explosive full band drop, 98 BPM. Spacious modern rock mix.")},
    "lyrics": {"type": "string", "description": (
        "가사(우리가 쓰거나 사용자가 쓴 것만 · 남의 가사 금지). 구간 표시마다 부르는 결: [Intro - shimmering guitar, slow swell] · "
        "[Verse 1 - soft intimate] · [Chorus - explosive full band] · 끝에 [End] · 표시 안에 괄호 설명 넣지 않기")},
    "duration": {"type": "number", "description": "길이 초(10~240) — 가사 모델을 건너뛰어 요청 길이 그대로 나온다"},
    "bpm": {"type": "integer", "description": "빠르기 — 레퍼런스 곡의 공개 정보 · 대표 말에서. 나중에 mv_cut_plan 의 bpm_hint 로 같이 쓴다"},
    "keyscale": {"type": "string", "description": "조성(예: A major · Eb major)"},
    "timesignature": {"type": "integer", "description": "박자표 분자(4 · 3 …) — 기본 4"},
    "language": {"type": "string", "description": "부르는 말(ko · en …) — 기본 ko"},
}

GEN_SONG_CHECK_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_song_check",
        "description": "노래 굽기 전에 이 PC 로 되나 본다(1초 안): 실행기 · 모델 파일 셋 · 쓸 카드. 잰 시간: 160초 곡 한 곡 약 16~20초(RTX 3060 · Vulkan · n 다수).",
        "parameters": {"type": "object", "properties": {}},
    },
}

GEN_SONG_BATCH_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_song_batch",
        "description": (
            "노래 후보 굽기(ACE-Step 1.5 turbo · 가사 모델 건너뛰고 바로 합성 · 뒤에서 돈다 · gen_song_status 로 받는다). **gen_song_plan 의 "
            "plan_id 가 있어야 굽는다** — 길이 · 빠르기 · 박자는 설계도에서 오고, 가사가 설계도(구간 순서 · 줄 수 · 한 줄 글자 수)와 안 맞으면 "
            "어디가 틀렸는지 돌려주고 굽지 않는다. 같은 가사 · 스타일 글로 씨앗만 바꿔 seeds 곡(기본 8). 멜로디 · 가사 · 목소리는 따라 하지 "
            "않고 결만. 같은 씨앗 + 설정이면 같은 곡이 다시 나온다(파일 지문까지 · 11-25 확인)."
        ),
        "parameters": {
            "type": "object",
            "properties": {"plan_id": {"type": "string", "description": "gen_song_plan 이 돌려준 설계도 번호"},
                           "caption": _SONG_FIELDS["caption"], "lyrics": {"type": "string", "description": (
                               "가사 — 설계도의 lyrics_skeleton 칸 그대로(구간 표시 · 줄 수 · 한 줄 글자 수). 우리가 쓰거나 사용자가 쓴 것만")},
                           "keyscale": _SONG_FIELDS["keyscale"], "language": _SONG_FIELDS["language"],
                           "seeds": {"type": "array", "items": {"type": "integer"}, "description": f"씨앗들(기본 8개 · {MAX_SEEDS}개까지)"},
                           "title": {"type": "string", "description": "곡 이름(기록용)"},
                           "override_reason": {"type": "string", "description": (
                               "가사 검사가 틀렸다고 해도 그대로 구울 까닭(사람이 그렇게 하자고 한 경우만) — 판 기록에 남는다")}},
            "required": ["plan_id", "caption", "lyrics"],
        },
    },
}

GEN_SONG_STATUS_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_song_status",
        "description": (
            "gen_song_batch · gen_song_repaint 의 진행 · 결과. songs[] 마다 file(wav) · seconds · length_ok · ear(first_8s_mean_db 첫 8초 세기 · "
            "first_loud_sec 처음 크게 · biggest_jump_sec/db 가장 큰 뛰어오름 · loud_share 큰 소리 비율). **귀 숫자로 곡을 버리지 않는다** — "
            "보여 주는 순서일 뿐(11-25 대표가 좋아한 곡을 귀는 3순위로 매겼다). 목소리가 실제로 있는지 · 발음 · 멜로디는 사람이 듣는다."
        ),
        "parameters": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
    },
}

GEN_SONG_REPAINT_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_song_repaint",
        "description": (
            "고른 곡의 한 구간만 다시 그린다(「1분 50초부터 이상해」). 같은 요청(가사 · 스타일 · 씨앗)에 구간만 바꿔 seeds 개. 11-25 실측: 구간 밖은 "
            "원본과 상관 1.0 · 구간 안만 새로 그려짐(이음매 소리는 사람이 듣는다)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "원래 곡이 있는 판(gen_song_batch 의 job_id)"},
                "seed": {"type": "integer", "description": "고른 곡의 씨앗"},
                "start": {"type": "number", "description": "다시 그릴 구간 시작 초"},
                "end": {"type": "number", "description": "끝 초"},
                "seeds": {"type": "array", "items": {"type": "integer"}, "description": "다시 그릴 씨앗들(기본 2개)"},
            },
            "required": ["job_id", "seed", "start", "end"],
        },
    },
}

GEN_SONG_PLAN_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_song_plan",
        "description": (
            "곡 설계도(굽기 전 필수 · 11-25 밤 대표 「레퍼런스 정보를 바탕으로 가사를 짜야 · 목소리 들어오는 타이밍까지」). 순서: "
            "① 레퍼런스 곡 공개 정보를 손자리 조사(sonjari_task)로 찾고 원문과 대조 ② 사람에게 「그 곡에서 좋아하는 순간 한마디」를 묻는다 "
            "③ 이 도구에 구간마다 마디 수를 넣으면 시작 · 끝 초 · 목소리 들어올 시각(vocal_in_s) · 곡 길이 · 구간마다 줄 수 · 한 줄 글자 수 범위 · "
            "가사 빈칸 틀(lyrics_skeleton)을 돌려준다 ④ 그 틀의 칸 수에 맞춰 가사를 쓰고 gen_song_batch(plan_id) 로 굽는다. "
            "좋아하는 순간은 구간으로 옮긴다(「처음 반주」 → 반주 구간 마디 수 · 결). 계산만 · 1초 안."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reference": {"type": "object", "description": (
                    "{song: 「곡 - 가수」, sources: [공개 정보 원문 주소 · 손자리 조사를 대조한 것], favorite_moment: 사람이 말한 한마디, "
                    "facts: {bpm · key · structure …}} — 레퍼런스가 정말 없으면 {none: true, reason: 까닭}")},
                "bpm": {"type": "integer", "description": "빠르기(원문에서 · 절반/두 배 표기도 같이 보고 사람 느낌으로 고른다)"},
                "timesignature": {"type": "integer", "description": "박자표 분자 — 기본 4"},
                "sections": {"type": "array", "items": {"type": "object"}, "description": (
                    "차례대로 [{name: 「Intro」 · 「Verse 1」 · 「Chorus 1」 …(겹치지 않게), bars: 마디 수, sing: 부르나(반주만이면 false), "
                    "mood: 영어 결 몇 낱말}] — 레퍼런스 짜임(원문)에서 마디 수를 가져온다")},
            },
            "required": ["reference", "bpm", "sections"],
        },
    },
}

ALL_TOOLS = [GEN_SONG_CHECK_TOOL, GEN_SONG_PLAN_TOOL, GEN_SONG_BATCH_TOOL, GEN_SONG_STATUS_TOOL, GEN_SONG_REPAINT_TOOL]


def gensong_dirs(config: JarvisConfig) -> tuple[list[Path], list[Path]]:
    """(실행기 폴더들, 모델 폴더들). 팩이 받아 놓는 자리 먼저 · 설정(환경 변수)이 있으면 그 앞에."""
    data = Path(config.data_dir)
    root = Path(getattr(config, "pack_files_dir", "") or data)
    homes = list(dict.fromkeys([root, data]))
    bins = [home / "tools" / PACK_ID / "acestep" for home in homes]
    models = [home / "models" / PACK_ID for home in homes]
    extra_bin = str(getattr(config, "gensong_bin_dir", "") or "").strip()
    extra_models = str(getattr(config, "gensong_models_dir", "") or "").strip()
    if extra_bin:
        bins = [Path(extra_bin), *bins]
    if extra_models:
        models = [Path(extra_models), *models]
    return bins, models


def song_finish_note(job_id: str, found: dict[str, Any], *, lang: str = "ko") -> str:
    """노래 판이 뒤에서 끝났을 때 **그 대화에 붙이는 글** — 언어 모델 없이 판 기록(job.json)만으로(11-27 · 3D `finish_note` 와 같은 결).

    곡마다 씨앗 · 파일 · 길이가 맞는지 · 실패 까닭을 옮긴다. 고르기는 사람이 듣고 한다(설계 §7 나눔).
    """
    songs = [s for s in found.get("songs") or [] if isinstance(s, dict)]
    made = [s for s in songs if s.get("state") == "done" and s.get("file")]
    failed = [s for s in songs if s.get("state") == "failed"]
    sec = found.get("sec")
    repaint = str(found.get("kind") or "") == "repaint"
    lines: list[str] = []
    if lang == "en":
        what = "section redo" if repaint else "songs"
        lines.append(f"The {what} are ready (job {job_id}" + (f" · {sec:g} s" if isinstance(sec, (int, float)) else "")
                     + f") — {len(made)} of {len(songs)} made.")
        for song in made:
            length = song.get("seconds")
            lines.append(f"- seed {song.get('seed')}: `{song.get('file')}`"
                         + (f" · {length:g} s" if isinstance(length, (int, float)) else "")
                         + ("" if song.get("length_ok") is not False else " · length off"))
        for song in failed:
            lines.append(f"- seed {song.get('seed')}: failed — {str(song.get('error') or '—')[:160]}")
        if made:
            lines.append("Listen and tell me which one you like.")
        return "\n".join(lines)
    what = "구간 다시 굽기" if repaint else "노래 굽기"
    lines.append(f"{what}가 끝났어요" + (f" — {sec:g}초 걸림" if isinstance(sec, (int, float)) else "")
                 + f"(판 {job_id}) — {len(songs)}곡 중 {len(made)}곡 나옴.")
    for song in made:
        length = song.get("seconds")
        lines.append(f"- 씨앗 {song.get('seed')}: `{song.get('file')}`"
                     + (f" · {length:g}초" if isinstance(length, (int, float)) else "")
                     + ("" if song.get("length_ok") is not False else " · 길이가 설계와 다름"))
    for song in failed:
        lines.append(f"- 씨앗 {song.get('seed')}: 실패 — {str(song.get('error') or '—')[:160]}")
    if made:
        lines.append("들어 보시고 마음에 드는 곡을 말씀해 주세요.")
    return "\n".join(lines)


class GenSongTools:
    def __init__(self, config: JarvisConfig, resolve: Callable[[str], Path], packs: Any = None) -> None:
        self.config = config
        self._resolve = resolve
        self.packs = packs
        self._runner: SongRunner | None = None
        #: 손자리 판이 맡긴 곡 굽기가 끝나면 그 대화에 영수증 글을 붙이는 문(11-27 · 3D · 영상과 같은 결 · `pack_attach`).
        #: 노래 판은 「done」 하나로 끝난다(씨앗마다 실패는 곡 칸에 남는다). runtime 이 `attach.on_finished` 를 꽂는다.
        self.attach = ResultAttach(done_states=frozenset({"done"}))

    @property
    def ollama_tools(self) -> list[dict[str, Any]]:
        return list(ALL_TOOLS)

    def enabled(self) -> bool:
        return self.packs is not None and self.packs.is_enabled(PACK_ID)

    @property
    def active_ollama_tools(self) -> list[dict[str, Any]]:
        return self.ollama_tools if self.enabled() else []

    def register(self, gateway: ToolGateway) -> None:
        for tool, risk, handler in (
            (GEN_SONG_CHECK_TOOL, RiskLevel.L0, self.gen_song_check),
            # 계산 + 설계도 json 한 장(내 문서 아래 · 덮어쓰지 않음).
            (GEN_SONG_PLAN_TOOL, RiskLevel.L0, self.gen_song_plan),
            # 그래픽카드로 새 wav 파일들(덮어쓰지 않음).
            (GEN_SONG_BATCH_TOOL, RiskLevel.L1, self.gen_song_batch),
            (GEN_SONG_STATUS_TOOL, RiskLevel.L0, self.gen_song_status),
            (GEN_SONG_REPAINT_TOOL, RiskLevel.L1, self.gen_song_repaint),
        ):
            spec = tool["function"]
            gateway.register(ToolSpec(name=spec["name"], description=str(spec["description"]),
                                      parameters=dict(spec["parameters"]), risk_level=risk, handler=handler,
                                      # 맡긴 손자리 판 번호 — 끝나면 그 대화에 결과를 붙인다(`attach`). 굽기를 맡기는 둘만.
                                      needs_job_context=spec["name"] in {"gen_song_batch", "gen_song_repaint"}))

    @property
    def runner(self) -> SongRunner:
        if self._runner is None:
            bins, models = gensong_dirs(self.config)
            out = Path(getattr(self.config, "documents_dir", None) or self.config.output_dir) / "gensong"
            self._runner = SongRunner(out, bins, models, device=str(getattr(self.config, "gensong_device", "") or ""))
            self._runner.on_finished = self._song_done
        return self._runner

    def _song_done(self, job_id: str) -> None:
        if self._runner is not None:
            self.attach.maybe_finished(job_id, self._runner.get(job_id))

    def _handed(self, job_id: str, owner: str) -> bool:
        """맡긴 판의 주인을 적고, 결과가 저절로 붙는지 돌려준다. 적기 전에 벌써 끝난 판도 한 번 넘긴다."""
        self.attach.own(job_id, owner)
        if not self.attach.attaches(job_id):
            return False
        self._song_done(job_id)
        return True

    def shutdown(self) -> None:  # 굽는 중인 곡은 실행기 시간 제한으로 끝난다 — 따로 죽이지 않는다
        return None

    def _require_enabled(self) -> None:
        if not self.enabled():
            raise PermissionError("pack_disabled: 노래 팩이 꺼져 있다 — 설정 › 팩에서 「노래 팩」을 켜야 쓸 수 있다고 사람에게 말해라.")

    # ── 도구 ────────────────────────────────────────────────────────────
    def gen_song_check(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        return {"ok": True, **self.runner.ready(),
                "measured": "160초 곡 한 곡 16~20초(RTX 3060 12GB · Vulkan · turbo Q8 · 11-25) — 다른 카드는 안 잼"}

    def _plans_dir(self) -> Path:
        return self.runner.out_root / "plans"

    def _load_plan(self, plan_id: str) -> dict[str, Any]:
        plan_id = str(plan_id or "").strip()
        if not re.fullmatch(r"sp_[0-9a-f]{10}", plan_id):
            raise GenSongError("plan_required: gen_song_plan 으로 곡 설계도를 먼저 만든다(레퍼런스 공개 정보 · 좋아하는 순간 → 구간 마디 수)")
        path = self._plans_dir() / f"{plan_id}.json"
        if not path.is_file():
            raise GenSongError(f"plan_not_found: {plan_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def gen_song_plan(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        try:
            plan = make_plan(bpm=int(arguments.get("bpm") or 0), timesignature=int(arguments.get("timesignature") or 4),
                             sections=list(arguments.get("sections") or []), reference=dict(arguments.get("reference") or {}))
            if not DURATION_MIN <= plan["duration"] <= DURATION_MAX:
                raise PlanError(f"곡 길이 {plan['duration']}초 — {DURATION_MIN}~{DURATION_MAX}초 안이어야 한다(마디를 줄이거나 구간을 뺀다)")
        except (PlanError, ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}
        body = json.dumps(plan, ensure_ascii=False, sort_keys=True)
        plan_id = "sp_" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:10]
        folder = self._plans_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{plan_id}.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": True, "plan_id": plan_id, **{k: plan[k] for k in ("bpm", "timesignature", "bar_sec", "duration", "vocal_in_s",
                                                                           "sections", "lyrics_skeleton")},
                "instruction": ("사람에게 설계도 표(구간 · 초 · 목소리 들어올 시각)를 먼저 보여 준다. 그다음 lyrics_skeleton 의 칸 수 · 글자 수에 맞춰 "
                                "가사를 쓰고(괄호 줄은 가사로 바꾼다) gen_song_batch(plan_id=…) 로 굽는다.")}

    def gen_song_batch(self, arguments: dict[str, Any]) -> dict[str, Any]:
        owner = str(arguments.pop("__job_id", "") or "").strip()
        self._require_enabled()
        try:
            plan = self._load_plan(str(arguments.get("plan_id") or ""))
            lyrics = str(arguments.get("lyrics") or "")
            check = check_lyrics(plan, lyrics)
            override = str(arguments.get("override_reason") or "").strip()
            if not check["ok"] and not override:
                return {"ok": False, "error": "lyrics_off_plan: 가사가 설계도와 안 맞는다 — 고쳐서 다시 부른다",
                        "problems": check["problems"], "lyrics_skeleton": plan["lyrics_skeleton"]}
            seeds = [int(s) for s in (arguments.get("seeds") or range(601, 609))]
            if not seeds or len(seeds) > MAX_SEEDS or len(set(seeds)) != len(seeds):
                raise GenSongError(f"seeds 는 겹치지 않게 1~{MAX_SEEDS}개")
            model = Path(self.runner.ready()["files"].get("dit") or "acestep-v15-turbo-Q8_0.gguf").name
            requests = [make_request(caption=arguments.get("caption"), lyrics=lyrics, duration=float(plan["duration"]),
                                     bpm=int(plan["bpm"]), keyscale=str(arguments.get("keyscale") or plan["reference"].get("facts", {}).get("key") or ""),
                                     timesignature=int(plan["timesignature"]), language=str(arguments.get("language") or "ko"),
                                     seed=s, model_name=model) for s in seeds]
            summary = {"plan_id": arguments.get("plan_id"), "vocal_in_s": plan["vocal_in_s"],
                       "sections": [{k: s[k] for k in ("name", "start_s", "end_s", "sing")} for s in plan["sections"]],
                       "reference": plan["reference"].get("song") or "없음", "lyrics_check": check,
                       **({"override_reason": override} if override and not check["ok"] else {})}
            job_id = self.runner.submit(requests, title=str(arguments.get("title") or ""), plan=summary)
        except (GenSongError, ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}
        out = {"ok": True, "job_id": job_id, "songs": len(seeds), "duration": plan["duration"], "vocal_in_s": plan["vocal_in_s"],
               "instruction": f"뒤에서 돈다. gen_song_status(job_id) 로 받아라 — 한 곡 약 16~20초(3060) · {len(seeds)}곡."}
        if self._handed(job_id, owner):
            out.update(result_attaches=True, instruction=ATTACH_INSTRUCTION)
        return out

    def gen_song_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        found = self.runner.get(str(arguments.get("job_id") or "").strip())
        if found is None:
            return {"ok": False, "error": "not_found"}
        for song in found.get("songs", []):
            request = song.pop("request", {}) or {}
            song["settings"] = {k: request.get(k) for k in ("duration", "bpm", "keyscale", "timesignature", "vocal_language",
                                                           "task_type", "repainting_start", "repainting_end")
                                if request.get(k) not in (None, "")}
        out = {"ok": True, **found}
        if found.get("state") == "running" and self.attach.attaches(str(found.get("job_id") or "")):
            out["result_attaches"] = True
        return out

    def gen_song_repaint(self, arguments: dict[str, Any]) -> dict[str, Any]:
        owner = str(arguments.pop("__job_id", "") or "").strip()
        self._require_enabled()
        try:
            base = self.runner.get(str(arguments.get("job_id") or "").strip())
            if base is None:
                raise GenSongError("not_found: 원래 곡의 판이 없다")
            seed = int(arguments.get("seed"))
            song = next((s for s in base["songs"] if int(s["seed"]) == seed and s.get("file")), None)
            if song is None:
                raise GenSongError(f"그 판에 씨앗 {seed} 로 다 구운 곡이 없다")
            original = song["request"]
            seeds = [int(s) for s in (arguments.get("seeds") or [seed + 1000, seed + 2000])][:4]
            start, end = float(arguments.get("start")), float(arguments.get("end"))
            requests = []
            for s in seeds:
                req = make_request(caption=original["caption"], lyrics=original["lyrics"], duration=original["duration"],
                                   bpm=original["bpm"], keyscale=original.get("keyscale", ""),
                                   timesignature=int(original.get("timesignature") or 4), language=original.get("vocal_language", "ko"),
                                   seed=s, model_name=original["synth_model"], repaint=(start, end))
                req["lm_seed"] = original.get("lm_seed", seed)
                requests.append(req)
            job_id = self.runner.submit(requests, kind="repaint", src_audio=Path(song["file"]),
                                        title=f"{base.get('title') or ''} 구간 {start:g}~{end:g}초 다시")
        except (GenSongError, ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}
        out = {"ok": True, "job_id": job_id, "songs": len(requests),
               "instruction": "뒤에서 돈다. gen_song_status(job_id) 로 받아라 — 구간 밖은 원곡 그대로여야 한다(이음매는 사람이 듣는다)."}
        if self._handed(job_id, owner):
            out.update(result_attaches=True, instruction=ATTACH_INSTRUCTION + " 구간 밖은 원곡 그대로여야 한다(이음매는 사람이 듣는다).")
        return out
