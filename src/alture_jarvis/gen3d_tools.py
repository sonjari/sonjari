# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""3D 생성 팩 도구 — `gen_3d` · `gen_3d_status` (2026-11-14 · 설계 docs/설계_생성팩_3D영상_2026-11-14.ko.md §3-1).

클로드가 지휘하고 손자리 그래픽카드가 근육이다: 클로드가 3D 친화 그림(물체 하나 · 빈 배경 · 부드러운 명암)을 이 PC 에 두고
`gen_3d` 로 맡기면 job_id 가 바로 오고, `gen_3d_status` 로 단계 · 영수증을 받는다. 큰 파일은 경로로만, 미리보기는 작은 webp.

- 팩(`gen3d`)이 꺼져 있으면 모델 목록에도 안 끼고 불러도 거절한다(영상 팩과 같은 결).
- 그림 경로는 파일 도구와 **같은 검사**(`LocalComputerTools._resolve`) — 허용 밖 · 비밀 자리는 똑같이 막힌다.
- 윈도우(CUDA) · 맥(Metal · 2026-11-14)에서 손이 있다(`tool_gateway._PLATFORM_ONLY`). 맥 실행기는 배포처가 없어 직접 빌드해 넣는다 —
  없으면 `gen_3d` 는 「not_ready: 이 맥용 실행기가 없다」로 거절한다(`Gen3DRunner.ready`).
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .blender_host import install as _blender_install
from .config import JarvisConfig
from .gen3d import eyes
from .gen3d.char import tools as char_tools
from .gen3d.print_plan import ORIENTATIONS
from .gen3d.runner import (
    DEFAULT_SIZE_MM,
    DETAILS,
    EXPORTS,
    Gen3DError,
    Gen3DRunner,
    models_ready,
)
from .models import RiskLevel
from .tool_gateway import ToolGateway, ToolSpec

PACK_ID = "gen3d"
#: 플랫폼마다 실행기 자리(`packs/gen3d/pack.json` 의 binary `dir` 과 같아야 한다 — 시험이 맞춰 본다).
BIN_DIRS = {"win32": "trellis-cpp", "darwin": "trellis-cpp-metal"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

#: 단계 번호(1~7) → 사람이 알아듣는 이름. **화면 3D 무대(`ui/src/workspace/gen3dState.ts` GEN3D_STEP_NAMES)와 같은 줄**이다 —
#: 시험(`test_gen3d_handoff_1126`)이 두 줄을 대 본다. 11-26 맥 실물: 상태 도구는 실행기 로그 이름(「preprocess … BiRefNet」)만 주고
#: 무대는 번호로 「큰 모양」을 보여 줘, 답과 무대가 다른 말을 할 틈이 있었다. 이제 둘 다 번호 하나에서 이름을 고른다.
STAGE_LABELS = ("배경 지우기", "그림 읽기", "큰 모양", "모양 다듬기", "겉면 뽑기", "색 · 재질", "정리 · 저장")
#: gen_3d `intent` — 입체(인형 · 피규어) · 평면 판(스탠드 · 키링 · 받침대). 11-26 대표: 판 모양은 늘 결함이 아니다.
INTENTS = ("figure", "flat")


def stage_label(index: Any) -> str:
    try:
        number = int(index)
    except (TypeError, ValueError):
        return ""
    return STAGE_LABELS[number - 1] if 1 <= number <= len(STAGE_LABELS) else ""


def made_by_genimage(image: Path) -> dict[str, Any] | None:
    """이 그림이 손자리 그림 모델(`gen_image`)이 그린 것이면 그 영수증(`receipt.json` · purpose · prompt_given) — 아니면 None.

    그림 폴더에 그림 모델이 남긴 영수증이 있고 그 영수증의 `image` 가 이 파일일 때만 믿는다(같은 폴더의 다른 그림 · 사람이 옮겨 둔 그림은 아니다).
    """
    import json

    receipt = image.parent / "receipt.json"
    try:
        data = json.loads(receipt.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("image"):
        return None
    try:
        same = Path(str(data["image"])).resolve() == image.resolve()
    except OSError:
        same = False
    return data if same else None


def finish_note(gen_id: str, found: dict[str, Any], *, lang: str = "ko", intent: str = "") -> str:
    """3D 판이 뒤에서 끝났을 때 **그 대화에 붙이는 글** — 언어 모델을 부르지 않고 영수증만으로 만든다(11-26 대표 결정 (가)).

    까닭: 굽는 동안 언어 모델이 그래픽 메모리를 내줬을 수 있다(카드 한 장). 결과를 쓰려고 모델을 다시 올리면 굽기와 부딪힌다.
    숫자 · 경로 · 판 검사 글은 전부 영수증에 있는 것만 옮긴다.
    """
    receipt = found.get("receipt") or {}
    files = receipt.get("files") or {}
    measured = receipt.get("measured") or {}
    state = str(found.get("state") or "")
    en = lang == "en"
    if state != "done":
        error = str(found.get("error") or "")
        if error == "cancelled":
            return f"3D job {gen_id} was cancelled." if en else f"3D 굽기(판 {gen_id})를 취소했어요."
        reason = error or "—"
        if receipt.get("did") and receipt.get("error") == error:
            from .ui_i18n import translate_text

            reason = receipt["did"]
            if en:
                reason = translate_text(reason)
        return (f"3D job {gen_id} did not finish: {reason}" if en
                else f"3D 굽기(판 {gen_id})가 끝나지 못했어요 — {reason}")
    sec = measured.get("sec")
    glb = files.get("glb")
    views = files.get("views") or (files.get("preview") or [None])[0]
    backing = (measured.get("backing") or {}) if isinstance(measured.get("backing"), dict) else {}
    defect_flags = [str(flag) for flag in ((measured.get("defects") or {}).get("flags") or [])]
    printable = receipt.get("printable") or {}
    lines: list[str] = []
    engine = receipt.get("engine") or {}
    if engine.get("requested_views") and not engine.get("supports_view"):
        lines.append("Multiview unavailable in this executable. Used the front image." if en
                     else "멀티뷰 불가 · 실행기 판. 정면 한 장으로 구웠어요.")
    if en:
        lines.append(f"The 3D model is ready (job {gen_id}" + (f" · {sec:g} s" if isinstance(sec, (int, float)) else "") + ").")
        if glb:
            lines.append(f"- 3D file: `{glb}`")
        if views:
            lines.append(f"- Views: `{views}`")
        if backing.get("flag"):
            share = (backing.get("share") or {}).get(str(backing.get("axis")))
            lines.append(
                "- A flat plate is attached at the back" + (f" ({share:.2f} of the section)" if isinstance(share, (int, float)) else "")
                + (" — as you wanted (stand · keyring)." if intent == "flat"
                   else " — fine for a stand or keyring; for a round figure, redraw the picture for 3D (gen_image purpose=for_3d) and bake again.")
            )
        if defect_flags:
            lines.append(f"- Shape check: {len(defect_flags)} issue(s) — see the shape views.")
        if printable.get("ok") is False:
            lines.append("- Not ready to print as is — see the receipt (printable).")
        lines.append("You can turn it around on the 3D stage.")
        return "\n".join(lines)
    lines.append("3D 굽기가 끝났어요" + (f" — {sec:g}초 걸림" if isinstance(sec, (int, float)) else "") + f"(판 {gen_id}).")
    if glb:
        lines.append(f"- 3D 파일: `{glb}`")
    if views:
        lines.append(f"- 모양 판: `{views}`")
    if backing.get("flag"):
        lines.append("- 뒤에 판이 붙은 모양이에요 — 말씀하신 스탠드 · 판 모양 그대로예요." if intent == "flat" else f"- {backing['flag']}")
    lines.extend(f"- {flag}" for flag in defect_flags)
    for why in printable.get("why") or []:
        lines.append(f"- 프린트 전에: {why}")
    lines.append("3D 무대에서 돌려 볼 수 있어요.")
    return "\n".join(lines)

_PRINT_PROPS: dict[str, Any] = {
    "printer": {"type": "string", "description": "뱀부 프린터 이름(예: 「Bambu Lab X2D」 · 비우면 사람이 정해 둔 「내 프린터」)"},
    "detail": {"type": "string", "enum": list(DETAILS), "description": "층 세밀도: auto(기본) · fine(곱게 · 느림) · fast(빠르게)"},
    "floor_cut_mm": {"type": "number", "description": "바닥을 이만큼(mm) 평평하게 잘라 판에 잘 닿게(0~30) — 영수증 floor_suggestion 이 제안하면, 아래가 깎인다고 말하고 쓴다"},
    "orientation": {"type": "string", "enum": list(ORIENTATIONS),
                    "description": "놓는 방향 — 영수증의 방향 제안을 사람이 받아들였을 때만 바꾼다(비우면 지금 그대로)"},
}

GEN_3D_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d",
        "description": (
            "이 PC 의 그림 한 장으로 3D 초안(GLB)을 만든다 — 손자리 그래픽카드에서 trellis.cpp(TRELLIS.2 8비트)로. "
            "바로 job_id 를 돌려주고 일은 뒤에서 돈다(512 해상도 · 12GB 카드 실측 약 1분 반~2분 반). 그다음 gen_3d_status 로 받는다. "
            "그림은 물체 하나 · 가운데 · 빈(흰) 배경 · 색면과 부드러운 명암이 좋다 — 선만 있는 낙서는 면이 비어 나온다(11-14 실측). "
            "당신이 그림을 그릴 때는 **3/4 시점(앞과 옆이 같이 보이게 30~45° 돌림)**으로 — 정면 한 장은 옆 두께 · 깊이를 모델이 짐작한다. "
            "정면은 뼈대를 심을 게임 캐릭터(A자)만. "
            "3D 프린트할 거면 export 에 stl · 3mf 와 size_mm(긴 변)을 준다. 한 번에 하나만 돈다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tex_res": {"type":"integer","enum":[512,1024]},
                "mode": {"type":"string","enum":["head"]},
                "views": {"type":"array","maxItems":3,"items":{"type":"object","properties":{"image_path":{"type":"string"},"angle":{"type":"number"}},"required":["image_path","angle"]}},
                "shape_clean": {"type": "boolean", "description": "모양용 그림에서 털 줄무늬 같은 밝기 무늬를 옅게(기본 false) — 줄무늬 동물 사진이 3D 에서 이마 빗살 · 몸 골로 나올 때. 눈 · 코 · 윤곽은 지킨다. 색도 옅어져 프린트(한 색)용 · **model=pixal3d 일 때만**(TRELLIS.2 는 무늬를 빼면 자세가 돌아갔다) · 11-24 탁이 씨앗 3개: 원래 그림 흠 2/3 · 무늬 뺌 0/3"},
                "image_path": {"type": "string", "description": "그림 파일 절대 경로(png · jpg · webp)"},
                "intent": {"type": "string", "enum": list(INTENTS),
                           "description": "사람이 원하는 꼴 — figure(인형 · 피규어 · 입체) · flat(스탠드 · 판 · 키링 · 받침대). 사람의 말에서 고른다. "
                                          "손자리가 그린 보통 그림(purpose=plain)은 이것 없이는 굽지 않고 다음 할 일을 돌려준다"},
                "res": {"type": "integer", "description": "해상도 512(기본 · 빠름) 또는 1024(더 또렷 · 몇 배 오래)"},
                "model": {"type": "string", "description": "trellis(기본) 또는 pixal3d"},
                "seed": {"type": "integer", "description": "같은 결과를 다시 보고 싶을 때 씨앗 값(비우면 무작위)"},
                "gpu": {"type": "integer", "description": "그래픽카드 번호(nvidia-smi 번호 · 비우면 기본 카드 · 맥은 무시)"},
                "export": {"type": "array", "items": {"type": "string"},
                           "description": "만들 파일: glb(늘) · stl · 3mf(프린트용 · 한 색)"},
                "size_mm": {"type": "number", "description": f"프린트 크기 — 긴 변 mm(기본 {DEFAULT_SIZE_MM:g})"},
                **_PRINT_PROPS,
            },
            "required": ["image_path"],
        },
    },
}

