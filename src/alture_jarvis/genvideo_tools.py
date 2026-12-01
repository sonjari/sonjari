# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""영상 생성 팩 도구 — gen_video_check · prep · batch · status · finish (2026-11-16 · 설계 §10-4 · §10-12).

클로드가 콘티를 짜서 `gen_video_batch` 로 맡기면 job_id 가 바로 오고, 손자리 그래픽카드가 컷 × 후보 시안(FastWan · 빠른 풀기)을
차례로 굽는다. `gen_video_status` 는 영상 본문 대신 영수증(걸린 초 · 검사 숫자 · 장면 사진 판 · 고르기 판 · 못 한 것)을 준다.
클로드가 고른 후보만 `gen_video_finish` 로 본판(Wan 정식 풀기 · 또는 사용자가 직접 받아 둔 LTX — 소리 포함).

- 팩(`genvideo`)이 꺼져 있으면 목록에도 안 끼고 불러도 거절한다(3D 팩과 같은 결).
- 그림 · 바탕 경로는 파일 도구와 **같은 검사**(`LocalComputerTools._resolve`).
- 윈도우(CUDA)만 손이 있다(`tool_gateway._PLATFORM_ONLY`) — 맥 Metal 판 sd-cli 는 아직 안 쟀다.
- 「사람이 손자리를 쓰는 중이면 기다림」: 이 기기 손자리 상태(runtime 이 꽂음) + 설정 `JARVIS_GENVIDEO_BUSY_CMD`(다른 기기 확인 명령 —
  출력에 working 이 있으면 바쁨). 우리 PC 는 맥 `/health` 를 ssh 로 읽는 줄을 넣는다(run.sh 와 같은 줄).
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import JarvisConfig
from .genvideo import commands
from .genvideo.runner import GenVideoError, VideoRunner
from .genvideo.storyboard import ASPECTS, StoryboardError, parse
from .models import RiskLevel
from .pack_attach import ATTACH_INSTRUCTION, ResultAttach
from .tool_gateway import ToolGateway, ToolSpec

PACK_ID = "genvideo"
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

GEN_VIDEO_CHECK_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_video_check",
        "description": (
            "영상 굽기 전에 이 PC 로 되나 본다(1초 안 · 그래픽카드 안 씀). 엔진마다 준비(fastwan 시안 · wan 본판 · ltx 본판-선택) · "
            "카드 · 남은 램 · 지금 사람이 손자리를 쓰는 중인지(busy) · 잰 적 있는 컷당 시간(조건과 같이)을 돌려준다. "
            "ltx 가 준비 안 됐으면 problems 의 받는 법 · 라이선스 조건을 사람에게 그대로 전한다 — 손자리는 LTX 를 받아 주지 않는다."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

GEN_VIDEO_PREP_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_video_prep",
        "description": (
            "참조 사진(제품 · 캐릭터)을 첫 그림으로 손질한다(모델 없음 · 1초 안 · 원본은 그대로). 투명 PNG 는 그대로, 가장자리가 한 색인 사진은 "
            "그 바탕을 지우고, 단색이나 바탕 그림 위 가운데에 얹어 콘티 화면비 크기로 만든다. 가장자리가 복잡하면 못 지운다고 돌려준다(cutout: none). "
            "결과 first_image 를 콘티 컷의 first_image 에 넣는다. 로고 · 글자가 화면에 남아야 하면 생성 대신 code 컷이 낫다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "image_path": {"type": "string", "description": "참조 사진 절대 경로(png · jpg · webp)"},
                "aspect": {"type": "string", "enum": list(ASPECTS), "description": "화면비(기본 16:9 → 832×480)"},
                "background": {"type": "string", "description": "바탕: #rrggbb 색(기본 #1b1b1f) 또는 바탕 그림 절대 경로"},
                "scale": {"type": "number", "description": "물체 크기 — 화면 높이에 대한 비율 0.2~0.95(기본 0.62)"},
            },
            "required": ["image_path"],
        },
    },
}

GEN_VIDEO_BATCH_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_video_batch",
        "description": (
            "콘티로 컷 × 후보 시안을 굽는다(FastWan 3단계 · 빠른 풀기). 바로 job_id 를 돌려주고 뒤에서 돈다 — gen_video_status 로 받는다. "
            "잰 시간: 832×480 · 3초 컷 하나 약 30~60초(RTX 3060 12GB · n=4). 사람이 손자리를 쓰는 중이면 컷마다 기다렸다 굽는다. "
            "콘티 규칙: 컷은 2~5초 · 한 컷 한 동작 · 카메라는 한 가지 · 글자 · 로고 · 앱 화면은 kind code(굽지 않음) · "
            "모양이 바뀌는 연출 · 제품은 first_image 를 준다. 한 묶음 후보 합 16 이하."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "storyboard": {
                    "type": "object",
                    "description": (
                        "{title, aspect(16:9|9:16|1:1), cuts:[{id, kind(gen|code|3d), prompt(영어 권장), seconds(2~5), "
                        "candidates(1~4 · 기본 2), seed(선택), first_image(선택 · 절대 경로), "
                        "last_image(선택 · 절대 경로 · 끝 장면을 이 그림(실물 사진 등)으로 — LTX 본판에서만 쓴다), note}]}"
                    ),
                },
            },
            "required": ["storyboard"],
        },
    },
}