GEN_3D_PRINT_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_print",
        "description": (
            "이미 끝난 3D 판(job_id)으로 프린트 파일만 다시 준비한다 — 다시 굽지 않는다(그래픽카드 안 씀 · 보통 1분 안팎). "
            "영수증을 보고 크기 · 프린터 · 세밀도 · 방향을 바꿔 다시 해 볼 때 쓴다: 얇은 곳(thin_share)이 있으면 size_mm 를 키우고, "
            "방향 제안을 사람이 받아들이면 orientation 을 준다. 판 폴더 안 print_v<n>/ 에 새로 쓰고 앞 판은 그대로 둔다. "
            "프린터로 보내지는 않는다 — 출력 시작은 사람이 뱀부 스튜디오에서 누른다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "gen_3d 가 돌려준 job_id(state 가 done 인 판)"},
                "size_mm": {"type": "number", "description": f"긴 변 mm(기본 {DEFAULT_SIZE_MM:g})"},
                "export": {"type": "array", "items": {"type": "string"}, "description": "stl · 3mf(기본 둘 다)"},
                **_PRINT_PROPS,
            },
            "required": ["job_id"],
        },
    },
}

GEN_3D_PREP_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_prep",
        "description": (
            "3D 로 굽기 전에 사진을 손질한다(1차 보정 · 1초 안 · 원본은 그대로). 작은 사진은 키우고(긴 변 1024), 번호 격자 그림을 준다. "
            "격자를 보고 지울 칸을 erase=[{cells: 「C3」 또는 「C3:D4」, mode: bg|fill}] 로 다시 부른다 — bg = 흰 바탕으로(딸려 온 배경 · 튀어나온 고리), "
            "fill = 주변 색으로(열쇠고리 구멍 · 반사). 11-15 실측: 넓게 메우거나(볼 네모) 전체를 펴면 오히려 얼굴이 우글거리고 작은 무늬가 사라진다 — 꼭 필요한 작은 칸만. "
            "★ 칸은 반드시 격자 그림(작은 것은 grid 를 키우고 view=「M3:Q8」 확대)을 보고 고른다 — 머릿속 계산으로 고르면 빗나간다(11-15). "
            "돌려준 before_after 로 확인하고 image(손질본)를 gen_3d 에 넣는다. 사람의 원작 그림은 손대기 전에 묻는다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "image_path": {"type": "string", "description": "원본 사진 · 그림의 절대 경로"},
                "grid": {"type": "integer", "description": "격자 칸 수(한 변 · 6~48 · 기본 16 · 같은 값으로 다시 불러야 칸 이름이 맞다)"},
                "erase": {"type": "array", "items": {"type": "object"}, "description": "지울 칸 [{cells, mode: bg|fill}]"},
                "smooth": {"type": "integer", "description": "잔무늬 펴기 세기 0~3(기본 0 · 작은 눈 · 코도 뭉개니 꼭 필요할 때만 — 점무늬는 fill 칸으로)"},
                "crop": {"type": "string", "description": "자를 칸 범위(원본 격자 기준 · 예: 「C2:N15」)"},
                "view": {"type": "string", "description": "이 칸 범위만 크게 본 격자 그림을 같이(예: 「M3:Q8」)"},
                "size": {"type": "integer", "description": "긴 변(256~2048 · 기본 1024)"},
            },
            "required": ["image_path"],
        },
    },
}

GEN_3D_VIEWS_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_views",
        "description": (
            "끝난 3D 판을 앞 · 뒤 · 왼쪽 · 오른쪽 · 위 · 아래 여섯 칸 한 장(이름표)으로 찍어 준다(1~2초). "
            "needs_eye 가 false 면 그림 없이 돌아온다 — 꼭 봐야 하면 force_view. "
            "흠(점 · 열쇠고리 고리 · 볼 무늬)·딸려 온 배경 덩어리·안 보이던 쪽을 찾아 다음 칸을 정한다. "
            "source: model(구운 모양 · 색) 또는 print(다시 뜬 프린트 모양). 작아서 안 보이면 zoom 에 방향 이름(앞 · 뒤 · 왼쪽 · 오른쪽 · 위 · 아래)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "gen_3d 가 돌려준 job_id(done 인 판)"},
                "source": {"type": "string", "enum": ["model", "shape", "print", "beauty"], "description": "model(기본 · 색) · shape(구운 모양만 회색 — 판단은 이걸로) · print(다시 뜬 프린트 모양) · beauty(조명 있는 앞 · 3/4 색 렌더 두 장 — 영상 첫 장면 · 사람에게 보일 그림 · 블렌더 필요)"},
                "force_view": {"type": "boolean", "description": "영수증 검사를 통과한 판도 그림으로 확인한다"},
                "zoom": {"type": "string", "enum": ["앞", "뒤", "왼쪽", "오른쪽", "위", "아래"], "description": "한 방향만 크게"},
                "grid": {"type": "integer", "description": "격자 칸 수(6~32) — 깔면 「뒤 G9:J10」처럼 칸 이름으로 고칠 자리를 짚는다(사진 손질 격자와 같은 이름)"},
            },
            "required": ["job_id"],
        },
    },
}

GEN_3D_BLENDER_TOOL = {
    "type": "function",
    "function": {"name": "gen_3d_blender", "description": _blender_install.TOOL_DESC, "parameters": _blender_install.TOOL_PARAMS},
}

GEN_3D_EXPORT_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_export",
        "description": (
            "끝난 3D 판(또는 GLB 파일)을 게임 엔진으로 내보낸다 — 블렌더(창 없이 · 보통 수 초). 판 폴더 안 export_v<n>/ 에 새로 쓴다. "
            "format=unity_fbx(기본 · 정적 메시 · 단위 FBX All · 앞 -Z 위 Y · Apply Transform · 삼각형 · 그림을 FBX 안에) · glb. "
            "메시는 물체 하나로 합치고 바닥 가운데를 원점에(origin=bottom · 소품). size_m(긴 변 미터) · max_faces(면 수 예산 · 넘으면 줄인다 — "
            "모바일 소품 5천~2만 · PC 2만~10만이 흔한 범위). 내보낸 파일을 빈 장면에 다시 불러와 잰 숫자(삼각형 · 크기 · 배율 · 축 · 재질 · 그림)와 "
            "요청과 어긋난 것(not_done)을 돌려준다. 11-18 PC: 로봇 145,200면 → 2만 FBX 3.7초(n=1). 유니티에서는 재질을 Extract 해 URP Lit 에 다시 잇는다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "gen_3d 판(done) — 이것 또는 glb_path"},
                "glb_path": {"type": "string", "description": "판이 아닌 GLB 파일 경로"},
                "base": {"type": "string", "description": "last(기본 · 마지막 마무리 판) · original · finish_v<n>"},
                "format": {"type": "string", "enum": ["unity_fbx", "glb"]},
                "name": {"type": "string", "description": "엔진에서 쓸 이름(영문 · 숫자 · _ · 기본은 파일 이름)"},
                "size_m": {"type": "number", "description": "긴 변 미터(0.01~100) — 비우면 그대로"},
                "max_faces": {"type": "integer", "description": "면 수 예산(200~2,000,000) — 비우면 줄이지 않음"},
                "origin": {"type": "string", "enum": ["bottom", "keep"], "description": "bottom(기본 · 바닥 가운데) · keep"},
            },
        },
    },
}

GEN_3D_RENDER_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_render",
        "description": (
            "끝난 3D 판(또는 GLB 파일)을 블렌더(창 없이 · 그래픽카드 안 씀 · Cycles CPU)로 렌더한다. 판 폴더 안 render_v<n>/ 에 새로 쓴다. "
            "mode=still: 스튜디오 컷 한 장(기본 85mm) — 영상 팩 gen_video_* 의 첫 · 끝 그림 재료. "
            "mode=turntable: 한 바퀴(기본 48장 · 50mm · PNG + mp4 24fps) — 「진짜 3D 컷」 · 끝이 첫 프레임으로 이어진다. "
            "look=color(구운 색 그대로 · 색 손대지 않음) · clay(회색 형체 — 모양만 볼 때). 기본은 마지막 마무리 판(base=original 이면 구운 원본). "
            "11-18 PC 실측: 768px 한 장 약 2.6초(24샘플) — 48장 약 2분(n=1). 영수증 숫자(프레임 · 크기 · 모델이 그림에서 차지하는 몫 · 한 바퀴 이음새)는 "
            "파일을 직접 열어 잰 값이다 — 그래도 그림은 열어 보고 모양을 확인한다. 블렌더가 없으면 까닭을 돌려준다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "gen_3d 판(done) — 이것 또는 glb_path"},
                "glb_path": {"type": "string", "description": "판이 아닌 GLB 파일 경로(옆에 <이름>_render_v<n>/ 를 만든다)"},
                "mode": {"type": "string", "enum": ["still", "turntable"], "description": "still(기본 · 한 장) · turntable(한 바퀴)"},
                "look": {"type": "string", "enum": ["color", "clay"], "description": "color(기본) · clay(회색 형체)"},
                "base": {"type": "string", "description": "last(기본 · 마지막 마무리 판) · original · finish_v<n>"},
                "frames": {"type": "integer", "description": "한 바퀴 장 수(8~240 · 기본 48 = 24fps 2초)"},
                "width": {"type": "integer", "description": "가로(256~2048 · 기본 1024)"},
                "height": {"type": "integer", "description": "세로(256~2048 · 기본 1024) — 영상 팩에 넘길 땐 영상 크기 비율로(예 832×480)"},
                "lens": {"type": "number", "description": "렌즈 mm(18~200 · 기본 still 85 · turntable 50)"},
                "azimuth": {"type": "number", "description": "방위(도 · 0 = 앞 · 양수 = 모델 왼쪽으로) — still 기본 30"},
                "elevation": {"type": "number", "description": "카메라 높이(도) — 기본 10~12"},
                "background": {"type": "string", "description": "바탕색 #RRGGBB(기본 밝은 회백색 · 광고 컷은 #000000 등)"},
                "transparent": {"type": "boolean", "description": "바탕 투명 PNG(합성용)"},
                "engine": {"type": "string", "enum": ["cycles", "eevee"], "description": "cycles(기본 · CPU) · eevee(그래픽카드 · 조금 빠름)"},
            },
        },
    },
}

GEN_3D_FINISH_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_finish",
        "description": (
            "끝난 3D 판을 블렌더(창 없이 · 그래픽카드 안 씀 · 보통 수 초)로 마무리한다. 판 폴더 안 finish_v<n>/ 에 새 GLB 를 쓰고 원본은 그대로 둔다. "
            "기본 작업은 [{op: \"smooth_surface\"}] — 모양을 지키며 겉면 펴기(8번): 굽기 뒷단계가 남기는 계단 줄무늬를 지운다(11-15 실측: "
            "30번은 입선 · 눈 새김 · 털결까지 지움 · 8번이 절충 · 두 판 그림 대조뿐). 상자 box 를 주면 그 안만. "
            "다른 작업: erase_fill · erase_part · smooth(box 필요) · drop_loose · symmetrize(keep +x|-x). "
            "돌려준 before_after 판(회색 모양 · 방향마다 왼쪽 전 · 오른쪽 후)을 반드시 열어 줄무늬가 줄었는지 · 살릴 새김이 남았는지 본다 — "
            "줄무늬를 재는 숫자는 없다. 이동량 · 부피 숫자는 영수증에서만 옮긴다. 블렌더가 없으면 까닭을 돌려준다(다른 단계는 그대로 된다). "
            "그다음 gen_3d_print 는 마지막 마무리 판을 뽑는다. 한 판에 마무리 왕복은 두 번까지, 넘으면 사람에게 묻는다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "gen_3d 가 돌려준 job_id(done 인 판)"},
                "ops": {"type": "array", "items": {"type": "object"},
                        "description": "작업 목록(최대 8 · 차례대로). 예: [{op: \"smooth_surface\"}] · [{op: \"smooth_surface\", rounds: 5}]"},
                "base": {"type": "string", "description": "어디서 시작하나: last(기본 · 마지막 마무리 판 · 없으면 구운 원본) · original(구운 원본) · finish_v1 같은 판 이름"},
                "size_mm": {"type": "number", "description": f"이동량을 mm 로 적을 때 긴 변(기본 {DEFAULT_SIZE_MM:g} · 모양은 안 바뀜)"},
                "zoom": {"type": "string", "enum": ["앞", "뒤", "왼쪽", "오른쪽", "위", "아래"], "description": "그 방향 전후 한 쌍을 크게 더(잔결 보기)"},
            },
            "required": ["job_id"],
        },
    },
}

GEN_3D_SPLIT_PLAN_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_split_plan",
        "description": (
            "끝난 3D 판을 조립 부품으로 나눠 뽑기 전에, 나눌 자리 후보를 손자리가 찾아 준다(그래픽카드 안 씀 · 보통 10~30초). "
            "후보마다 번호 · 종류(목 = 잘록한 곳 · 밑동 = 귀 · 팔 같은 가지가 몸에 붙는 곳 · 갈래 = 몸통에서 여러 가지로 나뉘기 바로 앞) · "
            "자르는 점 · 방향 · 단면 넓이 · 작은 쪽 부피 · 좁음(작을수록 잘록)과, 빨간 선에 번호를 그은 앞 · 옆 · 위 그림(png)을 준다. "
            "그림을 열어 보고 보기 좋은 이음매 · 색 나누기 · 받침이 줄어드는 쪽으로 골라 gen_3d_split 에 번호로 넘긴다. "
            "숫자(좌표 · 지름)를 지어내지 말고 후보 번호를 쓴다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "gen_3d 가 돌려준 job_id(done 인 판)"},
                "size_mm": {"type": "number", "description": f"뽑을 크기 — 긴 변 mm(기본 {DEFAULT_SIZE_MM:g} · 나눌 때도 같은 값)"},
                "orientation": _PRINT_PROPS["orientation"],
            },
            "required": ["job_id"],
        },
    },
}