GEN_VIDEO_STATUS_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_video_status",
        "description": (
            "gen_video_batch · gen_video_finish 의 진행 · 영수증. running 이면 progress(컷 n/m · 단계 / 5 · 그리기 비율 · "
            "waiting_busy 면 사람이 쓰는 중이라 기다림)를 전하고 잠시 뒤 다시 부른다. done 이면 receipt 를 읽는다: "
            "files.pick_sheet(컷 × 후보 고르기 판 한 장)을 열어 보고, runs[].check(motion_mean · still_share · dark_share · jumps · 소리 dB)로 "
            "흠을 거른다 — still_share 1.0 은 정지 그림 · dark_share 높으면 너무 어둡다 · jumps 는 깨진 장면. 숫자는 영수증에서만 옮긴다."
        ),
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "gen_video_batch · finish 가 돌려준 job_id"}},
            "required": ["job_id"],
        },
    },
}

GEN_VIDEO_FINISH_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_video_finish",
        "description": (
            "기본은 고른 시안이 결과다 — 이 도구는 사람이 「더 좋게」를 원할 때만, 장면이 바뀔 수 있다고 말한 뒤 부른다(2026-11-16 대표 결정). "
            "끝난 시안 묶음에서 고른 후보만 본판으로 다시 굽는다(같은 프롬프트 · 씨앗 · 첫 그림). engine: wan(Apache · 정식 풀기 · "
            "소리 없음 · 컷당 약 370초 n=1 · 11-16 한 판은 시안과 다른 장면이 됐다 — drift 0.184) 또는 ltx(소리 포함 · 컷당 약 285~384초 n=4 · 사용자가 공식 저장소에서 직접 받아 둔 경우만). "
            "ltx 는 고른 시안의 첫 · 끝 프레임에 고정해 굽는다(anchor · 기본) — 고정이 없으면 다른 장면이 된다(11-16 n=3). "
            "콘티 컷에 last_image 를 줬으면 끝은 시안의 끝 프레임 대신 그 그림이다(ltx 만 · wan 으로 부르면 거절). "
            "영수증 runs[].drift.flag: kept(시안 장면 지킴) · drift(다른 장면 — 다시 굽거나 시안을 쓴다) · unclear(판을 본다). "
            "시안이 이미 충분하면 본판 없이 시안 파일을 그대로 써도 된다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "시안 묶음 job_id(gen_video_batch)"},
                "picks": {"type": "array", "items": {"type": "object"},
                          "description": "[{\"cut\": \"c1\", \"candidate\": 2}, …] — 1~8개"},
                "engine": {"type": "string", "enum": list(commands.FINAL_ENGINES), "description": "wan(기본) · ltx"},
                "anchor": {"type": "boolean", "description": (
                    "ltx 본판을 고른 시안의 첫 · 끝 프레임에 고정(기본 true). 11-16 실측: 고정 없으면 LTX 가 다른 장면을 그렸다(n=3) · "
                    "고정하면 시안 장면을 지켰다(n=2) — 대신 굽기 약 1.4배 · 화질 · 색감이 시안 쪽으로 끌린다")},
            },
            "required": ["job_id", "picks"],
        },
    },
}

_MV_CUTS_SCHEMA = {
    "type": "array", "items": {"type": "object"},
    "description": ("[{\"shot\": \"P1\", \"file\": \"고른 시안 mp4 절대 경로 또는 BLACK(검은 화면)\", \"t0\": 노래 시각 초, \"t1\": 초}, …] — "
                    "t0 · t1 은 귀가 잰 실제 박자 · 마디 경계(요청 BPM 으로 계산하지 말 것). 앞 컷 t1 = 다음 컷 t0(틈 · 겹침 금지) · "
                    "같은 장면 두 번 금지(BLACK 은 여러 번 됨)"),
}

MV_CUT_PLAN_TOOL = {
    "type": "function",
    "function": {
        "name": "mv_cut_plan",
        "description": (
            "뮤비 컷 표 짜기(모델 없음 · 한 곡 약 1초): 노래의 박을 직접 재서(numpy · librosa 와 같은 방식) 마디 격자를 만들고, "
            "당신이 쓴 장면 순서표(장면마다 마디 수)를 마디 경계 - 2장에 붙인다. 빠르기 갈래(절반 · 두 배)는 bpm_hint(노래 만들 때 요청한 BPM)로 "
            "고른다 — agrees_with_hint 가 false 면 후보(bpm_candidates)를 사람에게 보여 준다. loudness_db_per_half_sec(0.5초마다 세기)로 "
            "조용함 → 터짐 자리를 찾아 first_bar_at(마디 첫 박) · 장면 순서를 정한다. 편집 규칙: 반주 · 절 = 2마디 · 후렴 = 1~2마디 · "
            "움직이는 컷 2.5초 미만은 warnings · 같은 장면 두 번 금지. 결과 cuts 의 file 칸을 고른 시안으로 채워 mv_assemble 에 넘긴다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "song": {"type": "string", "description": "노래 파일 절대 경로(wav · mp3)"},
                "sequence": {"type": "array", "items": {"type": "object"}, "description": (
                    "[{\"shot\": \"I1\", \"until\": 4.9}, {\"shot\": \"P1\", \"bars\": 2}, {\"shot\": \"BLACK\", \"bars\": 1}, "
                    "{\"shot\": \"O1\", \"until\": \"end\"}] — 위에서부터 차례로 · bars = 마디 수 · until = 끝 초(반주 앞 박 없는 곳)")},
                "bpm_hint": {"type": "number", "description": "노래 만들 때 요청한 BPM — 빠르기 갈래만 고른다(박 위치는 잰다)"},
                "first_bar_at": {"type": "number", "description": "한 마디의 첫 박이 오는 초(예: 밴드가 터지는 자리) · 없으면 처음 잰 박"},
                "beats_per_bar": {"type": "integer", "description": "한 마디 박 수(기본 4 · 3/4 박자면 3)"},
                "end": {"type": "number", "description": "끝 초(기본 노래 길이)"},
            },
            "required": ["song", "sequence"],
        },
    },
}