GEN_3D_SPLIT_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_split",
        "description": (
            "끝난 3D 판을 조립 부품으로 나눠 프린트 파일을 만든다(그래픽카드 안 씀 · 모델 크기에 따라 1~5분). "
            "손자리가 계산한다: 자른 단면 한 조각만 끊어 부품을 가르고(평면이 다른 가지를 지나가도 거긴 안 자름), "
            "양쪽 부품에 핀 구멍을 뚫고 핀을 따로 만든다(벽 1.6mm 를 지키는 자리 · 지름 3~8mm · 틈은 끼움 시험으로 정한 값). "
            "부품마다 받침이 가장 적게 놓고(대개 자른 면을 판에) 판에 나눠 담아 뱀부로 썬다. "
            "영수증: 부품별 크기 · 받침 넓이(세운 채와 견줌) · 핀 · 판마다 시간 · 무게 · 조립 순서 · 조립 그림. "
            "핀 자리가 없으면 「접착」으로 물러난다고 notes 에 적는다 — 그대로 전한다. 프린터로 보내지 않는다. "
            "attach 를 주면 따로 구운 부품(예: 햄버거)을 바탕의 정한 자리에 레고처럼 끼우게 한다: 그 쪽(from)에서 밀어 처음 닿는 곳에서 "
            "depth_mm 더 밀어 바탕에 붙일 부품 모양 그대로의 홈을 파고(틈은 끼움 시험 값), 미는 방향으로 핀 하나(양쪽 구멍 + 따로 뽑는 핀). "
            "홈 아래 살이 1.6mm 보다 얇거나 · 바탕이 갈라지거나 · 다른 부품(예: 머리)에 박히면 거절하고 자리 지도 그림(mm 눈금) 경로를 준다. "
            "앉힌 부품은 색이 다를 수 있어 따로 판에 담는다. 영수증 attached: 홈 깊이 · 넓이 · 핀 · seated 그림(다 끼운 모습) · 자리 지도."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "gen_3d 가 돌려준 job_id(done 인 판)"},
                "cuts": {"type": "array", "description": "자르기 목록(최대 8). 보통 {candidate: 후보 번호, name: 「목」}. "
                         "후보 밖이면 {point:[x,y,z], normal:[x,y,z], name} — 좌표는 split_plan 의 그림 · 후보 점을 기준으로만",
                         "items": {"type": "object"}},
                "size_mm": {"type": "number", "description": f"긴 변 mm(기본 {DEFAULT_SIZE_MM:g} · split_plan 과 같아야 후보 번호가 맞다)"},
                "pin_d": {"type": "number", "description": "핀 지름 mm 를 정해 줄 때만(비우면 손자리가 단면에 맞춰 고른다)"},
                "attach": {"type": "array", "description": (
                    "따로 구운 부품 앉히기(최대 4 · cuts 를 비우고 이것만 써도 된다). 한 칸: "
                    "{job_id: 붙일 판, size_mm: 그 부품 긴 변 mm, from: top|front|back|left|right(기본 top · 앞 = -y), "
                    "at: [두 수] 또는 \"auto\" — top 이면 [x 가운데, y 가운데], front/back 이면 [x 가운데, z 바닥 높이], "
                    "left/right 면 [y 가운데, z 바닥 높이](mm · 바탕 프린트 자리 · split_plan 그림 · 자리 지도 눈금을 보고), "
                    "depth_mm: 홈 깊이(기본 2), onto: 홈을 팔 바탕 부품 번호(같은 cuts 의 앞 영수증 번호 · 다른 부품에 닿으면 거절), "
                    "pin: true|false, name}. 머리가 몸보다 큰 인형은 위에서 내리면 머리에 닿는다 — 무릎 · 배 앞은 from: front."),
                    "items": {"type": "object"}},
                **_PRINT_PROPS,
            },
            "required": ["job_id"],
        },
    },
}

GEN_3D_FIT_TEST_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_fit_test",
        "description": (
            "끼움 시험 조각을 만든다(막대 하나에 구멍 다섯 · 틈 0.10 / 0.15 / 0.20 / 0.25 / 0.30mm + 핀 하나 · 약 10분 출력). "
            "이 프린터 · 필라멘트에서 핀이 「손으로 눌러 들어가고 흔들리지 않는」 틈을 사람이 끼워 보고 고르게 한다. "
            "고른 값은 gen_3d_fit_set 으로 저장한다 — 그 뒤 나눠 뽑기의 핀 구멍이 그 값을 쓴다. 프린터로 보내지 않는다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "printer": _PRINT_PROPS["printer"],
                "pin_d": {"type": "number", "description": "시험할 핀 지름 mm(기본 5)"},
            },
        },
    },
}

GEN_3D_PART_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_part",
        "description": (
            "치수가 정해진 쓰는 물건(털이판 · 상자 · 받침처럼 숫자가 맞아야 하는 것)을 **레시피 + 숫자**로 바로 만든다 — "
            "모델 · 그래픽카드를 안 쓰고 몇 초 · 같은 숫자면 늘 같은 파일. 둥근 피규어 · 캐릭터는 이것이 아니라 gen_3d. "
            "recipe 를 비우면 레시피 목록과 칸(기본값 · 범위 · 뜻)을 돌려준다 — 먼저 그것을 보고 사람에게 빠진 치수(입구 폭 등)를 묻는다. "
            "판보다 넓으면 폭을 같은 조각 여럿으로 자동으로 나누고, 부품마다 STL · 3MF(+ slice=true 면 뱀부 썰기)를 새 칸에 쓴다. "
            "짐작으로 넣은 값(예: 틈 6mm)은 사람에게 「짐작」이라 말하고 한 조각 먼저 뽑아 보기를 권한다. 프린터로 보내지 않는다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "recipe": {"type": "string", "description": "레시피 이름(비우면 목록) — 예: litter_mat(고양이 모래 털이판)"},
                "params": {"type": "object", "description": "칸 이름 → 숫자(mm). 안 준 칸은 기본값. 범위 밖이면 거절"},
                "slice": {"type": "boolean", "description": "뱀부 스튜디오로 썰기까지(기본 false · 부품마다 몇 초~수십 초)"},
                "printer": {"type": "string", "description": "뱀부 프린터 이름(기본 「Bambu Lab X2D」)"},
            },
        },
    },
}

GEN_3D_FIT_SET_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_fit_set",
        "description": (
            "사람이 끼움 시험 조각을 끼워 보고 고른 틈(mm)을 저장한다 — 사람이 말한 값만 넣는다(짐작해 넣지 않는다). "
            "그 뒤 gen_3d_split 의 핀 구멍 지름 = 핀 지름 + 2 × 이 틈."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "clearance_mm": {"type": "number", "description": "사람이 고른 구멍의 틈(예: 0.15)"},
                "printer": _PRINT_PROPS["printer"],
                "note": {"type": "string", "description": "사람이 한 말 그대로(예: 「0.15 는 꽉 · 0.20 은 살짝 흔들」)"},
            },
            "required": ["clearance_mm"],
        },
    },
}

GEN_3D_CHECK_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_check",
        "description": (
            "3D 로 보내기 전에 그림을 잰다(그래픽카드 안 씀 · 1초 안). 숫자만 돌려준다 — 물체 덩어리 수(objects) · 선만 있는 정도(line_like) · "
            "가장자리 잘림(cut_edge) · 바탕(plain/busy) · 색 수. notes 는 표시일 뿐이고 길은 네가 정한다: "
            "line_drawing 이면 색면 · 명암으로 다시 그려 넣는 쪽이 낫다(11-14 실측: 선 낙서는 선이 철사로 나옴) — 단, 사람의 원작 그림 · 사진은 묻고 나서. "
            "several_objects 면 무엇을 만들지 묻거나 하나씩. blocked 가 있으면 그 그림으로는 못 만든다. "
            "★ 명암 없는 평면 아이콘 · 클립아트 · 로고(단색 칸만)는 숫자로 안 잡힌다 — 네 눈으로 보고 3D 렌더처럼 명암 · 그림자를 넣어 다시 그려라. "
            "그대로 구우면 「흰 판에 붙은 검은 그림」이 나온다(11-17 실측 5판 · TRELLIS.2 이슈 #45)."
        ),
        "parameters": {
            "type": "object",
            "properties": {"image_path": {"type": "string", "description": "그림 파일 절대 경로(png · jpg · webp)"}},
            "required": ["image_path"],
        },
    },
}

GEN_3D_STATUS_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_3d_status",
        "description": (
            "gen_3d 로 맡긴 3D 만들기의 상태 · 영수증. state 가 running 이면 stage(몇 번째 단계 / 7 · 단계 안 비율)를 전하고 "
            "잠시 뒤 다시 부른다. done 이면 receipt 의 measured(면 수 · 크기 · 닫힌 메시 · 그래픽카드 메모리 · 걸린 초)와 "
            "files(glb · 미리보기 webp 경로)를 전한다 — 숫자는 영수증에서만 옮긴다. needs_eye.needed 가 참이면 gen_3d_views 로 확인한다. "
            "printable.ok 가 false 면 why 를 그대로 전한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "gen_3d 가 돌려준 job_id"}},
            "required": ["job_id"],
        },
    },
}