MV_CAST_TOOL = {
    "type": "function",
    "function": {
        "name": "mv_cast",
        "description": (
            "뮤비 출연진 사진(그림 모델 klein 4B · 뒤에서 돈다 · mv_frames_status 로 받는다): 멤버마다 1024² 스튜디오 인물 사진을 씨앗 둘로 "
            "그려 얼굴이 하나인 판을 고르고, 다 고르면 2×2 단체 사진(group)을 붙인다. 결과 cast 를 그대로 mv_frames 의 cast 로 쓴다. "
            "desc 에 나이 · 성별 · 머리(색 · 꼴) · 옷을 적는다 — 멤버끼리 머리를 다르게(11-25 베이스 첫 후보 넷이 보컬과 같은 검은 앞머리라 "
            "헷갈렸다). 실존 연예인 이름 · 「닮게」는 쓰지 않는다(초상권). 「서로 다른 얼굴인가」는 숫자로 못 잰다 — 11-25 얼굴 대조 눈금이 "
            "같은 사람 0.57~0.75 · 다른 사람 0.34~0.65 로 겹쳤다 — 사진을 열어 사람이 본다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "members": {"type": "array", "items": {"type": "object"}, "description": (
                    "[{\"name\": \"bass\", \"role\": \"bassist\", \"desc\": \"a young Korean man in his mid twenties, light brown "
                    "wavy curly hair, bright smile, light grey hoodie\"}] — 6명까지")},
                "band": {"type": "string", "description": "어떤 무리인가(기본 an indie rock band)"},
                "seeds": {"type": "array", "items": {"type": "integer"}, "description": "기본 [7, 42]"},
            },
            "required": ["members"],
        },
    },
}

MV_FRAMES_TOOL = {
    "type": "function",
    "function": {
        "name": "mv_frames",
        "description": (
            "뮤비 장면 첫 그림(그림 모델 klein 4B · 뒤에서 돈다 · mv_frames_status 로 받는다): 장면마다 1664×960 으로 크게 그린다"
            "(832×480 으로 그리면 넓은 장면 얼굴이 뭉개졌다 · 영상 굽기가 줄여 넣는다). 씨앗을 차례로(기본 7 · 42 · 21) 그리고 "
            "얼굴 수가 people 과 맞는 판이 나오면 멈춘다(크게 그리면 사람 수가 틀어지는 일이 잦다). 장면 글의 {이름} 자리는 출연진 설명"
            "(머리 · 옷 · 성별)으로 바뀐다 — 단체 장면에서 머리 · 성별이 바뀌던 것을 막는다. wide=true 면 「앞사람 초점 · 뒤 흐림 · 역광 · "
            "관객은 실루엣」을 붙인다. **뒤에서 본 구도(seen from behind · back view …) + 단체 사진 참조는 막는다**(머리만 돌아감 · "
            "한 사람만 돌아섬 — 11-25 둘 다 겪음) — 뒷모습은 한 사람 사진만. 실루엣 · 뒷모습 · 관객이 큰 장면은 people 을 비운다"
            "(얼굴을 못 센다). 한 장 약 33초(3060 · n=1)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "cast": {"type": "object", "description": (
                    "{\"bass\": {\"image\": \"절대 경로\", \"role\": \"bassist\", \"desc\": \"light brown wavy curly hair, light grey hoodie\"}, "
                    "\"all4\": {\"image\": \"단체 사진\", \"kind\": \"group\", \"count\": 4}} — kind 기본 person")},
                "shots": {"type": "array", "items": {"type": "object"}, "description": (
                    "[{\"shot\": \"P8\", \"refs\": [\"all4\", \"hero\"], \"prompt\": \"Low angle wide shot … {hero} at front center …\", "
                    "\"people\": 4, \"wide\": true, \"seeds\": [7, 42, 21]}] — 참조 3장까지 · 한 판 그림 36장까지")},
                "aspect": {"type": "string", "enum": ["16:9", "9:16", "1:1"], "description": "기본 16:9(1664×960)"},
            },
            "required": ["cast", "shots"],
        },
    },
}

MV_FRAMES_STATUS_TOOL = {
    "type": "function",
    "function": {
        "name": "mv_frames_status",
        "description": (
            "mv_frames 판의 진행 · 결과. 장면마다 results(씨앗 · 그림 경로 · 얼굴 수) · chosen(고른 그림) · state(done · needs_person "
            "= 얼굴 수 맞는 판 없음 · unchecked = 얼굴을 못 셈). chosen 은 「사람 수가 맞다」일 뿐 「같은 사람이다」는 아니다 — 그림을 열어 "
            "얼굴 · 머리 · 옷을 보고, 맞으면 gen_video_batch 의 first_image 로 쓴다."
        ),
        "parameters": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
    },
}