def gen3d_dirs(config: JarvisConfig, platform: str | None = None) -> tuple[Path, Path]:
    """(실행기 폴더, 모델 폴더). 설정이 비면 팩이 받아 놓는 자리 — 실행기는 플랫폼마다 다른 자리(`BIN_DIRS`).

    ★ 맥에 받아진 윈도우 실행기(`trellis-cpp`)는 맥 자리(`trellis-cpp-metal`)와 섞이지 않는다 — 팩 칸이 「이 기계용 아님」으로 보인다.

    모델은 `hf include ["q8/*"]` 로 받으면 저장소 안 경로가 남아 `…/trellis2-q8/q8/*.gguf` 가 된다(서브 B · 11-14).
    그래서 그 폴더에 GGUF 가 없고 `q8/` 아래에 있으면 그쪽을 실행기 `-m` 에 넘긴다.
    """
    data = Path(config.data_dir)
    root = Path(getattr(config, "pack_files_dir", "") or data)
    folder = BIN_DIRS.get(platform or sys.platform, "trellis-cpp")

    def _pick(*parts: str) -> Path:
        # 「팩 파일 자리」에 있으면 그쪽 · 없고 옛 자리(데이터 폴더)에 있으면 옛 자리(자리를 바꿔도 다시 받지 않게 · 11-16)
        new, old = root.joinpath(*parts), data.joinpath(*parts)
        return old if root != data and not new.exists() and old.exists() else new

    bin_dir = Path(getattr(config, "gen3d_bin_dir", "") or _pick("tools", PACK_ID, folder))
    models = Path(getattr(config, "gen3d_models_dir", "") or _pick("models", PACK_ID, "trellis2-q8"))
    if models_ready(models) and not models_ready(models / "q8"):
        models = models / "q8"
    return bin_dir, models


def gen3d_pixal3d_dir(config: JarvisConfig) -> Path:
    """팩이 Pixal3D 무게를 따로 받아 두는 자리(11-24 · 팩 칸 `pixal3d`). 설정 `gen3d_pixal3d_dir` 이 있으면 그쪽."""
    configured = getattr(config, "gen3d_pixal3d_dir", "") or ""
    if configured:
        return Path(configured)
    data = Path(config.data_dir)
    root = Path(getattr(config, "pack_files_dir", "") or data)
    new, old = root / "models" / PACK_ID / "pixal3d", data / "models" / PACK_ID / "pixal3d"
    return old if root != data and not new.exists() and old.exists() else new