MV_ASSEMBLE_TOOL = {
    "type": "function",
    "function": {
        "name": "mv_assemble",
        "description": (
            "뮤비 붙이기: 컷 표 + 고른 시안 + 노래 → 한 편(mp4 · 832×480 · 24장). 컷이 모자라면 끝 장면을 늘리고 넘치면 자른다 — "
            "경계를 마디에 정확히 맞추려고(누적 시각을 장 단위로 끊어 오차가 쌓이지 않는다). 빠진 장면 · 같은 장면 두 번 · 틈 · 겹침이 "
            "있으면 붙이지 않고 돌려보낸다. 붙인 뒤 mv_check 를 저절로 돌려 check 에 싣는다(경계마다 화면이 바뀌나 · 튐 · 길이 · 소리). "
            "새 파일만 만든다(덮어쓰지 않음). 158초 · 49컷에 약 1~2분."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "song": {"type": "string", "description": "노래 파일 절대 경로(wav · mp3)"},
                "cuts": _MV_CUTS_SCHEMA,
                "name": {"type": "string", "description": "결과 파일 이름(확장자 없이 · 기본 mv)"},
            },
            "required": ["song", "cuts"],
        },
    },
}

MV_CHECK_TOOL = {
    "type": "function",
    "function": {
        "name": "mv_check",
        "description": (
            "붙인 뮤비 점검(모델 없음 · 숫자만): 컷 경계마다 화면이 실제로 바뀌나(±1장) · 경계 밖 큰 튐(깨진 장면 · 밀린 경계) · "
            "검은 칸이 검은가 · 길이(±0.1초) · 소리 줄. 11-25 역검증: 한 컷을 0.5초 민 판에서 두 군데를 다 잡았다. "
            "얼굴 · 사람이 바뀌었는지는 못 본다 — 사람에게 보여 줄 때 그 칸은 「눈으로 볼 것」이라고 말한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "video": {"type": "string", "description": "점검할 mp4 절대 경로"},
                "cuts": _MV_CUTS_SCHEMA,
            },
            "required": ["video", "cuts"],
        },
    },
}

ALL_TOOLS = [GEN_VIDEO_CHECK_TOOL, GEN_VIDEO_PREP_TOOL, GEN_VIDEO_BATCH_TOOL, GEN_VIDEO_STATUS_TOOL, GEN_VIDEO_FINISH_TOOL,
             MV_CUT_PLAN_TOOL, MV_CAST_TOOL, MV_FRAMES_TOOL, MV_FRAMES_STATUS_TOOL, MV_ASSEMBLE_TOOL, MV_CHECK_TOOL]
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a", ".ogg"}


def genvideo_dirs(config: JarvisConfig) -> tuple[list[Path], list[Path], Path]:
    """(실행기 폴더들, 모델 폴더들, LTX 자리). 설정이 비면 팩이 받아 놓는 자리(`packs/genvideo/pack.json` 의 dir)."""
    data = Path(config.data_dir)
    root = Path(getattr(config, "pack_files_dir", "") or data)
    homes = [root] if root == data else [root, data]  # 「팩 파일 자리」 먼저 · 옛 자리도 본다(11-16)
    bins = [home / "tools" / PACK_ID / name for home in homes for name in ("sdcpp", "sdcpp-cudart")]
    if getattr(config, "genvideo_bin_dir", ""):
        bins = [Path(config.genvideo_bin_dir), *bins]
    models = [home / "models" / PACK_ID for home in homes]
    if getattr(config, "genvideo_models_dir", ""):
        models = [Path(config.genvideo_models_dir), *models]
    ltx = Path(getattr(config, "genvideo_ltx_dir", "") or root / "models" / PACK_ID / "ltx25")
    return bins, models, ltx


def command_probe(command: str, timeout: float = 15.0) -> Callable[[], str | None]:
    """설정 명령 한 줄 → 「working」 · 「idle」 · None(못 봄). 출력에 working 이 있으면 바쁨."""

    def probe() -> str | None:
        try:
            out = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout,  # 사람이 설정에 적은 줄
                                 creationflags=_NO_WINDOW, check=False, encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            return None
        text = (out.stdout or "").strip()
        if not text:
            return None
        # `/health` JSON 을 통째로 찍었으면 state 칸만 본다 — 다른 칸의 글(이유 · 메모)에 working 이 섞여도 바쁨으로 치지 않게.
        try:
            import json

            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            state = str(data.get("state") or "").lower()
            return None if not state else ("working" if state == "working" else "idle")
        return "working" if "working" in text.lower() else "idle"

    probe.label = "다른 기기 손자리"  # type: ignore[attr-defined]
    return probe


def video_finish_note(job_id: str, found: dict[str, Any], *, folder: str = "", lang: str = "ko") -> str:
    """영상 판이 뒤에서 끝났을 때 **그 대화에 붙이는 글** — 언어 모델 없이 영수증만으로(11-27 · 3D `finish_note` 와 같은 결).

    숫자 · 경로는 영수증에 있는 것만 옮긴다. 시안(batch)이면 다음 할 일(고르기 판 보고 고르기 → 본판)을 한 줄 붙인다.
    """
    receipt = found.get("receipt") or {}
    files = receipt.get("files") or {}
    measured = receipt.get("measured") or {}
    state = str(found.get("state") or "")
    kind = str(found.get("kind") or "")
    en = lang == "en"
    what = ("final cut" if kind == "finish" else "video drafts") if en else ("영상 본판" if kind == "finish" else "영상 시안")
    error = str(found.get("error") or "")
    if state != "done":
        if error == "cancelled":
            return f"The {what} job {job_id} was cancelled." if en else f"{what} 굽기(판 {job_id})를 취소했어요."
        return (f"The {what} job {job_id} did not finish: {error or '—'}" if en
                else f"{what} 굽기(판 {job_id})가 끝나지 못했어요 — {error or '—'}")
    sec = measured.get("sec")
    done, failed = measured.get("done"), measured.get("failed")
    clips = [str(c) for c in files.get("clips") or []]
    sheet = files.get("pick_sheet")
    lines: list[str] = []
    if en:
        lines.append(f"The {what} are ready (job {job_id}" + (f" · {sec:g} s" if isinstance(sec, (int, float)) else "") + ").")
        if isinstance(done, int):
            lines.append(f"- Clips made: {done}" + (f" · failed: {failed}" if failed else ""))
        if folder:
            lines.append(f"- Folder: `{folder}`")
        if sheet:
            lines.append(f"- Pick sheet: `{sheet}`")
        if kind != "finish" and clips:
            lines.append("Pick the candidates you like from the pick sheet, then ask for the final cut.")
        return "\n".join(lines)
    lines.append(f"{what} 굽기가 끝났어요" + (f" — {sec:g}초 걸림" if isinstance(sec, (int, float)) else "") + f"(판 {job_id}).")
    if isinstance(done, int):
        lines.append(f"- 만든 컷: {done}개" + (f" · 실패 {failed}개" if failed else ""))
    if folder:
        lines.append(f"- 폴더: `{folder}`")
    if sheet:
        lines.append(f"- 고르기 판: `{sheet}`")
    if kind != "finish" and clips:
        lines.append("고르기 판에서 마음에 드는 후보를 골라 말씀해 주시면 본판으로 굽습니다.")
    return "\n".join(lines)