class Gen3DTools:
    def __init__(self, config: JarvisConfig, resolve: Callable[[str], Path], packs: Any = None) -> None:
        self.config = config
        self._resolve = resolve
        self.packs = packs
        self._runner: Gen3DRunner | None = None
        #: 화면 알림 — runtime 이 `events.publish` 를 꽂는다. 없으면 알림 없이 돈다.
        self.publish: Callable[[str, dict[str, Any]], Any] | None = None
        #: 3D 판 → 그것을 부른 손자리 판(대화). 클로드가 MCP 로 바로 부르면 판이 없어 `gen3d:<번호>` 로 보낸다.
        self._owners: dict[str, str] = {}
        #: 3D 판이 뒤에서 끝났을 때(done · failed) 부르는 문 — runtime 이 「그 대화에 결과 글 붙이기」를 꽂는다(11-26 대표 결정 (가)).
        #: (주인 판 번호, 3D 판 번호, 끝난 상태 · 영수증, 사람이 원한 꼴) — 주인이 있는 판에서 한 번만 부른다. 없으면 아무 일 없다.
        self.on_finished: Callable[[str, str, dict[str, Any], str], Any] | None = None
        self._finished_sent: set[str] = set()
        #: 3D 판 → gen_3d 의 intent(figure · flat). 끝난 글에서 판 모양을 결함으로 말할지 가른다.
        self._intents: dict[str, str] = {}

    # ── 목록 · 등록 ─────────────────────────────────────────────────────
    @property
    def ollama_tools(self) -> list[dict[str, Any]]:
        return [GEN_3D_CHECK_TOOL, GEN_3D_BLENDER_TOOL, GEN_3D_PREP_TOOL, GEN_3D_TOOL, GEN_3D_STATUS_TOOL, GEN_3D_PRINT_TOOL,
                GEN_3D_VIEWS_TOOL, GEN_3D_FINISH_TOOL, GEN_3D_RENDER_TOOL, GEN_3D_EXPORT_TOOL, GEN_3D_SPLIT_PLAN_TOOL, GEN_3D_SPLIT_TOOL, GEN_3D_FIT_TEST_TOOL, GEN_3D_FIT_SET_TOOL, GEN_3D_PART_TOOL,
                char_tools.FACE_TOOL, char_tools.SHEET_TOOL, *char_tools.STAGE_TOOLS, char_tools.CARVE_TOOL, char_tools.DESIGN_TOOL, char_tools.TEXFIX_TOOL]

    def enabled(self) -> bool:
        return self.packs is not None and self.packs.is_enabled(PACK_ID)

    @property
    def active_ollama_tools(self) -> list[dict[str, Any]]:
        return self.ollama_tools if self.enabled() else []

    def register(self, gateway: ToolGateway) -> None:
        for tool, risk, handler in (
            # 그래픽카드를 몇 분 쓰고 새 파일을 만든다(덮어쓰지 않는다) — 읽기만 하는 도구는 아니다.
            (GEN_3D_TOOL, RiskLevel.L1, self.gen_3d),
            (GEN_3D_STATUS_TOOL, RiskLevel.L0, self.gen_3d_status),
            (GEN_3D_CHECK_TOOL, RiskLevel.L0, self.gen_3d_check),
            # 새 프린트 파일을 판 폴더 안 새 칸(print_v<n>)에 쓴다 — 덮어쓰지 않고 프린터로 보내지도 않는다.
            (GEN_3D_PRINT_TOOL, RiskLevel.L1, self.gen_3d_print),
            # 사진 손질: 3D 폴더 안 prep/ 새 칸에 쓴다(원본은 그대로).
            (GEN_3D_PREP_TOOL, RiskLevel.L1, self.gen_3d_prep),
            # 6방향 판: 판 폴더 안 views/ 에 그림만 쓴다.
            (GEN_3D_VIEWS_TOOL, RiskLevel.L1, self.gen_3d_views),
            # 블렌더 마무리: 판 폴더 안 finish_v<n>/ 새 칸에 새 GLB · 그림(원본은 덮어쓰지 않는다).
            (GEN_3D_FINISH_TOOL, RiskLevel.L1, self.gen_3d_finish),
            # 렌더: 판 폴더 안 render_v<n>/ 새 칸에 그림 · mp4 만(원본은 그대로).
            (GEN_3D_RENDER_TOOL, RiskLevel.L1, self.gen_3d_render),
            # 내보내기: 판 폴더 안 export_v<n>/ 새 칸에 FBX · GLB(원본은 그대로).
            (GEN_3D_EXPORT_TOOL, RiskLevel.L1, self.gen_3d_export),
            # 블렌더 받기: 사람 동의(agree) 뒤에만 공식 자리에서 받아 손자리 자리에 푼다.
            (GEN_3D_BLENDER_TOOL, RiskLevel.L1, self.gen_3d_blender),
            # 나눌 자리 찾기: 판 폴더 안 새 칸에 그림만 쓴다.
            (GEN_3D_SPLIT_PLAN_TOOL, RiskLevel.L1, self.gen_3d_split_plan),
            # 나눠 뽑기 · 시험 조각: 새 칸에 새 파일 — 덮어쓰지 않고 프린터로 보내지 않는다.
            (GEN_3D_SPLIT_TOOL, RiskLevel.L1, self.gen_3d_split),
            (GEN_3D_FIT_TEST_TOOL, RiskLevel.L1, self.gen_3d_fit_test),
            # 틈 저장: 이후 나눠 뽑기의 구멍 크기를 바꾸는 설정 하나(사람이 말한 값).
            (GEN_3D_FIT_SET_TOOL, RiskLevel.L1, self.gen_3d_fit_set),
            # 치수 부품: 새 칸(parts/<시각>/)에 새 파일만 — 모델 · 그래픽카드 안 씀 · 프린터로 보내지 않는다.
            (GEN_3D_PART_TOOL, RiskLevel.L1, self.gen_3d_part),
            (char_tools.FACE_TOOL, RiskLevel.L1, self.char_face),
            (char_tools.CARVE_TOOL, RiskLevel.L1, self.char_carve),
            (char_tools.DESIGN_TOOL, RiskLevel.L1, self.char_design),
            (char_tools.TEXFIX_TOOL, RiskLevel.L1, self.char_texfix),
            (char_tools.SHEET_TOOL, RiskLevel.L1, self.char_sheet),
            *((tool, RiskLevel.L1, getattr(self, tool["function"]["name"])) for tool in char_tools.STAGE_TOOLS),
        ):
            spec = tool["function"]
            gateway.register(ToolSpec(
                name=spec["name"], description=str(spec["description"]), parameters=dict(spec["parameters"]),
                risk_level=risk, handler=handler,
                # 만들기는 어느 판(대화)에서 불렀는지 알아야 무대 알림을 그 판으로 보낸다.
                needs_job_context=spec["name"] == "gen_3d",
            ))

    @property
    def runner(self) -> Gen3DRunner:
        if self._runner is None:
            bin_dir, models = gen3d_dirs(self.config)
            out = Path(getattr(self.config, "documents_dir", None) or self.config.output_dir) / "gen3d"
            text_models = None
            # 맥: 굽기 전에 이 기기 Ollama 에 올라간 글 모델을 늘 내린다(통합 메모리 16GB 를 나눠 쓰지 않게 · swap.py).
            # 윈도우: 램이 모자랄 때만 내린다(11-17 · `pack_ram` — 27B 프롬프트 캐시가 램 24GB 를 쥐고 있던 일).
            try:
                from .gen3d.swap import LocalTextModels

                text_models = LocalTextModels()
            except Exception:  # noqa: BLE001
                text_models = None
            self._runner = Gen3DRunner(out, bin_dir, models, text_models=text_models,
                                       pixal3d_dir=gen3d_pixal3d_dir(self.config), view_cost_data_dir=Path(self.config.data_dir))
            self._runner.on_change = self._emit
        return self._runner

    @runner.setter
    def runner(self, value: Gen3DRunner) -> None:
        self._runner = value

    def _emit(self, gen_id: str) -> None:
        """`gen3d_stage` — 화면의 3D 무대(`ui/src/workspace/gen3dState.ts`)가 받는 모양으로.

        단계 안 비율은 실행기 칸 이름(`sub: {done, total}`)을 화면 칸(`part` · `parts`)으로 옮긴다. 남은 시간은 넣지 않는다.
        """
        if self._runner is None:
            return
        found = self._runner.get(gen_id)
        if not found:
            return
        self._maybe_finished(gen_id, found)
        publish = self.publish
        if publish is None:
            return
        stage = dict(found.get("stage") or {})
        sub = stage.pop("sub", None) or {}
        stage.pop("started_at", None)
        if sub.get("total"):
            stage["part"], stage["parts"] = int(sub.get("done") or 0), int(sub["total"])
        payload: dict[str, Any] = {
            "job_id": self._owners.get(gen_id) or f"gen3d:{gen_id}", "gen_id": gen_id,
            "state": found.get("state"), "res": found.get("res"), "stage": stage or None,
            "stages": found.get("stages") or [], "image": found.get("image"), "vram_mib": found.get("vram_mib"),
            "receipt": found.get("receipt"), "error": found.get("error"), "swap": found.get("swap"),
        }
        receipt = found.get("receipt") or {}
        if found.get("error") and receipt.get("error") == found["error"] and receipt.get("did"):
            payload["error"] = receipt["did"]
        publish("gen3d_stage", {key: value for key, value in payload.items() if value is not None})

    def result_attaches(self, gen_id: str) -> bool:
        """이 판의 결과가 끝나면 그 대화에 저절로 붙는가 — 주인 판이 있고 붙이는 문이 꽂혀 있을 때만 참."""
        return bool(self.on_finished is not None and self._owners.get(gen_id))

    def _maybe_finished(self, gen_id: str, found: dict[str, Any]) -> None:
        if str(found.get("state") or "") not in {"done", "failed"}:
            return
        owner = self._owners.get(gen_id)
        callback = self.on_finished
        if not owner or callback is None or gen_id in self._finished_sent:
            return
        self._finished_sent.add(gen_id)
        try:
            callback(owner, gen_id, found, self._intents.get(gen_id, ""))
        except Exception:  # noqa: BLE001, S110 — 붙이기가 실패해도 3D 판 · 무대 알림은 그대로 간다
            pass

    def shutdown(self) -> None:
        if self._runner is not None:
            self._runner.shutdown()

    # ── 실행 ────────────────────────────────────────────────────────────
    def _require_enabled(self) -> None:
        if not self.enabled():
            raise PermissionError("pack_disabled: 3D 생성 팩이 꺼져 있다 — sonjari_pack_request(pack=\"gen3d\", why=…) 로 사용자에게 켜 달라고 청해라(사람이 손자리 카드에서 권한을 보고 누른다 · 설정 › 팩에서 직접 켤 수도 있다). 대신 켜지 마라.")

    def submit(self, arguments: dict[str, Any]) -> str:
        """도구 · API 가 같이 쓰는 문. 그림 경로 검사 → 실행기에 넘김 → job_id."""
        self._require_enabled()
        raw = str(arguments.get("image_path") or "").strip()
        if not raw:
            raise ValueError("image_path 가 비었다")
        image = self._resolve(raw)
        if not image.is_file() or image.suffix.lower() not in IMAGE_EXT:
            raise ValueError(f"그림 파일이 아니다({', '.join(sorted(IMAGE_EXT))}) — {image}")
        export = arguments.get("export") or ["glb"]
        if isinstance(export, str):
            export = [export]
        unknown = [str(item) for item in export if str(item).lower() not in EXPORTS]
        if unknown:
            raise ValueError(f"export 는 {list(EXPORTS)} 가운데서 — 모르는 것: {unknown}")

        def _int(name: str) -> int | None:
            value = arguments.get(name)
            return None if value in (None, "") else int(value)

        extra = {key:arguments[key] for key in ("mode","tex_res") if arguments.get(key) is not None}
        if "views" in arguments:
            views=[]
            for item in arguments["views"]:
                path=self._resolve(item["image_path"])
                if not path.is_file() or path.suffix.lower() not in IMAGE_EXT:
                    raise ValueError("추가 방향 그림 오류")
                views.append((path,float(item["angle"])))
            extra["views"]=views
        return self.runner.submit(
            image, **extra, res=int(arguments.get("res") or (1024 if extra.get("mode")=="head" else 512)), model=str(arguments.get("model") or "trellis"),
            seed=_int("seed"), gpu=_int("gpu"), export=[str(item).lower() for item in export],
            size_mm=float(arguments["size_mm"]) if arguments.get("size_mm") not in (None, "") else None,
            printer=str(arguments.get("printer") or "").strip() or None, detail=str(arguments.get("detail") or "auto"),
            orientation=str(arguments.get("orientation") or "").strip() or None,
            floor_cut_mm=arguments.get("floor_cut_mm"),
            # 글자 "false" 를 참으로 읽지 않게(bool("false") 는 True)
            shape_clean=arguments.get("shape_clean") is True or str(arguments.get("shape_clean")).strip().lower() in {"1", "true", "yes", "예"},
        )

    def gen_3d(self, arguments: dict[str, Any]) -> dict[str, Any]:
        owner = str(arguments.pop("__job_id", "") or "").strip()
        intent = str(arguments.get("intent") or "").strip().lower()
        if intent and intent not in INTENTS:
            return {"ok": False, "error": f"intent 는 {list(INTENTS)} 가운데서 — 받은 것: {intent}"}
        gate = self._intent_gate(arguments, intent)
        if gate is not None:
            return gate
        try:
            job_id = self.submit(arguments)
        except Gen3DError as exc:
            return {"ok": False, "error": str(exc)}
        if intent:
            self._intents[job_id] = intent
        if owner:
            self._owners[job_id] = owner
            # 판 주인이 정해진 뒤 한 번 더 — 처음 알림은 주인 없이 나갔을 수 있다. 실행기와 같은 문(실패를 삼킨다)으로 보낸다.
            self.runner._notify(job_id)
        if self.result_attaches(job_id):
            # ★ 11-26 맥 실물(g3_20261126_230650_d6cefd): 판이 상태를 거듭 묻고 열린 사람인 탭에 browser_wait 를 걸어 걸음 12개를 태운 뒤
            #   partial 로 끝났고, 「끝나면 알려드릴게요」는 지킬 수 없는 약속이었다. 이제 끝나면 결과가 그 대화에 붙는다 — 판은 기다리지 않는다
            #   (agent `_pack_handoff` 가 첫 「아직 굽는 중」 확인 뒤 판을 접는다).
            return {"ok": True, "job_id": job_id, "result_attaches": True,
                    "instruction": "뒤에서 돈다. 끝나면 결과(파일 · 영수증 · 판 검사)가 이 대화에 저절로 붙는다 — 기다리지 말고, "
                                   "맡겼다는 것과 3D 무대에서 진행이 보인다는 것만 답해라. 걸릴 시간을 짐작해 쓰지 마라."}
        return {"ok": True, "job_id": job_id,
                "instruction": "뒤에서 돈다. gen_3d_status(job_id) 로 단계 · 영수증을 받아라 — 512 는 보통 1~3분(12GB 카드 실측)."}

    def _intent_gate(self, arguments: dict[str, Any], intent: str) -> dict[str, Any] | None:
        """손자리가 **보통 그림**(gen_image purpose=plain)으로 그린 것을 굽기 전에 — 사람이 원한 꼴을 가른다(11-26 대표 결정 2).

        11-26 맥 실물: 「캐릭터로 그려 줘」(스티커 그림 · plain) → 「3D 로」 → 흰 테두리 판에 붙은 스탠드가 나왔다(판 검사 0.71).
        판 모양은 늘 결함이 아니다(스탠드 · 키링을 원하는 사람도 있다). 그래서 막지 않고 **다음 할 일**을 돌려준다:
        figure → 같은 글로 3D 용 그림(purpose=for_3d)을 먼저 · flat → 그대로 굽기 · 없음 → 사람에게 한 줄로 묻기.
        사람이 준 사진 · 그림은 출처를 모르니 여기서 막지 않는다(굽기 전 평면 그림 눈금은 양방향 표본 n=2 라 아직 안 붙인다).

        ★ 11-27 PC 실물: 출처(purpose=plain)**만** 보고 막아, 이미 명암 · 하이라이트가 있는 피규어 렌더(mascot_eye_v2 · 명암 폭 88.4)를
          대표가 「굽자」 한 판(intent=figure)에서 `redraw_for_3d` 로 거절했다 — 모델은 그림을 다른 폴더로 복사해 기록 없이 우회했다.
          그래서 **그림 자체**도 본다(`check.shade_range` · 표본 n=43 · 평면 5장 ≤11.2 · 입체 38장 ≥26.3 · 문턱 24).
          사람이 입체를 말했고(figure) 그림이 이미 명암 있는 그림이면 그대로 굽는다. 의도를 안 말했으면 묻는 것은 그대로 —
          다만 「입체」 길이 다시 그리기 대신 그대로 굽기다. 못 재면(None) 예전대로 막는다. 평면 스티커(11-26 맥 고양이 11.2)는 계속 걸린다.
        """
        if intent == "flat":
            return None
        raw = str(arguments.get("image_path") or "").strip()
        if not raw:
            return None
        try:
            image = self._resolve(raw)
        except Exception:  # noqa: BLE001 — 경로 문제는 submit 이 같은 검사로 말한다
            return None
        made = made_by_genimage(image)
        if not made or str(made.get("purpose") or "plain") != "plain":
            return None
        from .gen3d.check import SHADE_SOLID, shade_range

        shade = shade_range(image)
        already_solid = shade is not None and shade >= SHADE_SOLID
        if intent == "figure" and already_solid:
            return None
        redraw = {"tool": "gen_image", "arguments": {"prompt": str(made.get("prompt_given") or ""), "purpose": "for_3d",
                                                     "refs": [str(image)]}}
        if already_solid:
            # 이미 입체로 그린 그림 — 「입체」 길은 다시 그리기가 아니라 그대로 굽기다(묻는 것은 그대로).
            redraw = {"tool": "gen_3d", "arguments": {"image_path": str(image), "intent": "figure"},
                      "why": f"이미 명암 있는 그림이다(명암 폭 {shade} ≥ {SHADE_SOLID:g}) — 다시 그리지 않고 그대로 굽는다"}
        if intent == "figure":
            return {"ok": False, "error": "redraw_for_3d",
                    "why": "이 그림은 보통 그림(purpose=plain)이다 — 명암 없는 평면 그림은 TRELLIS 가 판에 붙은 부조로 굽는다(TRELLIS.2#45).",
                    "next": [{"do": "입체로 굽기 전에 3D 용 그림을 먼저 그린다", **redraw},
                             {"do": "그 그림으로 gen_3d(intent=figure)"}]}
        return {"ok": False, "error": "needs_intent",
                "why": "손자리가 그린 보통 그림이라 입체로 구우면 뒤에 판이 붙을 수 있다 — 사람이 원하는 꼴에 따라 길이 다르다.",
                "next": [
                    {"if": "사람이 인형 · 피규어 · 입체를 말했다", **redraw,
                     **({} if already_solid else {"then": "그 그림으로 gen_3d(intent=figure)"})},
                    {"if": "사람이 스탠드 · 판 · 키링 · 받침대를 말했다", "tool": "gen_3d", "arguments": {"image_path": str(image), "intent": "flat"}},
                    {"if": "말에 둘 다 없다", "tool": "ask_user",
                     "question": "입체 인형으로 만들까요, 아니면 이 그림 그대로 스탠드 · 키링 같은 판 모양으로 만들까요?"},
                ]}

    def gen_3d_check(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """입력 판정의 「사실」 쪽(ADR-3D-1). 그림 경로는 만들기와 같은 검사를 지난다."""
        from .gen3d.check import check_image

        self._require_enabled()
        raw = str(arguments.get("image_path") or "").strip()
        if not raw:
            raise ValueError("image_path 가 비었다")
        image = self._resolve(raw)
        if not image.is_file() or image.suffix.lower() not in IMAGE_EXT:
            raise ValueError(f"그림 파일이 아니다({', '.join(sorted(IMAGE_EXT))}) — {image}")
        return {"ok": True, **check_image(image)}

    def gen_3d_print(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """끝난 판으로 프린트 파일만 다시(폐루프의 싼 한 바퀴)."""
        self._require_enabled()
        job_id = str(arguments.get("job_id") or "").strip()
        export = arguments.get("export")
        if isinstance(export, str):
            export = [export]
        try:
            out = self.runner.reprint(
                job_id, size_mm=float(arguments["size_mm"]) if arguments.get("size_mm") not in (None, "") else None,
                printer=str(arguments.get("printer") or "").strip() or None, detail=str(arguments.get("detail") or "auto"),
                orientation=str(arguments.get("orientation") or "").strip() or None, export=export,
                floor_cut_mm=arguments.get("floor_cut_mm"))
        except Gen3DError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **out}

    def gen_3d_prep(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """사진 손질 — 그림 경로는 만들기와 같은 검사를 지난다."""
        self._require_enabled()
        raw = str(arguments.get("image_path") or "").strip()
        if not raw:
            raise ValueError("image_path 가 비었다")
        image = self._resolve(raw)
        if not image.is_file() or image.suffix.lower() not in IMAGE_EXT:
            raise ValueError(f"그림 파일이 아니다({', '.join(sorted(IMAGE_EXT))}) — {image}")
        erase = arguments.get("erase") or []
        if isinstance(erase, dict):
            erase = [erase]
        return {"ok": True, **self.runner.prep(
            image, size=int(arguments.get("size") or 1024), grid=int(arguments.get("grid") or 16),
            crop=str(arguments.get("crop") or "").strip() or None, erase=list(erase),
            smooth=int(arguments["smooth"]) if arguments.get("smooth") not in (None, "") else 0,
            view=str(arguments.get("view") or "").strip() or None)}

    def gen_3d_views(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        job_id = str(arguments.get("job_id") or "").strip()
        found = self.runner.get(job_id)
        if found is None:
            raise ValueError(f"job_not_found: {job_id}")
        verdict = eyes.needs_eye(found.get("receipt"))
        force = str(arguments.get("force_view")).strip().lower() in {"1", "true", "yes", "예"}
        if not force and not verdict["needed"]:
            return {"ok": True, "skipped": True, "needs_eye": verdict, "hint": verdict["why"][0]}
        try:
            out = self.runner.views(job_id,
                                    source=str(arguments.get("source") or "model"),
                                    zoom=str(arguments.get("zoom") or "").strip() or None,
                                    grid=int(arguments.get("grid") or 0))
        except Gen3DError as exc:
            return {"ok": False, "error": str(exc)}
        paths = out.get("files") or [out["file"]]
        cost = eyes.view_cost(paths)
        note_view_cost = getattr(self.runner, "note_view_cost", None)
        if callable(note_view_cost):
            note_view_cost(job_id, cost)
        else:
            eyes.host_view_cost(Path(self.config.data_dir), job_id, add=cost)
        return {"ok": True, **out, "view_cost": cost}

    def gen_3d_finish(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        ops = arguments.get("ops") or [{"op": "smooth_surface"}]
        try:
            out = self.runner.finish(
                str(arguments.get("job_id") or "").strip(), ops,
                size_mm=float(arguments["size_mm"]) if arguments.get("size_mm") not in (None, "") else None,
                base=str(arguments.get("base") or "").strip() or None,
                zoom=str(arguments.get("zoom") or "").strip() or None)
        except Gen3DError as exc:
            return {"ok": False, "error": str(exc)}
        return out

    def gen_3d_blender(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        try:
            return _blender_install.tool(arguments)
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}

    def gen_3d_export(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        opts: dict[str, Any] = {}
        for key, arg, cast in (("fmt", "format", str), ("name", "name", str), ("size_m", "size_m", float),
                               ("max_faces", "max_faces", int), ("origin", "origin", str)):
            value = arguments.get(arg)
            if value not in (None, ""):
                opts[key] = cast(value)
        raw_glb = str(arguments.get("glb_path") or "").strip()
        try:
            glb_path = str(self._resolve(raw_glb)) if raw_glb else None
            return self.runner.export(str(arguments.get("job_id") or "").strip() or None, glb_path=glb_path,
                                      base=str(arguments.get("base") or "last").strip() or "last", **opts)
        except (Gen3DError, ValueError, PermissionError, FileNotFoundError) as exc:
            return {"ok": False, "error": str(exc)}

    def gen_3d_render(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        opts: dict[str, Any] = {}
        for key, cast in (("mode", str), ("look", str), ("engine", str), ("background", str), ("frames", int), ("width", int),
                          ("height", int), ("lens", float), ("azimuth", float), ("elevation", float)):
            value = arguments.get(key)
            if value not in (None, ""):
                opts[key] = cast(value)
        flag = arguments.get("transparent")
        if flag not in (None, ""):
            # 글자 "false" 를 참으로 읽지 않게(bool("false") 는 True)
            opts["transparent"] = flag if isinstance(flag, bool) else str(flag).strip().lower() in {"1", "true", "yes", "예"}
        raw_glb = str(arguments.get("glb_path") or "").strip()
        try:
            # GLB 경로는 그림 경로와 같은 검사(허용 밖 · 비밀 자리 막힘)
            glb_path = str(self._resolve(raw_glb)) if raw_glb else None
            out = self.runner.render(str(arguments.get("job_id") or "").strip() or None,
                                     glb_path=glb_path,
                                     base=str(arguments.get("base") or "last").strip() or "last", **opts)
        except (Gen3DError, ValueError, PermissionError, FileNotFoundError) as exc:
            return {"ok": False, "error": str(exc)}
        return out

    def gen_3d_split_plan(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        try:
            out = self.runner.split_plan(
                str(arguments.get("job_id") or "").strip(),
                size_mm=float(arguments["size_mm"]) if arguments.get("size_mm") not in (None, "") else None,
                orientation=str(arguments.get("orientation") or "").strip() or None)
        except Gen3DError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **out}

    def gen_3d_split(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        cuts = arguments.get("cuts")
        if isinstance(cuts, dict):
            cuts = [cuts]
        try:
            out = self.runner.split(
                str(arguments.get("job_id") or "").strip(), list(cuts or []),
                size_mm=float(arguments["size_mm"]) if arguments.get("size_mm") not in (None, "") else None,
                printer=str(arguments.get("printer") or "").strip() or None, detail=str(arguments.get("detail") or "auto"),
                orientation=str(arguments.get("orientation") or "").strip() or None,
                pin_d=float(arguments["pin_d"]) if arguments.get("pin_d") not in (None, "") else None,
                floor_cut_mm=arguments.get("floor_cut_mm"),
                attach=[arguments["attach"]] if isinstance(arguments.get("attach"), dict) else list(arguments.get("attach") or []))
        except Gen3DError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **out}

    def gen_3d_fit_test(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        try:
            out = self.runner.fit_test(
                printer=str(arguments.get("printer") or "").strip() or None,
                pin_d=float(arguments["pin_d"]) if arguments.get("pin_d") not in (None, "") else None)
        except Gen3DError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **out}

    def gen_3d_fit_set(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        if arguments.get("clearance_mm") in (None, ""):
            raise ValueError("clearance_mm 이 비었다 — 사람이 고른 틈을 넣는다")
        saved = self.runner.fit_set(float(arguments["clearance_mm"]),
                                    printer=str(arguments.get("printer") or "").strip() or None,
                                    note=str(arguments.get("note") or "")[:300])
        return {"ok": True, "saved": saved,
                "instruction": "이제 gen_3d_split 의 핀 구멍이 이 틈을 쓴다(영수증 clearance_from 에 적힌다)."}

    def _char_dir(self, arguments: dict[str, Any]) -> Path:
        self._require_enabled()
        parent = (Path(self.config.documents_dir or self.config.output_dir) / "gen3d" / "char").resolve()
        directory = (parent / arguments["char_dir"]).resolve(strict=True)
        if directory.parent != parent or not directory.is_dir():
            raise ValueError("gen3d/char 아래 캐릭터 폴더가 필요하다")
        return directory

    def char_face(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return char_tools.make_face(self._char_dir(arguments), arguments)

    def char_assemble(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return char_tools.make_stage(self._char_dir(arguments), "assemble", arguments)

    def char_hair(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return char_tools.make_stage(self._char_dir(arguments), "hair", arguments)

    def char_sway(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return char_tools.make_stage(self._char_dir(arguments), "sway", arguments)

    def char_color(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return char_tools.make_stage(self._char_dir(arguments), "color", arguments)

    def char_carve(self, arguments):
        if arguments.get("mode") == "faceparts":
            return char_tools.char_faceparts(self._char_dir(arguments), arguments)
        return char_tools.make_stage(self._char_dir(arguments),"carve",arguments)

    def char_texfix(self, arguments):
        return char_tools.make_stage(self._char_dir(arguments),"texfix",arguments)

    def char_design(self, arguments):
        from .gen3d.char import design_job, ledger
        self._require_enabled()
        parent=(Path(self.config.documents_dir or self.config.output_dir)/"gen3d"/"char").resolve()
        path=(parent/arguments["char_dir"]).resolve()
        if path.parent!=parent:
            raise ValueError("gen3d/char 아래 캐릭터 폴더가 필요하다")
        if not arguments.get("job"):
            path.mkdir(parents=True,exist_ok=True)
            if not (path/"char.json").exists():
                try:
                    ledger.from_folder(path,{})
                except FileExistsError:
                    pass
        return design_job.submit(self,self._char_dir(arguments),arguments)

    def char_sheet(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return char_tools.make_sheet(self._char_dir(arguments), arguments["cells"])

    def gen_3d_part(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """치수 부품(레시피 + 숫자) — 설계 docs/설계_3D3차_전체정리_2026-11-24.ko.md §4."""
        import time as _time
        from .gen3d.parts import RECIPES, PartError, make_part, recipe_card

        self._require_enabled()
        name = str(arguments.get("recipe") or "").strip()
        if not name:
            return {"ok": True, "recipes": [recipe_card(k) for k in RECIPES],
                    "instruction": "레시피를 고르고, 사람에게 빠진 치수를 물은 뒤 recipe · params 로 다시 부른다."}
        params = arguments.get("params") or {}
        if not isinstance(params, dict):
            return {"ok": False, "error": "params 는 {칸 이름: 숫자} 꼴"}
        out = self.runner.out_root / "parts" / f"{name}_{_time.strftime('%Y%m%d_%H%M%S')}"
        try:
            receipt = make_part(name, params, out, slice_it=bool(arguments.get("slice")),
                                printer=str(arguments.get("printer") or "").strip() or "Bambu Lab X2D")
        except PartError as exc:
            return {"ok": False, "error": str(exc), "card": recipe_card(name) if name in RECIPES else None}
        return {"ok": True, "folder": str(out), **receipt}

    def gen_3d_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._require_enabled()
        job_id = str(arguments.get("job_id") or "").strip()
        found = self.runner.get(job_id)
        if found is None:
            return {"ok": False, "error": f"job_not_found: {job_id}"}
        out: dict[str, Any] = {"ok": True, **found}
        total = (found.get("receipt") or {}).get("host_view_cost")
        out["host_view_cost"] = total if total is not None else eyes.host_view_cost(Path(self.config.data_dir), job_id)
        if found.get("state") in {"done", "failed"}:
            out["needs_eye"] = eyes.needs_eye(found.get("receipt"))
        stage = found.get("stage")
        if isinstance(stage, dict) and stage_label(stage.get("index")):
            # 무대와 같은 이름(번호에서 고름) — 로그 이름(「preprocess … BiRefNet」)을 모델이 따로 옮기지 않게.
            out["stage"] = {**stage, "label": stage_label(stage.get("index"))}
            out["stage_label"] = f"{stage_label(stage.get('index'))} ({stage.get('index')}/{len(STAGE_LABELS)})"
        if self._intents.get(job_id):
            out["intent"] = self._intents[job_id]
        if found.get("state") in {"queued", "running"} and self.result_attaches(job_id):
            out["result_attaches"] = True
        return out