class GenVideoTools:
    def __init__(self, config: JarvisConfig, resolve: Callable[[str], Path], packs: Any = None) -> None:
        self.config = config
        self._resolve = resolve
        self.packs = packs
        self._runner: VideoRunner | None = None
        self._frames: Any = None
        #: runtime 이 꽂는 이 기기 손자리 상태(「working」 · 「idle」).
        self.local_state: Callable[[], str | None] | None = None
        self.publish: Callable[[str, dict[str, Any]], Any] | None = None
        #: 손자리 판이 맡긴 시안 · 본판이 끝나면 그 대화에 영수증 글을 붙이는 문(11-27 · 3D 와 같은 결 · `pack_attach`).
        #: runtime 이 `attach.on_finished` 를 꽂는다.
        self.attach = ResultAttach()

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
            (GEN_VIDEO_CHECK_TOOL, RiskLevel.L0, self.gen_video_check),
            # 첫 그림: 영상 폴더 안 prep/ 새 파일(원본은 그대로).
            (GEN_VIDEO_PREP_TOOL, RiskLevel.L1, self.gen_video_prep),
            # 그래픽카드를 몇 분~몇십 분 쓰고 새 파일을 만든다(덮어쓰지 않는다).
            (GEN_VIDEO_BATCH_TOOL, RiskLevel.L1, self.gen_video_batch),
            (GEN_VIDEO_STATUS_TOOL, RiskLevel.L0, self.gen_video_status),
            (GEN_VIDEO_FINISH_TOOL, RiskLevel.L1, self.gen_video_finish),
            # 새 mp4 하나를 만든다(덮어쓰지 않음) · 점검은 읽기만.
            (MV_CUT_PLAN_TOOL, RiskLevel.L0, self.mv_cut_plan),
            # 그래픽카드로 새 그림 파일들(덮어쓰지 않음) · 상태는 읽기만.
            (MV_CAST_TOOL, RiskLevel.L1, self.mv_cast),
            (MV_FRAMES_TOOL, RiskLevel.L1, self.mv_frames),
            (MV_FRAMES_STATUS_TOOL, RiskLevel.L0, self.mv_frames_status),
            (MV_ASSEMBLE_TOOL, RiskLevel.L1, self.mv_assemble),
            (MV_CHECK_TOOL, RiskLevel.L0, self.mv_check),
        ):
            spec = tool["function"]
            gateway.register(ToolSpec(name=spec["name"], description=str(spec["description"]),
                                      parameters=dict(spec["parameters"]), risk_level=risk, handler=handler,
                                      # 맡긴 손자리 판 번호 — 끝나면 그 대화에 결과를 붙인다(`attach`). 굽기를 맡기는 둘만.
                                      needs_job_context=spec["name"] in {"gen_video_batch", "gen_video_finish"}))

    def _local_probe(self) -> str | None:
        getter = self.local_state
        return getter() if getter is not None else None

    @property
    def runner(self) -> VideoRunner:
        if self._runner is None:
            bins, models, ltx = genvideo_dirs(self.config)
            out = Path(getattr(self.config, "documents_dir", None) or self.config.output_dir) / "genvideo"
            local = self._local_probe
            local.__func__.label = "이 기기 손자리"  # type: ignore[attr-defined]
            probes: list[Callable[[], str | None]] = [local]
            extra = str(getattr(self.config, "genvideo_busy_cmd", "") or "").strip()
            if extra:
                probes.append(command_probe(extra))
            text_models = None
            try:
                from .gen3d.swap import LocalTextModels

                text_models = LocalTextModels()
            except Exception:  # noqa: BLE001
                text_models = None
            pin = getattr(self.config, "genvideo_gpu", "")
            self._runner = VideoRunner(out, bins, models, ltx, busy_probes=probes, text_models=text_models,
                                       gpu_pin=int(pin) if str(pin).strip().isdigit() else None)
            self._runner.on_change = self._emit
        return self._runner

    def _emit(self, job_id: str) -> None:
        if self._runner is None:
            return
        found = self._runner.get(job_id)
        self.attach.maybe_finished(job_id, found)
        publish = self.publish
        if publish is not None and found:
            publish("genvideo_stage", {k: v for k, v in found.items() if v is not None})

    def _handed(self, job_id: str, owner: str) -> bool:
        """맡긴 판의 주인을 적고, 결과가 저절로 붙는지 돌려준다. 적기 전에 벌써 끝난 판(바로 실패 등)도 한 번 넘긴다."""
        self.attach.own(job_id, owner)
        if not self.attach.attaches(job_id):
            return False
        self.attach.maybe_finished(job_id, self.runner.get(job_id))
        return True

    def shutdown(self) -> None:
        if self._runner is not None:
            self._runner.shutdown()

    def _require_enabled(self) -> None:
        if not self.enabled():
            raise PermissionError("pack_disabled: 영상 생성 팩이 꺼져 있다 — 설정 › 팩에서 「영상 생성 팩」을 켜야 쓸 수 있다고 사람에게 말해라.")

    def _image(self, raw: Any, what: str = "image_path") -> Path:
        text = str(raw or "").strip()
        if not text:
            raise ValueError(f"{what} 가 비었다")
        path = self._resolve(text)
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXT:
            raise ValueError(f"그림 파일이 아니다({', '.join(sorted(IMAGE_EXT))}) — {path.name}")
        return path

    # ── 도구 ────────────────────────────────────────────────────────────
    def gen_video_check(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        return {"ok": True, **self.runner.check()}

    def gen_video_prep(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .genvideo.firstframe import make_first_frame

        self._require_enabled()
        image = self._image(arguments.get("image_path"))
        aspect = str(arguments.get("aspect") or "16:9")
        if aspect not in ASPECTS:
            raise ValueError(f"aspect 는 {list(ASPECTS)} 가운데 하나")
        background = str(arguments.get("background") or "").strip() or None
        if background and not background.lstrip("#").isalnum():
            self._image(background, "background")  # 바탕 그림도 같은 경로 검사
        prep_dir = self.runner.out_root / "prep"
        index = 1
        while (prep_dir / f"{image.stem[:40]}_first_{index}.png").exists():
            index += 1
        out = prep_dir / f"{image.stem[:40]}_first_{index}.png"
        made = make_first_frame(image, out, size=ASPECTS[aspect], background=background,
                                scale=float(arguments.get("scale") or 0.62), resolve=self._resolve)
        return {"ok": True, **made}

    def gen_video_batch(self, arguments: dict[str, Any]) -> dict[str, Any]:
        owner = str(arguments.pop("__job_id", "") or "").strip()
        self._require_enabled()
        try:
            board = parse(arguments.get("storyboard"), resolve=self._resolve)
            job_id = self.runner.submit_batch(board)
        except (StoryboardError, GenVideoError) as exc:
            return {"ok": False, "error": str(exc)}
        out = {"ok": True, "job_id": job_id, "runs": board["runs"], "notes": board["notes"],
               "skipped_cuts": [c["id"] for c in board["cuts"] if c["kind"] != "gen"],
               "instruction": "뒤에서 돈다. gen_video_status(job_id) 로 진행 · 영수증을 받아라 — 3초 컷 하나 보통 30~60초(12GB 카드 실측)."}
        if self._handed(job_id, owner):
            out.update(result_attaches=True, instruction=ATTACH_INSTRUCTION + " 영상 무대에서 진행이 보인다.")
        return out

    def gen_video_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        job_id = str(arguments.get("job_id") or "").strip()
        found = self.runner.get(job_id)
        if found is None:
            return {"ok": False, "error": f"not_found: {job_id}"}
        out = {"ok": True, **found}
        receipt = found.get("receipt") or {}
        if receipt.get("files"):
            out["folder"] = str(self.runner.out_root / job_id)
        if found.get("state") in {"queued", "running"} and self.attach.attaches(job_id):
            out["result_attaches"] = True
        return out

    def gen_video_finish(self, arguments: dict[str, Any]) -> dict[str, Any]:
        owner = str(arguments.pop("__job_id", "") or "").strip()
        self._require_enabled()
        picks = arguments.get("picks") or []
        if isinstance(picks, dict):
            picks = [picks]
        try:
            job_id = self.runner.submit_finish(str(arguments.get("job_id") or "").strip(), list(picks),
                                               engine=str(arguments.get("engine") or "wan"),
                                               anchor=arguments.get("anchor") is not False)
        except GenVideoError as exc:
            return {"ok": False, "error": str(exc)}
        out = {"ok": True, "job_id": job_id,
               "instruction": "뒤에서 돈다. gen_video_status(job_id) 로 받아라 — 본판은 컷당 5~6분 걸린다(12GB 카드 실측)."}
        if self._handed(job_id, owner):
            out.update(result_attaches=True, instruction=ATTACH_INSTRUCTION + " 영상 무대에서 진행이 보인다.")
        return out

    # ── 뮤비 모드(11-25 · 설계 §7) ─────────────────────────────────────────
    def _media(self, raw: Any, exts: set[str], what: str) -> Path:
        text = str(raw or "").strip()
        if not text:
            raise ValueError(f"{what} 가 비었다")
        path = self._resolve(text)
        if not path.is_file() or path.suffix.lower() not in exts:
            raise ValueError(f"{what} 파일이 아니다({', '.join(sorted(exts))}) — {path.name}")
        return path

    def _mv_cuts(self, raw: Any) -> list[dict[str, Any]]:
        from .genvideo import mv

        if not isinstance(raw, list) or not raw:
            raise ValueError("cuts 가 비었다")
        cuts = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValueError(f"cuts[{index}] 가 객체가 아니다")
            file = str(item.get("file") or "").strip()
            if file and file != mv.BLACK:
                file = str(self._media(file, VIDEO_EXT, f"cuts[{index}].file"))
            cuts.append({"shot": str(item.get("shot") or ""), "file": file, "t0": item.get("t0"), "t1": item.get("t1")})
        return cuts

    def _ffmpeg(self) -> str:
        from .video_read.scan import ffmpeg_exe

        exe = ffmpeg_exe()
        if not exe:
            raise ValueError("ffmpeg 가 없다 — 붙이기 · 점검을 못 한다")
        return exe

    @property
    def frames_jobs(self) -> Any:
        if self._frames is None:
            from .genimage_tools import make_image_runner
            from .genvideo.frames import FramesJobs

            text_models = None
            try:
                from .gen3d.swap import LocalTextModels

                text_models = LocalTextModels()
            except Exception:  # noqa: BLE001
                text_models = None
            # 그림 도구와 같은 판정 · 같은 러너 만들기(11-26 밤 · 자리 판정을 한 곳으로).
            images = make_image_runner(self.config, self.runner.out_root / "mv_frames" / "img", text_models=text_models)

            def detector() -> Path | None:
                folder = getattr(self.config, "face_model_dir", None)
                path = Path(folder) / "face_detection_yunet_2023mar.onnx" if folder else None
                return path if path is not None and path.is_file() else None

            self._frames = FramesJobs(self.runner.out_root / "mv_frames", images.generate, detector)
        return self._frames

    def mv_frames(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .genvideo import frames as fr

        self._require_enabled()
        try:
            raw_cast = arguments.get("cast")
            if not isinstance(raw_cast, dict) or not raw_cast:
                raise ValueError("cast 가 비었다")
            cast: dict[str, dict[str, Any]] = {}
            for name, item in raw_cast.items():
                if not isinstance(item, dict):
                    raise ValueError(f"cast.{name} 가 객체가 아니다")
                kind = str(item.get("kind") or "person")
                if kind not in ("person", "group", "thing"):
                    raise ValueError(f"cast.{name}.kind 는 person · group · thing")
                cast[str(name)] = {**item, "kind": kind, "image": str(self._image(item.get("image"), f"cast.{name}.image"))}
            aspect = str(arguments.get("aspect") or "16:9")
            shots = arguments.get("shots")
            found = fr.validate_spec(cast, shots if isinstance(shots, list) else [], aspect=aspect)
            if found["errors"]:
                return {"ok": False, "error": " · ".join(found["errors"]), "errors": found["errors"]}
            job_id = self.frames_jobs.submit(found["jobs"], cast, aspect)
        except PermissionError:
            raise
        except (ValueError, TypeError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "job_id": job_id, "shots": len(found["jobs"]), "images_max": found["images"],
                "size": list(fr.FRAME_SIZES[aspect]),
                "instruction": f"뒤에서 돈다. mv_frames_status(job_id) 로 받아라 — 한 장 약 33초 · 최대 {found['images']}장."}

    def mv_cast(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .genvideo import frames as fr

        self._require_enabled()
        members = arguments.get("members")
        seeds = arguments.get("seeds")
        found = fr.cast_shots(members if isinstance(members, list) else [], band=str(arguments.get("band") or "an indie rock band"),
                              seeds=[int(s) for s in seeds] if isinstance(seeds, list) and seeds else None)
        if found["errors"]:
            return {"ok": False, "error": " · ".join(found["errors"]), "errors": found["errors"]}
        job_id = self.frames_jobs.submit(found["jobs"], {}, "1:1", kind="cast", finish=fr.finish_cast)
        return {"ok": True, "job_id": job_id, "members": len(found["jobs"]),
                "instruction": "뒤에서 돈다. mv_frames_status(job_id) 로 받아라 — 끝나면 cast(멤버마다 사진 · group 단체 사진)를 mv_frames 에 그대로 넘긴다."}

    def mv_frames_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        found = self.frames_jobs.get(str(arguments.get("job_id") or "").strip())
        if found is None:
            return {"ok": False, "error": "not_found"}
        for shot in found.get("shots", []):
            shot.pop("prompt", None)  # 길다 — 준 글(prompt_given)만 돌려준다
        return {"ok": True, **found}

    def mv_cut_plan(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .genvideo import beats as beat_mod
        from .genvideo import mv

        self._require_enabled()
        try:
            song = self._media(arguments.get("song"), AUDIO_EXT, "song")
            hint = arguments.get("bpm_hint")
            hint = float(hint) if hint not in (None, "", 0) else None
            found = beat_mod.analyse(song, self._ffmpeg(), bpm_hint=hint)
            end = float(arguments.get("end") or found["duration_sec"])
            first = arguments.get("first_bar_at")
            per_bar = int(arguments.get("beats_per_bar") or 4)
            if per_bar not in (2, 3, 4, 6):
                raise ValueError("beats_per_bar 는 2 · 3 · 4 · 6")
            grid = mv.bar_grid(found["beats"], first_bar_at=float(first) if first not in (None, "") else None,
                               beats_per_bar=per_bar, until=end)
            sequence = arguments.get("sequence")
            if not isinstance(sequence, list):
                raise ValueError("sequence 는 목록")
            cuts = mv.plan_cuts(grid, sequence, start=0.0, end=end)
            check = mv.validate_cuts([{**c, "file": c["file"] or "(고를 시안)"} for c in cuts])
        except PermissionError:
            raise
        except (ValueError, TypeError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        shots = [c["shot"] for c in cuts if c["shot"] != mv.BLACK]
        return {"ok": True, "cuts": cuts, "shots": len(set(shots)), "errors": check["errors"], "warnings": check["warnings"],
                "bpm": found["bpm"], "bpm_candidates": found["bpm_candidates"], "bpm_hint": hint,
                "agrees_with_hint": found["agrees_with_hint"], "beat_strength": found["beat_strength"],
                "beat_clear": found["beat_clear"],
                "bars": len(grid), "bar_sec": round(float(grid[1] - grid[0]), 3) if len(grid) > 1 else None,
                "duration_sec": found["duration_sec"], "loudness_db_per_half_sec": found["loudness_db_per_half_sec"],
                "instruction": ("beat_clear 가 false 면 박이 뚜렷하지 않은 노래다 — 사람에게 말하고 컷 길이를 초(until)로 적는 편이 낫다. "
                                "박 위치는 librosa 와 맞춰 본 것(노래 10곡 · 같은 갈래 6곡 F 0.78~0.85)이지 정답이 아니다 — 붙인 뒤 사람이 "
                                "박에 맞는지 본다. cuts 의 file 을 고른 시안으로 채워 mv_assemble 에 넘긴다.")}

    def mv_assemble(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .genvideo import mv

        self._require_enabled()
        try:
            song = self._media(arguments.get("song"), AUDIO_EXT, "song")
            cuts = self._mv_cuts(arguments.get("cuts"))
            # 표의 흠을 ffmpeg 찾기보다 먼저 본다 — ffmpeg 가 없는 PC 에서도 고칠 것은 표라고 알려 준다(12-02 공개 CI)
            found = mv.validate_cuts(cuts)
            if found["errors"]:
                return {"ok": False, "error": "컷 표에 흠: " + " · ".join(found["errors"])}
            exe = self._ffmpeg()
            stem = "".join(ch for ch in str(arguments.get("name") or "mv") if ch.isalnum() or ch in "-_")[:40] or "mv"
            folder = self.runner.out_root / "mv"
            index = 1
            while (folder / f"{stem}_{index}.mp4").exists():
                index += 1
            out = folder / f"{stem}_{index}.mp4"
            made = mv.assemble(cuts, song, out, exe=exe, song_offset=float(cuts[0]["t0"]))
            check = mv.check_video(out, cuts, end=float(cuts[-1]["t1"]), exe=exe)
        except PermissionError:
            raise  # 경로 검사 거절은 다른 도구처럼 그대로 올린다(PermissionError 는 OSError 의 한 종류)
        except (ValueError, TypeError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **made, "check": check,
                "instruction": "check.problems 가 비었어도 얼굴 · 사람 바뀜은 숫자로 못 본다 — 사람에게 보여 주고 고친 장면을 다시 붙인다."}

    def mv_check(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .genvideo import mv

        self._require_enabled()
        try:
            video = self._media(arguments.get("video"), VIDEO_EXT, "video")
            cuts = self._mv_cuts(arguments.get("cuts"))
            found = mv.validate_cuts(cuts)
            if found["errors"]:
                return {"ok": False, "error": "컷 표에 흠: " + " · ".join(found["errors"])}
            return {"ok": True, **mv.check_video(video, cuts, end=float(cuts[-1]["t1"]), exe=self._ffmpeg())}
        except PermissionError:
            raise  # 경로 검사 거절은 다른 도구처럼 그대로 올린다(PermissionError 는 OSError 의 한 종류)
        except (ValueError, TypeError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
