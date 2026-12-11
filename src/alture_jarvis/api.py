from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import hashlib
import json
import threading
import time
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .config import JarvisConfig, setting
from .extension_manifest import ExtensionProblem, Identifier, Version, relative_path
from .outbound import outbound_job_view
from . import host_guard, peer_guard
from . import ui_i18n
from .models import RiskLevel
from .runtime import JarvisRuntime
from .pack_models import ModelError
from .genimage.fetch import PACK_ID as GENIMAGE_PACK_ID
from .packs import PackError
from .unity_tools import is_unity_project


#: 말하기 버튼 실패 코드 → 사람 문장(2026-11-22). 화면은 「code: 문장」에서 문장만 보인다(`readableError`).
_PTT_ERRORS = {
    "mac_voice_helper_missing": "음성 도우미가 설치되지 않았습니다. 손자리를 최신 판으로 다시 설치해 주세요",
    "jarvis_busy": "지금 다른 일을 하는 중이라 말을 들을 수 없습니다. 끝난 뒤 다시 눌러 주세요",
    # 맥 음성 도우미가 돌려주는 까닭(mac_record_failed:<까닭>) — 11-22 맥미니(마이크 0개)에서 「Load failed」만 보였다.
    "no_input_device": "이 맥에 연결된 마이크가 없습니다. 에어팟이나 마이크 달린 이어폰을 연결한 뒤 다시 눌러 주세요",
    "mic_permission_denied": "마이크 사용이 허락되지 않았습니다. 시스템 설정 › 개인정보 보호 및 보안 › 마이크에서 「손자리 음성」을 켜 주세요",
    "helper_no_result": "음성 도우미가 녹음을 시작하지 못하고 멈췄습니다. 마이크가 연결돼 있는지 확인한 뒤 다시 눌러 주세요",
    "no_audio": "소리가 녹음되지 않았습니다. 마이크가 켜져 있는지 확인한 뒤 다시 눌러 주세요",
    "mac_record_stop_timeout": "녹음을 멈추지 못했습니다. 다시 눌러 주세요",
}


def ptt_error_text(raw: str) -> str:
    raw = (raw or "").strip()
    if raw.startswith("mac_record_failed:"):
        # 겉 이름(mac_record_failed)보다 도우미가 말한 속 까닭이 사람에게 쓸모 있다.
        raw = raw.split(":", 1)[1].strip()
    code = raw.split(":", 1)[0].strip() or "ptt_failed"
    human = _PTT_ERRORS.get(code)
    if human is None:
        human = f"녹음을 시작하지 못했습니다({raw})" if raw else "녹음을 시작하지 못했습니다"
    return f"{code}: {human}"


class ChatAttachment(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    mime_type: str = Field(default="application/octet-stream", max_length=120)
    data_base64: str = Field(default="", max_length=48_000_000)
    # 화면이 만든 작은 미리보기(data URL). 대화 기록에 남아 보낸 말 안에 그림으로 뜬다 — 원본은 기록에 안 남는다.
    thumbnail: str = Field(default="", max_length=400_000)
    width: int = Field(default=0, ge=0, le=100_000)
    height: int = Field(default=0, ge=0, le=100_000)


class DelegationHookTarget(BaseModel):
    client: Literal["claude_code", "codex"]
    enabled: bool = Field(strict=True)


class ConnectTarget(BaseModel):
    client: str | None = Field(default=None, min_length=1)
    config_path: str | None = None
    receipt_id: str | None = Field(default=None, min_length=1)

    def client_id(self) -> str | None:
        if self.config_path is None:
            return self.client
        if self.client != "hermes":
            raise HTTPException(status_code=422, detail="config_path_requires_hermes")
        return f"hermes:{self.config_path}"


class HermesPreview(BaseModel):
    config_path: str | None = None


class ConnectionProfile(BaseModel):
    profile_id: str = Field(min_length=1, max_length=128)


class HermesPlanChoice(BaseModel):
    match_model: bool = Field(default=False, strict=True)


class UnityProjectRequest(BaseModel):
    path: str = Field(min_length=3, max_length=1024)


class SteerRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    # MCP의 원래 과제. 반환 항목을 덧붙인 모델용 prompt와 별도로 보존한다.
    mcp_task_text: str = Field(default="", max_length=4000)
    # 모델이 읽을 인계문과 사람이 대화에서 볼 문장을 분리한다. 평소 채팅은 비워
    # 두며, Cowork 이어오기처럼 구조화된 내부 맥락이 길 때만 사용한다.
    display_prompt: str = Field(default="", max_length=500)
    # 이어오기 캡슐에서 사람이 고른 방향. 비어 있으면 평소 채팅이다. 있으면 계획 층이
    # 긴 인계문이 아니라 `display_prompt` + 방향 계약에서 요구를 뽑고, review·tasks 는
    # 읽기 전용으로 돈다(`takeover.handoff_contract`).
    handoff_direction: Literal["", "continue", "review", "tasks", "custom"] = ""
    # ★ 이어받기의 서기 기록 — **지시가 아닌 참고**(2026-11-30 W2). 요청 글(`prompt`)에 넣으면 계획 · 금지 · 지목 사이트 ·
    #   저장 위치 판정이 카드 글을 사용자 말로 읽었다(검토 1~3). 그래서 칸을 따로 두고, 에이전트의 시스템 글
    #   「참고 자료」 칸으로만 간다(`agent.run(reference=)`). 판정기들은 이 칸을 보지 않는다.
    reference: str = Field(default="", max_length=12000)
    # 빈 값 = "사용자가 지금 보고 있는 대화". 예전에는 화면마다 자기 기본값을 들고
    # 있어서(작은 HUD 는 "office-main") 같은 자비스가 두 개의 기억을 갖고 있었다.
    session_id: str = Field(default="", max_length=80)
    delivery: Literal["auto", "voice", "hybrid", "screen"] = "auto"
    speak: bool | None = Field(default=None, deprecated=True)
    # "workspace" marks a full-screen WorkspaceApp chat: the small HUD window
    # subscribes to the same broadcast socket and must not pop open for it.
    # `mcp` = 바깥 AI(Claude·Codex·Cursor)가 MCP 로 맡긴 일. 화면이 **자기가 안 만든 일**을 알아보고
    # 생각·진행을 그대로 보여 주기 위해 있다 — 이게 없으면 맡긴 일은 화면에서 통째로 안 보였다(2026-09-16).
    origin: Literal["chat", "voice", "workspace", "mcp"] = "chat"
    agent_mode: Literal["auto", "off", "browser"] = "auto"
    # 전체화면의 Cowork/Code는 모양만 다른 탭이 아니다. Code는 저장소를 먼저
    # 관찰하고 코드 역할 모델로 실행해야 하므로 요청 계약에 명시한다.
    workspace_mode: Literal["cowork", "code"] = "cowork"
    code_workspace: str = Field(default="", max_length=1000)
    # ★ 부르는 쪽이 **플레이북을 지목**한다 (2026-09-09).
    #
    #   낱말표는 하루에 세 번 샜다 — 「공고」 하나로 채용 스킬이 프리랜서 판에
    #   붙었고, 「경쟁 분석」은 트리거에 없어 안 붙었다. 클로드는 `skill_list` 로
    #   95종을 보고 고를 수 있고, 젬마도 고를 수 있다(실측 10판, 진짜 오답 0).
    #   지목이 있으면 그것을 쓰고, 없으면 지금처럼 추측한다.
    #
    #   모르는 이름은 조용히 무시한다 — 이름이 틀렸다고 판을 죽이지 않는다.
    skill: str = Field(default="", max_length=80)
    # 입력창의 「추론」 칩(2026-09-28). 비면 설정 「생각 깊이」를 따른다. auto = 보통으로 시작해 막히면 깊게.
    reasoning: Literal["", "auto", "fast", "normal", "deep"] = ""
    # 출처 도장의 「찾아보고 다시 답하기」(2026-09-30). 참이면 갈래를 추측하지 않고 에이전트로 가서,
    # 실제로 본 걸음이 있어야 답한다(`runtime.answer_grounding` 주석).
    observe: bool = False
    # ★ 측정용(2026-10-21 「밀기 켬/끔」). 거짓이면 이 판은 계획 요구로 **도중에** 모델을 밀지 않고 끝 검사만 한다(`agent.run(plan_push=)`).
    #   비면(None) 설정 `plan_push_enabled` 를 따른다. 화면 · 사람 판은 이 칸을 안 쓴다.
    plan_push: bool | None = None
    # 바깥 AI 가 맡긴 일이면 그 호스트 이름(MCP clientInfo) — 화면이 출처 색 이음선과 이름을 두른다(2026-09-30).
    caller: str = Field(default="", max_length=80)
    # 그 호스트가 어느 컴퓨터에 있나(2026-11-12) — `ssh` 면 화면이 「다른 컴퓨터의 Claude」로 적는다(`mcp_server.caller_place`).
    caller_place: str = Field(default="", max_length=40)
    # 어느 문으로 들어왔나 (2026-10-21 원격 첫 판) — "remote" 는 노트북 등에서 테일스케일로 들어온 판(`remote_gateway`).
    #   모르는 칸은 조용히 버려지므로 칸을 둬야 잡 기록(payload)에 남는다. 영수증 · 화면이 원격 판을 가른다.
    via: Literal["", "remote", "app"] = ""
    # ★ 바깥 AI 가 **코드 일**을 맡길 때의 칸 둘 (2026-10-09). 저장소(또는 그 안의 폴더)와, 끝을 가르는 확인 명령.
    #   서버가 그 저장소의 새 가지를 만들어 거기서 일하게 하고(`delegated_branch.prepare`), 과제 글에서 요구를 뽑는 대신
    #   그 명령으로 끝을 가른다. 폴더는 **이미 허락된 자리**여야 한다 — 바깥 AI 가 넘긴 경로로 범위를 넓히지 않는다.
    delegated_repo: str = Field(default="", max_length=1000)
    delegated_check: str = Field(default="", max_length=1000)
    # ★ 바깥 AI 가 밝힌 「돌려받아야 할 것」(2026-10-15 · 전략안 §55-32) — 끝난 판의 요약이 항목마다 채웠는지 확인하고,
    #   밝힌 연락처는 정제에서 뺀다(`outbound`). 잡에 그대로 남는다(payload).
    needs: list[str] = Field(default_factory=list, max_length=12)
    # ★ 바깥 AI 가 켠 「끝까지」(2026-11-15 대표 결정). 참이면 그 판의 걸음 예산을 바깥 상한(`agent_autonomous_max_steps` · 48)까지 준다
    #   (`agent._step_budget`). 무제한이 아니다. 모르는 칸은 조용히 버려지므로 칸을 둬야 잡 기록(payload)에 남는다.
    finish_all: bool = False
    # ★ 바깥 AI 가 고른 모델 자리(2026-12-07 · `sonjari_task` 의 model): "local"(이 PC 모델) · "free"(사용자가 켜 둔 무료 모델일 때만).
    #   빈 값이면 설정을 따른다. 그 밖의 값은 접수 때 버린다. 코드 일(repo · check)은 늘 local.
    model_place: str = Field(default="", max_length=16)
    attachments: list[ChatAttachment] = Field(default_factory=list, max_length=6)
    # ★ 판이 끝나면 만든 파일을 **띄울지** (2026-09-13 사용자 요청).
    #
    #   벤치가 한 번 돌 때마다 워드·엑셀 창이 열다섯 개씩 떴다. 사람이 쓰는 PC 에서
    #   그러면 일을 못 한다. 벤치는 파일이 **만들어졌는지**만 알면 되고, 그건
    #   결과의 경로와 채움 채점기로 이미 코드가 확인한다. 사람이 시킨 일은 지금처럼
    #   띄운다(기본 참) — 벤치가 끄고 들어온다.
    open_results: bool = True
    # ★ 측정 판 표시 (2026-10-19). 참이면 「막히면 내 클로드에게 넘기기」를 켜 둬도 이 판은 넘기지 않는다 — 로컬 실력을 재는
    #   판이 클로드 몫으로 부풀지 않게(2026-08-27 6/24). 이름(`bench` · `measure` …)으로도 잡지만 새 스크립트는 이 칸을 싣는다.
    measurement: bool = False
    # ★ 판 하나만 다른 모델로 (2026-10-18 · 디스코드 「@빠른」 · `/모델`). **별명**만 받는다 — 본체가 별명 표
    #   (`model_aliases.py`)로 태그를 푼다. 바깥이 아무 태그나 넘겨 모델을 올리게 하는 길은 열지 않는다.
    model_alias: str = Field(default="", max_length=12)


class ResearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(default="office-main", min_length=1, max_length=80)
    source: str = "browser_search"
    max_results: int = Field(default=5, ge=1, le=20)
    delivery: Literal["auto", "voice", "hybrid", "screen"] = "auto"
    speak: bool | None = Field(default=None, deprecated=True)


class VisionRequest(BaseModel):
    prompt: str = "이 사무실 화면에서 보이는 상황을 간단히 설명해줘."
    focus: str = "사용자가 요청한 현재 사무실 장면"
    session_id: str = Field(default="office-main", min_length=1, max_length=80)
    delivery: Literal["auto", "voice", "hybrid", "screen"] = "auto"
    speak: bool | None = Field(default=None, deprecated=True)


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    play: bool = True


class ToolRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


class NewPersonRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class ApprovalDecision(BaseModel):
    approve: bool
    #: 질문 카드(`ask_user`)에서 고른 선택지 또는 직접 적은 말. 승인 카드에는 없다.
    answer: str | None = Field(default=None, max_length=2000)


class ForgetFactRequest(BaseModel):
    """★ 모듈 수준에 둔다 (2026-09-16 밤 실측).

    `create_app` **안에서** 선언했더니 `from __future__ import annotations` 때문에 FastAPI 가 타입을
    못 풀어 본문 대신 `?request=` 쿼리로 읽었다. 그래서 「기억에 직접 넣기」·「잊기」가 **모든 요청을
    422 로 거절**했다 — 사람이 기억을 고치는 유일한 문이 조용히 닫혀 있었다.
    """

    fact_id: int = Field(ge=1)


class LearnFactRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=32)
    subject: str = Field(min_length=1, max_length=120)
    fact: str = Field(min_length=1, max_length=200)


class ContinuationDecision(BaseModel):
    action: Literal["extend_3m", "continue_task", "finish"]


class GenericJobRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any] = Field(default_factory=dict)
    risk_level: str = "L0"


class ScheduleRequest(BaseModel):
    title: str = Field(default="예약 작업", min_length=1, max_length=200)
    # 루틴 예약(아래 `routine`)은 prompt 가 없어도 된다 — 비면 스케줄러가 한 줄 설명을 만든다. 둘 다 없으면 스케줄러가 거절한다.
    prompt: str = Field(default="", max_length=12000)
    run_at: str | float | None = None
    delay_minutes: float | None = Field(default=None, gt=0, le=525600)
    session_id: str = Field(default="office-main", min_length=1, max_length=80)
    # ★ 2026-08-21: 스케줄러와 `schedule_create` 도구는 이 둘을 진작 받고 있었는데
    #   **이 모델만 안 따라왔다.** 그래서 HTTP 로는 반복 예약도, 메일 배달도 만들
    #   수가 없었다 — 기능은 있는데 문이 하나 잠겨 있던 셈이다.
    #
    #   같은 모양을 이 저장소가 여러 번 겪었다(도구는 만들었는데 카탈로그에 없음,
    #   갈래가 없음, 분류표에 없음). **새 인자를 만들면 그것을 받는 문을 전부 세어라.**
    repeat_every: str = Field(default="none", max_length=16)
    deliver_to: str | list[str] = Field(default="")
    # 2026-10-23 「루틴」 종류 — 모델 없이 레시피 주소로 받아 칸만 읽는다(`routine.py` · 전략안 §55-39).
    #   {recipe, query, region} 만. 주소 칸은 없다(있으면 스케줄러가 거절한다).
    routine: dict[str, Any] | None = None


class PresenceRequest(BaseModel):
    # 전체화면 워크스페이스가 지금 보고 있는 대화. 빈 값이면 "화면은 떠 있지만 아직
    # 어느 대화인지 모른다"는 뜻이라, 음성 답변은 지금까지처럼 팝업으로 간다.
    session_id: str = Field(default="", max_length=80)
    # 어느 **모드**로 보고 있는가. 말로 시킨 것도 같은 모드로 가야 한다 — 이게 없어서
    # Code 탭에서 말한 판이 cowork 로 돌았다(2026-08-28 실측: 말한 판 3/3 타임아웃,
    # 같은 탭에서 타이핑한 판 3/3 완료).
    workspace_mode: Literal["", "cowork", "code"] = ""
    code_workspace: str = Field(default="", max_length=1000)


class PttRequest(BaseModel):
    # 비워 둘 수 있다. F9 단축키는 본문 없이 부르고, 그때는 워크스페이스가 마지막으로
    # 알려준 대화를 이어 쓴다.
    session_id: str = Field(default="", max_length=80)


def create_app(config: JarvisConfig | None = None, *, start_services: bool = True) -> FastAPI:
    engine = None
    if setting("JARVIS_TEXT_ENGINE", "ollama").lower() == "llamacpp":
        from .engine_runtime import EngineService, configure, customer_ram_problem
        config = config or JarvisConfig.from_env()
        if not customer_ram_problem():
            configure(config)
            engine = EngineService(config)
    runtime = JarvisRuntime(config)
    recovery = None

    def start_lease_recovery():
        nonlocal recovery
        if not (Path(runtime.config.data_dir) / "engine_card_lease.json").is_file():
            return
        if recovery and recovery.thread.is_alive():
            return
        from .engine_runtime import LeaseRecovery

        def recovered():
            desktop = getattr(app.state, "desktop_engine", None)
            if desktop:
                with desktop.lock:
                    if desktop.service is None:
                        runtime.ollama_keeper.enabled = runtime.config.ollama_autostart
            else:
                runtime.ollama_keeper.enabled = runtime.config.ollama_autostart

        runtime.ollama_keeper.enabled = False
        recovery = LeaseRecovery(runtime.config.data_dir, recovered)
        recovery.thread.start()

    def stop_lease_recovery():
        if recovery:
            recovery.stop()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        with ExitStack() as cleanup:
            cleanup.callback(runtime.local_computer.stop_serving)
            if not start_services:
                yield
                return
            if engine:
                from .engine_runtime import engine_idle
                engine.can_probe = lambda: engine_idle(runtime)
                engine.start()
                cleanup.callback(engine.stop)
            else:
                desktop = getattr(app.state, "desktop_engine", None)
                # 데스크톱의 엔진 스레드가 자기 일지를 복구한다.
                cleanup.callback(stop_lease_recovery)
                if sys.platform == "win32" and not (desktop and desktop.service):
                    start_lease_recovery()
            runtime.start()
            cleanup.callback(runtime.stop)
            # 짝짓기 전용 문(8092 · pair_door.py) — 본 8091 은 127.0.0.1 에 그대로 두고 이 문만 바깥에 연다(윈도우 집 PC).
            from . import pair_door

            if pair_door.should_open(runtime.config):
                door = pair_door.PairDoor(app, host=str(runtime.config.pair_door_host or "0.0.0.0"))
                door.start()
                cleanup.callback(door.stop)
            yield

    app = FastAPI(
        title="Sonjari Local Backend",
        version="0.1.0",
        lifespan=lifespan,
    )
    # The packaged Tauri WebView uses a local custom-protocol origin. JSON
    # mutations carry X-JARVIS-TOKEN and therefore require a browser CORS
    # preflight even though the API itself only listens on loopback.
    # ── 누가 닿을 수 있나 ────────────────────────────────────────────────────
    #
    # 이 API 로 들어오면 도구를 실행하고, 브라우저를 몰고, 메일을 보낸다.
    # 그래서 바인딩을 넓히더라도(위성 갱신 때문에 넓혀야 한다) **주소로 한 번 더**
    # 거른다. 방화벽은 사람이 지우고 윈도우가 초기화하지만, 이건 코드에 박혀 있다.
    #
    # 인증이 아니다 — 인증은 토큰이 한다. 이건 **여는 범위**다. 둘 다 있어야 한다.
    extra_allowed = tuple(
        part.strip()
        for part in str(getattr(runtime.config, "api_extra_allowed_cidrs", "") or "").split(",")
        if part.strip()
    )
    if extra_allowed:
        # 뜰 때 한 번 읽어 본다. 오타면 여기서 죽는 편이, 갱신하려다 막히는 것보다 낫다.
        peer_guard.parse_networks(extra_allowed)

    @app.middleware("http")
    async def only_from_home(request: Request, call_next):  # type: ignore[no-untyped-def]
        client = request.client.host if request.client else ""
        if not peer_guard.is_allowed_for(client, request.url.path, extra_allowed):
            return JSONResponse({"detail": peer_guard.refusal(client)}, status_code=403)
        return await call_next(request)

    # ── 클로드가 쓰는 연결 프로그램의 판(2026-11-13) ─────────────────────────
    #   실측: 클로드 데스크톱 앱은 list_changed 를 받아도 도구 목록을 새로 고치지 않는다(설계_MCP도구목록_자동갱신 5-1).
    #   그래서 업데이트 뒤엔 클로드를 다시 켜야 한다 — 「다시 켜야 하나」를 짐작하지 않으려고 연결 프로그램이 매 요청에
    #   자기가 뜰 때의 판(X-Sonjari-Mcp-Build)을 붙이고, 여기서 최근 3분 안에 본 판을 적어 둔다.
    mcp_builds_seen: dict[str, float] = {}

    @app.middleware("http")
    async def note_mcp_build(request: Request, call_next):  # type: ignore[no-untyped-def]
        seen = request.headers.get("x-sonjari-mcp-build", "").strip()
        if seen and len(seen) <= 64:
            mcp_builds_seen[seen] = time.time()
        return await call_next(request)

    # ── 화면 언어 (2026-10-02 영어판 2단계) ─────────────────────────────────
    # 백엔드는 한국어로 만들고 저장한다. 화면이 영어면 **나가는 순간** 사전으로 바꾼다(ui_i18n). JSON 만 —
    # 파일·그림·스트림은 그대로 지나간다.
    ui_i18n.configure(Path(runtime.config.data_dir) / "ui_language.json")

    @app.middleware("http")
    async def ui_language_out(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        if ui_i18n.lang() != "en" or not response.headers.get("content-type", "").startswith("application/json"):
            return response
        # 빌려 주는 모델 응답은 화면 글이 아니다 — 번역 사전이 모델 답을 바꾸면 안 된다(2026-11-03 짝짓기).
        # 이사 카드의 대화 제목·인용·사용자 메모도 원문이다. 고정 안내만 작업 창에서 번역한다.
        if (request.url.path.startswith(("/v1/llm/", "/v1/home-llm/", "/v1/human-turns", "/v1/ai-moves"))
                or request.url.path == "/v1/extensions/preview"):
            return response
        body = b"".join([chunk async for chunk in response.body_iterator])  # type: ignore[attr-defined]
        headers = {key: value for key, value in response.headers.items() if key.lower() != "content-length"}
        try:
            data = json.loads(body)
        except ValueError:
            return Response(content=body, status_code=response.status_code, headers=headers)
        return JSONResponse(ui_i18n.translate_payload(data), status_code=response.status_code, headers=headers)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://tauri.localhost",
            "https://tauri.localhost",
            "tauri://localhost",
            "http://127.0.0.1:1420",
            "http://localhost:1420",
        ],
        allow_credentials=False,
        # ★ 2026-09-18: PATCH·DELETE 가 빠져 포장 앱에서 설정 저장·사람 잊기가 통째로 죽어 있었다
        #   (사전 확인에서 막혀 요청이 안 나감 — 서버 로그에도 안 남음). 라우트 메서드는 시험이 전부 찌른다.
        # ★ 2026-10-18: PUT 을 더했다(`/v1/models/aliases` · `/v1/discord/settings`). 빠지면 포장 앱에서 사전 확인에 막힌다.
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-JARVIS-TOKEN"],
        # ★ 이걸 안 적으면 화면이 **자기 앞에 온 헤더를 못 읽는다.** CORS 는 기본으로
        # 몇 가지 표준 헤더만 통과시키고 나머지는 브라우저가 가린다 — 응답은 멀쩡히
        # 도착했는데 자바스크립트에서는 null 이다. 라이브 화면(R2)이 "왜 못 찍었나"를
        # 여기로 나르므로, 빠지면 빈 화면이 이유를 말할 수 없게 된다.
        expose_headers=[
            "X-Jarvis-Frame-Url", "X-Jarvis-Frame-Title", "X-Jarvis-Frame-Age",
            "X-Jarvis-Frame-Fresh", "X-Jarvis-Frame-Reason",
            # ★ 브라우저 무대(2026-09-24). 빠지면 화면이 스트림 상태·넘겨받기를 **못 읽어** 늘 예전 스크린샷으로 떨어진다 —
            #   포장 앱은 화면(tauri.localhost)과 백엔드(127.0.0.1)가 달라 여기 적힌 헤더만 보인다. 시험이 목록을 대조한다.
            "X-Live-Status", "X-Live-Control", "X-Live-Release-In", "X-Live-Seq",
            "X-Live-Width", "X-Live-Height", "X-Live-Url", "X-Live-Generation",
            # 유니티 무대(2026-09-27). 빠지니 최소화된 창을 「받는 중…」으로 영원히 기다렸다(같은 함정, 개발 화면에서 실측).
            "X-Stage-Problem", "X-Stage-Seq", "X-Stage-Width", "X-Stage-Height", "X-Stage-Title",
        ],
    )
    # 주소 이름(Host) 거름 — DNS 리바인딩 막기(2026-11-13 · host_guard.py). 맨 마지막에 더해 **가장 바깥**에서 HTTP · 소켓 둘 다 본다.
    app.add_middleware(host_guard.HostGuard)
    app.state.jarvis = runtime
    app.state.start_lease_recovery = start_lease_recovery

    def require_token(x_jarvis_token: str = Header(default="")) -> None:
        if not runtime.config.control_token or x_jarvis_token != runtime.config.control_token:
            raise HTTPException(status_code=401, detail="invalid_control_token")

    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "service": "alture-jarvis",
            "version": "0.1.0",
            "docs": "/docs",
            "health": "/health",
        }

    @app.get("/health")
    def health() -> dict[str, Any]:
        view = runtime.health()
        desktop = getattr(app.state, "desktop_engine", None)
        service = desktop.service if desktop else engine
        if service:
            view["engine_keeper"] = service.keeper_status()
        if recovery:
            view["engine_recovery"] = recovery.status()
        if desktop and desktop.fallback_error:
            view["engine_fallback"] = desktop.fallback_error
        return view

    # ★ 11-04 보안 점검(대표 「전부 해 주라」): 아래 읽기 길 11개(설정 · 상태 · 표시 정책 · 사건 기록 · 일 목록 · 카메라 상태 ·
    #   브라우저 상태 · 브라우저 화면 그림 · 카메라 그림 · 능력 목록 · 도구 목록)는 열쇠 없이 읽혔다 — 같은 와이파이는 문지기가
    #   막았지만 이 PC 안의 다른 프로그램과 테일넷 기기는 브라우저 화면 · 카메라 그림까지 읽을 수 있었다. 이제 열쇠 필수.
    #   열쇠 없이 남는 것: / · /health · 공개 글꼴 · 짝짓기 · 기기 열쇠로 여는 /v1/llm · 정제한 일 답(/v1/jobs/{id}) ·
    #   도구 목록(/v1/tools — 이름 · 설명뿐, 아래 까닭).
    @app.get("/v1/config", dependencies=[Depends(require_token)])
    def public_config() -> dict[str, Any]:
        return runtime.config.public_dict()

    @app.get("/v1/state", dependencies=[Depends(require_token)])
    def state() -> dict[str, Any]:
        # Reconcile first: this is what the HUD polls to resync after a dropped
        # socket, so it must never report a busy state no job can leave.
        runtime.reconcile_state()
        snapshot = runtime.state.snapshot()
        return {
            "state": snapshot.state.value,
            "changed_at": snapshot.changed_at,
            "reason": snapshot.reason,
            "event_sequence": runtime.events.sequence,
            # 지금 말하면 답이 어디로 나오는지. 값이 있으면 전체화면, 비어 있으면 팝업.
            # 이걸 밖에서 볼 수 없으면 "답이 엉뚱한 데서 떴다"를 진단할 방법이 없다 —
            # 화면 두 개가 같은 방송을 듣고 각자 판단하던 것이 이번 증상의 뿌리였다.
            "workspace_session": runtime.workspace_session(),
        }

    @app.get("/v1/presentation/policy", dependencies=[Depends(require_token)])
    def presentation_policy() -> dict[str, Any]:
        policy = runtime.presentation
        return {
            "default": "auto",
            "modes": ["voice", "hybrid", "screen"],
            "short_max_chars": policy.short_max_chars,
            "short_max_sentences": policy.short_max_sentences,
            "short_max_speech_sec": policy.short_max_speech_sec,
            "visual_triggers": [
                "analysis_or_research",
                "code",
                "table",
                "links",
                "multiple_sources",
                "long_list",
                "character_length",
                "sentence_count",
                "speech_duration",
            ],
        }

    @app.get("/v1/events", dependencies=[Depends(require_token)])
    def events(after: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        return [event.to_dict() for event in runtime.events.get_since(after, limit)]

    @app.get("/v1/jobs", dependencies=[Depends(require_token)])
    def jobs(limit: int = 50, status: str = "", view: str = "full") -> list[dict[str, Any]]:
        # `view=summary` 는 목록용 — 답변 전문과 도구 걸음을 빼고 한 줄에 그릴 것만
        # 준다(`JobStore.list_job_summaries` 주석에 실측 근거). 기본값은 그대로
        # `full` 이라 이미 이 경로를 쓰는 벤치·스크립트는 아무것도 달라지지 않는다.
        if view == "summary":
            return runtime.store.list_job_summaries(limit, status)
        return runtime.store.list_jobs(limit, status)

    @app.get("/v1/jobs/{job_id}")
    def job(job_id: str, x_jarvis_token: str = Header(default="")) -> dict[str, Any]:
        found = runtime.store.get_job(job_id)
        if found is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        # ★ 바깥 AI 가 맡긴 일의 답은 **토큰 없이 읽으면 정제해서** 준다(2026-10-15 · `outbound.outbound_job_view`).
        #   MCP 연결 프로세스는 이 문을 토큰 없이 읽는다 — 옛 프로세스가 정제를 몰라도 여기서 걸린다. 화면은 토큰을 들고 읽어 원문을 본다.
        if not (runtime.config.control_token and x_jarvis_token == runtime.config.control_token):
            return outbound_job_view(found)
        return found

    # ── 그 걸음이 실제로 본 것 (2026-08-19) ──────────────────────────────────
    # 이벤트로 나가는 장부는 200자에서 잘린다(`agent._step_evidence`). 그건 옳은
    # 판단이지만 — 걸음마다 8,000자를 웹소켓으로 쏠 수는 없다 — 그 결과 화면은
    # 파일을 읽어도 **어느 파일인지조차** 몰랐다. 그래서 원문은 물어볼 때만 준다.
    #
    # 내용에 파일 본문이 그대로 실리므로 **토큰을 받는다.** 목록도 마찬가지다.
    # 지금 무엇을 하는 중인가 — MCP 호스트가 사용자에게 전할 진행(`live_progress.py`). 남은 시간 예측은 싣지 않는다.
    @app.get("/v1/jobs/{job_id}/live", dependencies=[Depends(require_token)])
    def job_live(job_id: str) -> dict[str, Any]:
        return runtime.live.snapshot(job_id)

    @app.get("/v1/jobs/{job_id}/steps", dependencies=[Depends(require_token)])
    def job_steps(job_id: str) -> dict[str, Any]:
        rows = runtime.observations.list_steps(job_id)
        return {"job_id": job_id, "count": len(rows), "items": rows}

    @app.get("/v1/jobs/{job_id}/steps/{step}", dependencies=[Depends(require_token)])
    def job_step(job_id: str, step: int) -> dict[str, Any]:
        found = runtime.observations.get(job_id, step)
        if found is None:
            # 잡이 오래돼 버려졌는지, 그 걸음이 없는지를 화면이 구별할 수 있어야
            # "안 보여 준다"와 "볼 것이 없다"를 다르게 말할 수 있다.
            known = runtime.observations.list_steps(job_id)
            raise HTTPException(
                status_code=404,
                detail="step_not_found" if known else "job_observations_expired",
            )
        return found

    # ── 그 작업이 만든 것 (R4) ───────────────────────────────────────────────
    # `outputs/` 에는 파일이 쌓이는데 목록 경로가 없었다. 자비스가 무언가를 만들어도
    # 사람이 손에 쥘 방법이 없었다 — 답변에 적힌 경로를 보고 탐색기를 직접 열어야 했다.
    @app.get("/v1/outputs", dependencies=[Depends(require_token)])
    def job_outputs(job_id: str) -> dict[str, Any]:
        try:
            return runtime.job_outputs(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/v1/outputs/file", dependencies=[Depends(require_token)])
    def job_output_file(job_id: str, path: str) -> Response:
        # 경로를 인자로 받는다. 그러니 **장부에 있는가**와 **산출물 폴더 안인가**를
        # 둘 다 본다(`runtime.job_output_file`). 하나만 보면 각각 뚫린다.
        try:
            target = runtime.job_output_file(job_id, path)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        suffix = target.suffix.lower()
        media = {
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".pdf": "application/pdf",
        }.get(suffix, "application/octet-stream")
        return Response(content=target.read_bytes(), media_type=media)

    # ★ 답이 기댄 페이지의 사진(대표사진 · 2026-10-18 대표 결정) — 손자리 앱 답 아래 출처 카드가 쓴다.
    #   사진은 `outputs/shots/<job>/` 에 있어 「만든 것」 장부(`/v1/outputs/file`)에 안 실린다(만든 것이 아니라 읽은 것이다).
    #   화면 CSP 가 `img-src 'self' data: blob:` 라 PC 경로를 `<img>` 로 못 연다 — 토큰을 들고 바이트를 받아 blob 으로 건다.
    #   경로는 **인자로 안 받는다**: 그 판 result.showcase 의 index 번째만, 그것도 그 판의 사진 자리(`showcase.shot_dir`) 안의
    #   jpg 만 준다. 기록이 고쳐졌거나 옛 판이 엉뚱한 경로를 들고 있어도 그 자리 밖은 안 나간다(경로 순회 막기).
    @app.get("/v1/jobs/{job_id}/showcase/{index}", dependencies=[Depends(require_token)])
    def job_showcase_shot(job_id: str, index: int) -> Response:
        from .showcase import shot_dir

        found = runtime.store.get_job(job_id)
        if found is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        shots = (found.get("result") or {}).get("showcase") if isinstance(found.get("result"), dict) else None
        if not isinstance(shots, list) or not 0 <= index < len(shots) or not isinstance(shots[index], dict):
            raise HTTPException(status_code=404, detail="showcase_not_found")
        raw = str(shots[index].get("path") or "")
        try:
            home = shot_dir(runtime.config.output_dir, job_id).resolve()
            target = Path(raw).resolve() if raw else None
        except (OSError, ValueError):
            target = None
        if (
            target is None
            or Path(job_id).name != job_id
            or not target.is_relative_to(home)
            or target.suffix.lower() not in {".jpg", ".jpeg"}
        ):
            raise HTTPException(status_code=404, detail="showcase_outside_shots")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="showcase_missing")
        # 끝난 판의 사진은 안 바뀐다 — 대화를 다시 열 때 또 받지 않게 이 창 안에서는 잡아 둔다.
        return Response(content=target.read_bytes(), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})

    # ★ 만든 파일을 **이 PC 의 기본 앱**으로 연다 (2026-09-17). 화면의 blob 새 창은 데스크톱 앱에서 막혔다.
    #   이 PC 에서 온 요청만 연다 — 위성·다른 기기가 부르면 **그 사람 화면이 아니라 이 PC** 에 창이 뜬다.
    # 「크롬 창 보기」 버튼 — **사람이 눌렀을 때만** 뒤에 떠 있는 창을 앞으로(2026-09-18). 온텔릭 스스로는 앞으로 안 올린다.
    @app.post("/v1/browser/show", dependencies=[Depends(require_token)])
    def browser_show(request: Request) -> dict[str, Any]:
        client = request.client.host if request.client else ""
        if client not in {"127.0.0.1", "::1", "localhost"}:
            return {"ok": False, "error": "not_this_pc"}
        return runtime.browser.present_for_human(activate=True)

    @app.post("/v1/outputs/open", dependencies=[Depends(require_token)])
    def job_output_open(body: dict[str, Any], request: Request) -> dict[str, Any]:
        client = request.client.host if request.client else ""
        if client not in {"127.0.0.1", "::1", "localhost"}:
            return {"ok": False, "error": "not_this_pc"}
        try:
            return runtime.open_job_output(str(body.get("job_id") or ""), str(body.get("path") or ""),
                                           reveal=bool(body.get("reveal")))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            return {"ok": False, "error": f"open_failed: {exc}"[:200]}

    # ★ 만든 문서를 **화면 안에서** 확인한다 (2026-09-01).
    #
    #   위의 `/file` 은 바이트를 준다. 그런데 hwpx·docx·xlsx 는 브라우저가 못
    #   그려서, 받아서 창에 띄우면 다운로드가 될 뿐이다 — 사용자가 본 그 화면이다
    #   ("미리보기도 안되고 아무것도 안되는데"). 여기서는 **글**을 준다.
    @app.get("/v1/outputs/preview", dependencies=[Depends(require_token)])
    def job_output_preview(job_id: str, path: str) -> dict[str, Any]:
        try:
            return runtime.job_output_preview(job_id, path)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── 손자리의 컴퓨터 「폴더」 칸 (12-07 · `file_browser.py`) ─────────────────────────────────────────
    # 읽기 전용 · 사람 화면 전용이다. 모델 도구 목록에 넣지 않는다(넣으면 모델이 허락 폴더 전체를 훑는다).
    # 허락 폴더 밖 · 링크 탈출 · 비밀 파일 판정은 `LocalComputerTools._resolve` 의 것을 그대로 쓴다.
    from .file_browser import FileBrowser, FileBrowserError

    file_browser = FileBrowser(runtime.local_computer, runtime.observations, runtime.config.data_dir)

    def _file_error(exc: FileBrowserError) -> HTTPException:
        return HTTPException(status_code=exc.status, detail=exc.code)

    @app.get("/v1/files/list", dependencies=[Depends(require_token)])
    def files_list(root: str, path: str = "", job_id: str = "") -> dict[str, Any]:
        try:
            return file_browser.list(root, path, job_id)
        except FileBrowserError as exc:
            raise _file_error(exc) from exc

    @app.get("/v1/files/preview", dependencies=[Depends(require_token)])
    def files_preview(root: str, path: str, job_id: str = "") -> dict[str, Any]:
        try:
            return file_browser.preview(root, path, job_id)
        except FileBrowserError as exc:
            raise _file_error(exc) from exc

    @app.post("/v1/files/open", dependencies=[Depends(require_token)])
    def files_open(body: dict[str, Any], request: Request) -> dict[str, Any]:
        client = request.client.host if request.client else ""
        if client not in {"127.0.0.1", "::1", "localhost"}:
            return {"ok": False, "error": "not_this_pc"}
        try:
            return file_browser.open_on_pc(str(body.get("root") or ""), str(body.get("path") or ""),
                                           reveal=bool(body.get("reveal")))
        except FileBrowserError as exc:
            raise _file_error(exc) from exc
        except OSError as exc:
            return {"ok": False, "error": f"open_failed: {exc}"[:200]}

    # ── 배운 것 (2026-08-24, P5) ─────────────────────────────────────────────
    #
    # ★ **사람이 볼 수 없는 기억은 고칠 수도 없다.**
    #
    # 자동 추출이 도는 순간부터 틀린 사실이 쌓인다. 틀린 사실은 영구적으로
    # 틀리고, 그것이 시스템 프롬프트에 매 턴 실려 간다. 그래서 목록과 지우기가
    # **추출과 같은 날** 있어야 한다.

    # (요청 모델 두 개는 모듈 위로 옮겼다 — `ForgetFactRequest` 주석 참고.)

    @app.get("/v1/memory/facts", dependencies=[Depends(require_token)])
    def list_facts() -> dict[str, Any]:
        """무엇을 배웠는지. **출처와 함께** 준다 — 근거 없이는 판단이 안 선다."""
        rows = runtime.memory.facts_with_sources(limit=300)
        block = runtime.memory.learned_block()
        return {
            "count": len(rows),
            "items": rows,
            # 이 중 무엇이 **매 턴 실려 가는지**도 알려 준다. 서랍에 있는 것과
            # 실제로 모델이 보는 것은 다르다(상한이 있다).
            "always_on_chars": len(block),
            "always_on_cap": runtime.memory.LEARNED_MAX_CHARS,
        }

    @app.post("/v1/memory/facts/forget", dependencies=[Depends(require_token)])
    def forget_fact(request: ForgetFactRequest) -> dict[str, Any]:
        """틀린 사실을 **덮는다.** 지우지 않는다 — 왜 바뀌었는지가 남아야 한다."""
        runtime.memory.supersede_fact(request.fact_id)
        runtime.events.publish("fact_forgotten", {"fact_id": request.fact_id})
        return {"ok": True, "forgotten": request.fact_id}

    @app.post("/v1/memory/facts", dependencies=[Depends(require_token)])
    def learn_fact(request: LearnFactRequest) -> dict[str, Any]:
        """사람이 직접 넣는다. 출처는 사람이다(`origin="manual"`)."""
        try:
            fact_id = runtime.memory.add_fact(
                kind=request.kind, subject=request.subject, fact=request.fact,
                source_message_id=0, origin="manual",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "fact_id": fact_id}

    # ── 위성 갱신 (2026-08-24) ───────────────────────────────────────────────
    #
    # 본체는 앞의 둘을 **내어 주고**, 위성은 뒤의 둘을 **부른다.** 같은 서버에
    # 넷이 다 있고 역할로 갈린다 — 두 벌로 나누면 반드시 어긋난다.
    #
    # 전부 토큰이 필요하다. 위성은 이미 본체 토큰을 갖고 있으므로 새 비밀이
    # 늘지 않는다(비밀이 하나 늘면 어긋날 자리가 하나 는다).

    @app.get("/v1/update/manifest", dependencies=[Depends(require_token)])
    def update_manifest() -> dict[str, Any]:
        return runtime.update_manifest()

    @app.get("/v1/update/payload", dependencies=[Depends(require_token)])
    def update_payload() -> Response:
        # ★ 매번 새로 만든다. 캐시하면 「본체는 새 코드인데 zip 은 어제 것」이
        #   되고, 위성에서는 **받고도 안 바뀌는** 모양으로 나타난다.
        try:
            path = runtime.update_payload_path()
        except RuntimeError as exc:
            if str(exc) == "private_update_disabled":
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            raise
        content = path.read_bytes()
        return Response(
            content=content,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="jarvis-update.zip"',
                # ★ 2026-11-16: 위성이 받은 바이트를 맞춰 볼 값. **내준 바로 그 바이트**의 해시라 매번 다시 만들어도 어긋나지 않는다.
                #   이 값 없이는 위성이 갈아치우지 않는다(runtime.update_apply) — 「모르면 안 받는다」.
                "X-Payload-SHA256": hashlib.sha256(content).hexdigest(),
            },
        )

    @app.post("/v1/update/check", dependencies=[Depends(require_token)])
    def update_check() -> dict[str, Any]:
        """(위성) 받을 게 있나 물어만 본다. 아무것도 안 바꾼다."""
        return runtime.update_check()

    @app.post("/v1/update/apply", dependencies=[Depends(require_token)])
    def update_apply() -> dict[str, Any]:
        """(위성) 사람이 눌렀다. 받아서 확인하고 교체 스크립트를 띄운다.

        ★ 이 호출의 응답은 「시작했다」이지 「됐다」가 아니다. 이 프로세스가
          곧 죽기 때문에 여기서 성공을 말할 수가 없다. 성공은 재기동 뒤
          `/health` 의 `build` 로만 확인한다.
        """
        try:
            return runtime.update_apply()
        except Exception as exc:
            if str(exc) == "private_update_disabled":
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    # ── 되돌리기 (R4) ────────────────────────────────────────────────────────
    # `undo_list` · `undo_action` 도구는 **이미 있었다.** 모델만 부를 수 있었고
    # 화면에는 버튼이 없었다 — 사람이 "방금 거 취소해줘"라고 말로 해야 했다.
    @app.get("/v1/undo", dependencies=[Depends(require_token)])
    def list_undo() -> dict[str, Any]:
        rows = runtime.store.list_undo_offers()
        return {
            "count": len(rows),
            "items": [
                {
                    "undo_id": row["undo_id"],
                    "tool": row["tool"],
                    "job_id": row["job_id"],
                    "label": row["label"],
                    # 자비스가 못 되돌리는 것도 목록에 남는다. 그때는 사람이 할 일을
                    # `manual_hint` 가 말한다 — 버튼을 숨기면 그 말도 같이 사라진다.
                    "automatic": row["automatic"],
                    "manual_hint": row["manual_hint"],
                    "what": row["handle"],
                    "created_at": row["created_at"],
                    "expires_at": row["expires_at"],
                }
                for row in rows
            ],
        }

    @app.post("/v1/undo/{undo_id}", dependencies=[Depends(require_token)])
    def run_undo(undo_id: str) -> dict[str, Any]:
        # 승인을 다시 묻지 않는다. 되돌리기는 **원래 상태로 가는 방향**이고,
        # 무거운 되돌리기는 안 쓰인다(`ToolGateway.undo` 주석과 같은 판단).
        return runtime.gateway.undo(undo_id)

    @app.get("/v1/memory/{session_id}", dependencies=[Depends(require_token)])
    def memory(session_id: str) -> dict[str, Any]:
        return runtime.memory.inspect(session_id)

    @app.get("/v1/conversations", dependencies=[Depends(require_token)])
    def conversations(limit: int = 50) -> list[dict[str, Any]]:
        return runtime.memory.list_sessions(limit=limit)

    @app.get("/v1/conversation-titles", dependencies=[Depends(require_token)])
    def conversation_titles(limit: int = 300) -> dict[str, Any]:
        """지은 대화 제목 전부 — 화면 저장소에만 있는 Claude 대화도 본체에 저장된 같은 제목을 받는다(2026-10-26)."""
        return {"items": runtime.memory.titles(limit=limit)}

    @app.post("/v1/conversations/{session_id}/auto-title", dependencies=[Depends(require_token)])
    def conversation_auto_title(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """서버에 글이 없는 대화(Claude Agent)의 첫 답이 끝났다 — 손자리가 쉴 때 내 PC 모델이 제목을 짓는다(`runtime._title_soon`).

        다 지으면 `conversation_titled` 사건이 간다. 이미 제목이 있으면(사람이 바꿨거나 지었으면) 그대로 돌려준다.
        """
        existing = runtime.memory.title_of(session_id).get("title", "")
        if existing:
            return {"scheduled": False, "title": existing}
        user = str(body.get("user") or "")[:4000]
        answer = str(body.get("answer") or "")[:4000]
        if not user.strip():
            raise HTTPException(status_code=400, detail="user 가 비어 있습니다.")
        return {"scheduled": runtime._title_soon(session_id, user, answer, force=True), "title": ""}

    @app.post("/v1/conversations/{session_id}/title", dependencies=[Depends(require_token)])
    def conversation_rename(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """사람이 대화 이름을 바꾼다 — 그 뒤로는 모델이 덮지 않는다(`MemoryStore.set_title` source=person)."""
        title = str(body.get("title") or "")
        if not runtime.memory.set_title(session_id, title, source="person"):
            raise HTTPException(status_code=400, detail="제목이 비어 있습니다.")
        saved = runtime.memory.title_of(session_id)
        runtime.events.publish("conversation_titled", {"session_id": session_id, "title": saved.get("title", "")})
        return {"ok": True, **saved}

    @app.delete("/v1/conversations/{session_id}", dependencies=[Depends(require_token)])
    def delete_conversation(session_id: str) -> dict[str, Any]:
        """대화 하나를 지운다(목록에서 사라진다). 사실 서랍은 그대로 둔다 — `MemoryStore.delete_session`."""
        removed = runtime.memory.delete_session(session_id)
        return {"ok": True, "session_id": session_id, "removed": removed}

    @app.get(
        "/v1/conversations/{session_id}/messages",
        dependencies=[Depends(require_token)],
    )
    def conversation_messages(session_id: str, limit: int = 200) -> dict[str, Any]:
        memory = runtime.memory.inspect(session_id)
        return {
            "session_id": memory["session_id"],
            "summary": memory["summary"],
            "has_summary": bool(memory["summary"]),
            "searchable_memory_count": memory["searchable_memory_count"],
            "context_window": runtime.config.ollama_num_ctx,
            "retrieval_enabled": runtime.config.memory_retrieval_enabled,
            "messages": runtime.memory.history(session_id, limit=limit),
        }

    @app.post("/v1/jobs", dependencies=[Depends(require_token)])
    def create_job(request: GenericJobRequest) -> dict[str, Any]:
        if request.kind == "chat" and "delegated" in request.payload:
            raise HTTPException(status_code=400, detail="prepared_workspace_is_internal")
        return runtime.enqueue(
            request.kind,
            request.title,
            request.payload,
            RiskLevel.parse(request.risk_level),
        )

    @app.get("/v1/ui-language", dependencies=[Depends(require_token)])
    def ui_language_get() -> dict[str, Any]:
        return {"lang": ui_i18n.lang()}

    @app.post("/v1/ui-language", dependencies=[Depends(require_token)])
    def ui_language_set(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return {"lang": ui_i18n.set_lang(str(body.get("lang") or ""))}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/v1/schedules", dependencies=[Depends(require_token)])
    def schedules(limit: int = 50, status: str = "") -> dict[str, Any]:
        return runtime.scheduler.list({"limit": limit, "status": status})

    @app.post("/v1/schedules", dependencies=[Depends(require_token)])
    def create_schedule(request: ScheduleRequest) -> dict[str, Any]:
        try:
            return runtime.scheduler.create(request.model_dump())
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/schedules/{schedule_id}/cancel", dependencies=[Depends(require_token)])
    def cancel_schedule(schedule_id: str) -> dict[str, Any]:
        try:
            return runtime.scheduler.cancel({"schedule_id": schedule_id})
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/v1/jobs/{job_id}/cancel", dependencies=[Depends(require_token)])
    def cancel_job(job_id: str) -> dict[str, Any]:
        if not runtime.store.cancel(job_id):
            raise HTTPException(status_code=409, detail="job_not_cancellable")
        runtime.events.publish("job_cancelled", {"job_id": job_id})
        return {"ok": True, "job_id": job_id}

    @app.post("/v1/jobs/{job_id}/steer", dependencies=[Depends(require_token)])
    def steer_job(job_id: str, request: SteerRequest) -> dict[str, Any]:
        """돌고 있는 작업에 사람의 말을 덧붙인다 — 다음 걸음 앞에서 모델이 읽는다(2026-09-26).
        안 돌고 있으면 409 — 화면은 그 말을 새 작업으로 보낸다."""
        outcome = runtime.steer_job(job_id, request.text)
        if not outcome.get("ok"):
            raise HTTPException(status_code=409, detail=str(outcome.get("reason") or "job_not_running"))
        return outcome

    # ── 분야 팩 (0판, 2026-09-27 · 전략안 §50) ─────────────────────────────
    # 켜고 끄는 것은 **사람이 화면에서 누른 것**이 동의다(권한을 먼저 보여 준다). 모델에게 주는 도구가 아니다.
    def _packs_view(listing: dict[str, Any]) -> dict[str, Any]:
        # 직접 넣은 팩의 스킬 가운데 못 받은 것(이름이 겹침)도 「읽지 못한 팩」에 같이 보인다 — 조용히 빠지지 않게.
        return {**listing, "problems": [*listing.get("problems", []), *getattr(runtime.skills, "pack_problems", [])]}

    @app.get("/v1/packs", dependencies=[Depends(require_token)])
    def packs_list() -> dict[str, Any]:
        return _packs_view(runtime.packs.listing())

    # 사람이 스킬팩 폴더에 폴더를 넣거나 뺀 뒤 누른다(2026-10-11). 경로를 받지 않는다 — 읽는 자리는 정해져 있다.
    @app.post("/v1/packs/rescan", dependencies=[Depends(require_token)])
    def packs_rescan() -> dict[str, Any]:
        return _packs_view(runtime.packs.rescan())

    # ── 이 PC 에 맞는 팩 권하기(2026-11-16 · 설계_팩켜기UX §4-1) — 판정만 한다. 켜는 것은 아래 enable(사람이 누름). ──
    @app.get("/v1/packs/hints", dependencies=[Depends(require_token)])
    def packs_hints(fresh: bool = False) -> dict[str, Any]:
        return runtime.pack_hints.hints(fresh=fresh)

    # 「나중에 · 무시」 — 그 팩은 다시 권하지 않는다. 켜고 끄는 것과 상관없다. `{pack_id}/{action}` 보다 먼저 둔다.
    # 「팩 켜기는 클로드에게 맡기기」(ADR-PACK-1) — **사람 쪽 문**. 도구로는 이 일을 못 한다. 켜고 끌 때 기록 · 알림.
    #   ★ `/v1/packs/{pack_id}/{action}` 보다 먼저 둔다(「delegate」를 팩 이름으로 읽지 않게).
    @app.post("/v1/packs/delegate", dependencies=[Depends(require_token)])
    def packs_delegate(body: dict[str, Any]) -> dict[str, Any]:
        on = body.get("on")
        if not isinstance(on, bool):
            raise HTTPException(status_code=400, detail="on 은 true · false")
        out = runtime.packs.set_claude_may_enable(on)
        runtime.store.add_audit("pack_delegation_changed", "packs", out)
        runtime.events.publish("pack_delegation_changed", out)
        try:
            runtime.notifications.notify("Sonjari · 팩 켜기 맡김",
                                         "이제 클로드가 대화에서 물은 뒤 팩을 바로 켭니다." if on else "팩 켜기는 다시 카드로 묻습니다.")
        except Exception:  # noqa: BLE001
            pass
        return out

    @app.post("/v1/packs/{pack_id}/dismiss_hint", dependencies=[Depends(require_token)])
    def packs_dismiss_hint(pack_id: str) -> dict[str, Any]:
        try:
            return runtime.packs.dismiss_hint(pack_id)
        except PackError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/packs/{pack_id}/{action}", dependencies=[Depends(require_token)])
    def packs_toggle(pack_id: str, action: str, fetch: bool = False) -> dict[str, Any]:
        if action not in {"enable", "disable"}:
            raise HTTPException(status_code=404, detail="unknown_action")
        # 「켜고 받기」(2026-11-16 저녁 · 설정 › 팩의 켜기 단추): 사람이 크기 · 자리를 보고 누른 것이 받기 동의다.
        # 받을 것이 남았는데 자리가 모자라면 **켜지 않는다**(켜 놓고 못 받는 팩이 되지 않게) — 507 과 상태를 그대로.
        plan: dict[str, Any] | None = None
        if action == "enable" and fetch and pack_id in runtime.packs.packs and runtime.packs.packs[pack_id].models:
            try:
                plan = runtime.pack_models.status(pack_id)
            except ModelError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            if plan.get("needs_fetch") and not plan.get("disk_ok", True):
                raise HTTPException(status_code=507, detail={**plan, "error": "not_enough_disk"})
        try:
            described = runtime.packs.set_enabled(pack_id, action == "enable")
        except PackError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if plan is not None and plan.get("needs_fetch"):
            described = {**described, "models_status": runtime.pack_models.fetch(pack_id)}
        elif action == "enable" and described.get("models"):
            # 누른 것이 동의다 — 그 자리에서 무엇을 얼마나 받는지 · 라이선스 · 디스크를 같이 돌려준다(받기는 따로 누른다).
            described = {**described, "models_status": runtime.pack_models.status(pack_id)}
        if action == "enable":
            # 다음에 이어 쓸 팩(켰거나 무시한 팩은 빠짐 · 11-16) — 화면이 한 줄로 권할지 정한다.
            described = {**described, "next_packs": runtime.packs.next_for(pack_id)}
        return described

    # ── 팩이 쓰는 모델 · 실행기 받기(2026-11-14 · 설계 §3-10) ─────────────────────
    @app.get("/v1/packs/{pack_id}/models", dependencies=[Depends(require_token)])
    def pack_models_status(pack_id: str) -> dict[str, Any]:
        try:
            return runtime.pack_models.status(pack_id)
        except ModelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/packs/{pack_id}/models/fetch", dependencies=[Depends(require_token)])
    def pack_models_fetch(pack_id: str) -> dict[str, Any]:
        if not runtime.packs.is_enabled(pack_id) and pack_id in runtime.packs.packs:
            raise HTTPException(status_code=409, detail="pack_not_enabled")
        try:
            outcome = runtime.pack_models.fetch(pack_id)
        except ModelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if outcome.get("error") == "not_enough_disk":
            raise HTTPException(status_code=507, detail=outcome)
        return outcome

    @app.post("/v1/packs/{pack_id}/models/cancel", dependencies=[Depends(require_token)])
    def pack_models_cancel(pack_id: str) -> dict[str, Any]:
        try:
            return runtime.pack_models.cancel(pack_id)
        except ModelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/packs/{pack_id}/models/leftovers/remove", dependencies=[Depends(require_token)])
    def pack_models_remove_leftovers(pack_id: str) -> dict[str, Any]:
        """이 기계용이 아닌 받아진 것(예: 맥의 윈도우 실행기)을 지운다 — 사람이 화면에서 누를 때만(11-14)."""
        try:
            outcome = runtime.pack_models.remove_leftovers(pack_id)
        except ModelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not outcome.get("ok"):
            raise HTTPException(status_code=409, detail=outcome.get("error") or "busy")
        return outcome

    # ── 3D 생성 팩(2026-11-14 · 설계 docs/설계_생성팩_3D영상_2026-11-14.ko.md §3-1) — 무대(화면)와 도구가 같은 길을 쓴다. ──
    #   그림 경로는 파일 도구와 같은 허락 범위 검사(`gen3d_tools.submit` → `local_computer._resolve`).
    #   파일 내주기는 경로를 받지 않는다: **그 판 영수증 files 에 있는 이름만**, 그 판 폴더 안에서만(`Gen3DRunner.file_for`).
    _GEN3D_MEDIA = {".glb": "model/gltf-binary", ".png": "image/png", ".webp": "image/webp",
                    ".stl": "model/stl", ".3mf": "model/3mf"}

    @app.post("/v1/gen3d/jobs", dependencies=[Depends(require_token)])
    async def gen3d_submit(request: Request) -> dict[str, Any]:
        from .gen3d.runner import Gen3DError

        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body_must_be_object")
        try:
            return {"job_id": runtime.gen3d_tools.submit(body)}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Gen3DError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, TypeError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/v1/gen3d/jobs/{job_id}", dependencies=[Depends(require_token)])
    def gen3d_job(job_id: str) -> dict[str, Any]:
        found = runtime.gen3d_tools.runner.get(job_id)
        if found is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        return found

    @app.post("/v1/gen3d/jobs/{job_id}/cancel", dependencies=[Depends(require_token)])
    def gen3d_cancel(job_id: str) -> dict[str, Any]:
        return {"cancelled": runtime.gen3d_tools.runner.cancel(job_id)}

    @app.get("/v1/gen3d/jobs/{job_id}/file/{name}", dependencies=[Depends(require_token)])
    def gen3d_file(job_id: str, name: str) -> Response:
        target = runtime.gen3d_tools.runner.file_for(job_id, name)
        if target is None or target.suffix.lower() not in _GEN3D_MEDIA:
            raise HTTPException(status_code=404, detail="file_not_in_receipt")
        return Response(content=target.read_bytes(), media_type=_GEN3D_MEDIA[target.suffix.lower()],
                        headers={"Cache-Control": "private, max-age=3600"})

    # ── MCP 서버 꽂기(2026-11-04 · 설계 docs/설계_MCP서버꽂기) — 사람만 꽂고 뺀다. 모델 도구에는 이 문이 없다. ──
    def _mcp_fail(exc: Exception) -> HTTPException:
        return HTTPException(status_code=400, detail=str(exc))

    @app.get("/v1/mcp/servers", dependencies=[Depends(require_token)])
    def mcp_servers_list() -> dict[str, Any]:
        return {"servers": runtime.mcp_hub.public_list()}

    @app.post("/v1/mcp/servers", dependencies=[Depends(require_token)])
    async def mcp_servers_add(request: Request) -> dict[str, Any]:
        """본문: `{"name": <서버 이름>, "server": {…클로드 데스크톱 mcpServers 한 칸과 같은 모양…}}`
        또는 `{"mcpServers": {…}}` 통째(붙여 넣기). 비밀로 보이는 값은 보관함으로 옮긴다."""
        from .mcp_hub import McpHubError

        body = await request.json()
        added, skipped = [], []
        items = (body.get("mcpServers") or {}) if isinstance(body, dict) and "mcpServers" in body else {
            str(body.get("name") or ""): body.get("server") or {}} if isinstance(body, dict) else {}
        for name, raw in items.items():
            try:
                runtime.mcp_hub.add_server(name, dict(raw or {}))
                added.append(name)
            except McpHubError as exc:
                skipped.append({"name": name, "why": str(exc)})
        if not added and skipped:
            raise HTTPException(status_code=400, detail="; ".join(f"{s['name']}: {s['why']}" for s in skipped))
        return {"added": added, "skipped": skipped, "servers": runtime.mcp_hub.public_list()}

    @app.post("/v1/mcp/import-claude", dependencies=[Depends(require_token)])
    def mcp_import_claude() -> dict[str, Any]:
        result = runtime.mcp_hub.import_claude_desktop()
        return {**result, "servers": runtime.mcp_hub.public_list()}

    @app.post("/v1/mcp/servers/{name}/test", dependencies=[Depends(require_token)])
    def mcp_server_test(name: str) -> dict[str, Any]:
        from .mcp_hub import McpHubError, risk_from_annotations

        try:
            tools = runtime.mcp_hub.refresh_tools(name)
        except McpHubError as exc:
            raise _mcp_fail(exc) from exc
        return {"name": name, "tools": [{"name": t["name"], "description": t.get("description", "")[:200],
                                         "risk": risk_from_annotations(t.get("annotations")).label()} for t in tools]}

    @app.post("/v1/mcp/servers/{name}/{action}", dependencies=[Depends(require_token)])
    def mcp_server_toggle(name: str, action: str) -> dict[str, Any]:
        if action not in {"enable", "disable"}:
            raise HTTPException(status_code=404, detail="unknown_action")
        if not runtime.mcp_hub.set_enabled(name, action == "enable"):
            raise HTTPException(status_code=404, detail="no_such_server")
        return {"servers": runtime.mcp_hub.public_list()}

    @app.delete("/v1/mcp/servers/{name}", dependencies=[Depends(require_token)])
    def mcp_server_remove(name: str) -> dict[str, Any]:
        if not runtime.mcp_hub.remove_server(name):
            raise HTTPException(status_code=404, detail="no_such_server")
        return {"servers": runtime.mcp_hub.public_list()}

    @app.get("/v1/packs/game/unity", dependencies=[Depends(require_token)])
    def unity_setup() -> dict[str, Any]:
        return runtime.unity_tools.setup_status()

    @app.post("/v1/packs/game/unity/project", dependencies=[Depends(require_token)])
    def unity_pick_project(request: UnityProjectRequest) -> dict[str, Any]:
        """사람이 **직접 고른** 유니티 프로젝트 폴더를 허락하고 기억한다(설정 › 권한의 「승인해 준 폴더」와 같은 장부)."""
        path = Path(request.path).expanduser()
        if not is_unity_project(path):
            raise HTTPException(status_code=400, detail="not_a_unity_project — ProjectSettings/ProjectVersion.txt 와 Assets 가 있는 폴더를 골라 주세요")
        try:
            runtime.local_computer.grant_path_by_person(str(path), "write")
        except (PermissionError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        runtime.unity_tools.remember_project(path.resolve(strict=False))
        return runtime.unity_tools.setup_status()

    @app.post("/v1/packs/game/unity/hub", dependencies=[Depends(require_token)])
    def unity_open_hub() -> dict[str, Any]:
        return runtime.unity_tools.open_hub()

    # 클로드·코덱스가 짜서 돌려 본 **초안**. 레시피로 올리는 것은 사람만 — 이 화면의 단추가 그 자리다.
    @app.get("/v1/packs/game/unity/drafts", dependencies=[Depends(require_token)])
    def unity_drafts() -> dict[str, Any]:
        return {
            "drafts": runtime.unity_tools.drafts(), "recipes": sorted(runtime.unity_tools.recipes()),
            # 화면의 「바로 시킬 수 있는 점검」 — 이름 대신 제목·쉬운 한 줄·그대로 말하면 되는 문장.
            "recipe_cards": runtime.unity_tools.recipe_cards(),
        }

    @app.post("/v1/packs/game/unity/drafts/{name}/{action}", dependencies=[Depends(require_token)])
    def unity_draft_action(name: str, action: str) -> dict[str, Any]:
        try:
            if action == "promote":
                return runtime.unity_tools.promote_draft(name)
            if action == "discard":
                return runtime.unity_tools.discard_draft(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise HTTPException(status_code=404, detail="unknown_action")

    # ── 게임 팩 2단계: 열린 에디터 · 무대 · 정기 실행 (2026-09-27) ─────────────────────
    # 전부 **사람이 누르는** 문이다. 프로젝트에 다리를 잇고 풀기, 사용 기록을 원본에 같이 보내기, 정기 실행 만들기 —
    # 모델에게 주는 도구가 아니다(스스로 도는 일감·프로젝트 설정 변경은 사람의 동의).
    def _game_pack_on() -> None:
        if not runtime.packs.is_enabled("game"):
            raise HTTPException(status_code=409, detail="pack_disabled — 설정 › 팩에서 게임 팩을 먼저 켜 주세요")

    def _allowed_project(raw: Any) -> Path:
        try:
            return runtime.unity_tools._project({"project": str(raw or "")}, write=True)  # noqa: SLF001
        except (PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/v1/packs/game/unity/editor", dependencies=[Depends(require_token)])
    def unity_editor_view() -> dict[str, Any]:
        _game_pack_on()
        return runtime.unity_tools.editor_view(stage=runtime.unity_stage)

    @app.post("/v1/packs/game/unity/editor/{action}", dependencies=[Depends(require_token)])
    def unity_editor_action(action: str, body: dict[str, Any]) -> dict[str, Any]:
        _game_pack_on()
        bridge = runtime.unity_tools.editor
        if action == "share":
            return bridge.set_share(bool(body.get("on")))
        if action in {"install", "uninstall"}:
            project = _allowed_project(body.get("project"))
            try:
                return bridge.install(project) if action == "install" else bridge.uninstall(project)
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc
        raise HTTPException(status_code=404, detail="unknown_action")

    # 유니티 창의 그림. 브라우저 무대처럼 **토큰이 있어야** 하고, 모델·기록으로 넘어가지 않는다.
    @app.get("/v1/packs/game/unity/stage", dependencies=[Depends(require_token)])
    def unity_stage_frame(after: int = 0, wait: float = 1.0, project: str = "") -> Response:
        _game_pack_on()
        frame = runtime.unity_stage.frame(after=after, wait=wait, project_hint=project)
        headers = {"Cache-Control": "no-store, max-age=0", "X-Stage-Problem": runtime.unity_stage.problem}
        if frame is None:
            return Response(status_code=204, headers=headers)
        headers.update({"X-Stage-Seq": str(frame["seq"]), "X-Stage-Width": str(frame["width"]),
                        "X-Stage-Height": str(frame["height"]), "X-Stage-Title": quote(str(frame.get("title") or "")[:300])})
        return Response(content=frame["jpeg"], media_type="image/jpeg", headers=headers)

    @app.post("/v1/packs/game/unity/stage/takeover", dependencies=[Depends(require_token)])
    def unity_stage_takeover(body: dict[str, Any]) -> dict[str, Any]:
        """「직접 하기」 — 사람이 누른 것만 유니티 창을 앞으로 가져온다."""
        _game_pack_on()
        return runtime.unity_stage.take_over(str(body.get("project") or ""))

    @app.get("/v1/packs/game/unity/schedules", dependencies=[Depends(require_token)])
    def unity_schedules() -> dict[str, Any]:
        return {"schedules": runtime.unity_schedule.listing()}

    @app.post("/v1/packs/game/unity/schedules", dependencies=[Depends(require_token)])
    def unity_schedule_add(body: dict[str, Any]) -> dict[str, Any]:
        _game_pack_on()
        try:
            return runtime.unity_schedule.add(body)
        except (PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/packs/game/unity/schedules/{schedule_id}/{action}", dependencies=[Depends(require_token)])
    def unity_schedule_action(schedule_id: str, action: str) -> dict[str, Any]:
        try:
            if action == "run":
                _game_pack_on()
                # 레시피는 수십 초 걸린다 — 화면을 붙잡지 않게 뒤에서 돌리고 목록을 다시 읽게 한다.
                threading.Thread(target=runtime.unity_schedule.run, args=(schedule_id,), daemon=True,
                                 name="ontelic-unity-schedule-now").start()
                return {"ok": True, "started": schedule_id}
            if action in {"enable", "disable"}:
                return runtime.unity_schedule.set_enabled(schedule_id, action == "enable")
            if action == "remove":
                return runtime.unity_schedule.remove(schedule_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise HTTPException(status_code=404, detail="unknown_action")

    @app.post("/v1/chat", dependencies=[Depends(require_token)])
    def chat(request: ChatRequest) -> dict[str, Any]:
        payload = request.model_dump()
        # 모델 자리는 정확히 「local」 · 「free」만 받는다. 코드 일(저장소 · 확인 명령)은 사적인 코드라 무료 클라우드로 보내지 않는다(12-07).
        if payload.get("model_place") not in ("local", "free"):
            payload["model_place"] = ""
        if request.delegated_repo.strip() or request.delegated_check.strip():
            payload["model_place"] = "local"
        alias = request.model_alias.strip()
        if alias:
            tag = runtime.model_aliases.resolve(alias)
            if not tag:
                raise HTTPException(status_code=400, detail={"code": "unknown_model_alias", "alias": alias})
            payload["model_override"] = tag   # `runtime._chat_job` 이 이 판 동안만 `pin_model` 로 묶는다
        # 프로젝트 탐색은 대화 기억과 묶인다. 잡이 실행될 때가 아니라 접수 순간의
        # 대화를 확정해야, 사용자가 그 사이 다른 대화로 옮겨도 엉뚱한 저장소를 잇지 않는다.
        payload["session_id"] = runtime.resolve_session_id(payload.get("session_id", ""))
        if request.delegated_repo.strip() or request.delegated_check.strip():
            if request.origin != "mcp":
                raise HTTPException(status_code=400, detail={"code": "delegated_fields_need_a_delegated_job"})
            from . import code_consent, delegated_branch
            try:
                folder, _ = code_consent.validate(runtime.local_computer, request.delegated_repo.strip(),
                                                  request.delegated_check.strip())
                delegated_branch.source_root(folder)
            except (ValueError, OSError) as exc:
                raise HTTPException(status_code=400, detail={"code": "delegated_repo_refused", "reason": str(exc)[:600]}) from exc
            # 판 번호가 생긴 뒤 실제 작업 자리·명령에 묶인 승인을 받는다.
            payload.update(workspace_mode="code", delegated_repo=str(folder))
            return runtime.enqueue("chat", (request.display_prompt or request.prompt)[:80], payload)
        if request.workspace_mode == "code":
            workspace = request.code_workspace.strip()
            discovery: dict[str, Any] | None = None
            if not workspace:
                found = runtime.project_discovery.discover(
                    request.prompt, session_id=payload["session_id"]
                )
                discovery = found.to_dict()
                if found.status != "resolved":
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "code_workspace_ambiguous", **discovery},
                    )
                workspace = found.workspace
            elif request.origin != "mcp":
                # ★ 사람이 **직접 고른** 폴더는 허락으로 받는다 (`admit_code_workspace` 주석).
                #   바깥 AI(MCP)가 넘긴 경로는 이 문으로 안 받는다 — 폴더를 넓히는 결정은 사람 몫이다.
                try:
                    runtime.local_computer.admit_code_workspace(workspace)
                except (ValueError, PermissionError, FileNotFoundError) as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            try:
                root = runtime.local_computer.resolve_allowed_path(
                    workspace, must_exist=True
                )
            except (ValueError, PermissionError, FileNotFoundError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not root.is_dir():
                raise HTTPException(status_code=400, detail="code_workspace_must_be_directory")
            # 모델이 UI 문자열을 재해석하지 않게 검증·정규화된 절대경로만 잡에 넣는다.
            payload["code_workspace"] = str(root)
            payload["workspace_discovery"] = discovery or {
                "status": "resolved", "workspace": str(root),
                "confidence": 1.0, "source": "explicit", "candidates": [],
            }
            runtime.project_discovery.remember(payload["session_id"], str(root))
        elif request.code_workspace.strip():
            # ★ 코워크의 프로젝트 폴더 (2026-10-30 대표 「클로드 코워크처럼 폴더를 정해 두고 오가자」). 코드 칸과 같은 문:
            #   사람이 화면에서 **직접 고른** 폴더만 허락으로 받는다. 바깥 AI(MCP)가 넘긴 경로는 받지 않는다(폴더를 넓히는 결정은 사람 몫).
            payload.pop("code_workspace", None)
            if request.origin != "mcp":
                try:
                    root = runtime.local_computer.admit_code_workspace(request.code_workspace.strip())
                except (ValueError, PermissionError, FileNotFoundError) as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                payload["project_folder"] = str(root)
        return runtime.enqueue("chat", (request.display_prompt or request.prompt)[:80], payload)

    @app.get("/v1/code/workspaces/discover", dependencies=[Depends(require_token)])
    def discover_code_workspace(query: str = "", session_id: str = "") -> dict[str, Any]:
        """UI와 평가기가 자동 선정의 후보·근거를 같은 계약으로 확인한다."""
        resolved_session = runtime.resolve_session_id(session_id)
        return runtime.project_discovery.discover(
            query, session_id=resolved_session
        ).to_dict()

    @app.post("/v1/thinking/translate", dependencies=[Depends(require_token)])
    def thinking_translate(body: dict[str, Any]) -> dict[str, Any]:
        """판이 끝난 생각 원문을 한국어로 (인수인계 H3). **일하는 중이면 거절한다** — 번역 때문에 일이 늦어지면 고장이다."""
        from .thinking_ko import translate_after

        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="text_required")
        if runtime.store.has_live_work():
            raise HTTPException(status_code=409, detail="busy")
        role = "code" if str(body.get("mode") or "") == "code" else "chat"

        def ask(prompt: str) -> str:
            return str(runtime.ollama.chat_message(prompt, role=role, think=False, temperature=0.1).get("content") or "")

        return {"ok": True, "text": translate_after(text, ask)}

    @app.post("/v1/research", dependencies=[Depends(require_token)])
    def research(request: ResearchRequest) -> dict[str, Any]:
        return runtime.enqueue("research", request.query[:80], request.model_dump())

    @app.post("/v1/vision/describe", dependencies=[Depends(require_token)])
    def describe(request: VisionRequest) -> dict[str, Any]:
        return runtime.enqueue("vision_describe", "카메라 장면 분석", request.model_dump())

    @app.get("/v1/vision/status", dependencies=[Depends(require_token)])
    def vision_status() -> dict[str, Any]:
        return runtime.vision.status()

    @app.get("/v1/browser/status", dependencies=[Depends(require_token)])
    def browser_status() -> dict[str, Any]:
        return runtime.browser.status()

    # 지금 「배우는 중」인가 (2026-10-28 · `/레시피`) — 화면이 사건을 놓쳤어도(앱을 다시 켬) 칸이 맞게 뜨게 처음 붙을 때 묻는다.
    #   입력한 글은 없다(칸 이름 · 곳만).
    @app.get("/v1/demo/state", dependencies=[Depends(require_token)])
    def demo_state() -> dict[str, Any]:
        return runtime.demo_state()

    # 자비스가 보는 화면 한 장 (R2). **읽기 전용이고, 브라우저를 띄우지 않는다.**
    #
    # 화면이 당겨 간다 — 미는 쪽이 되면 아무도 안 볼 때도 프레임을 만들게 된다.
    # 캐시를 막는 이유: 1.5초마다 같은 주소를 부르므로 웹뷰가 한 장을 붙들면
    # 화면이 그대로 멈춘 것처럼 보인다(그리고 그게 제일 알아채기 어려운 고장이다).
    #
    # 못 찍었을 때 **왜 못 찍었는지**를 헤더로 같이 보낸다. 503 만 오면 화면은
    # "브라우저가 없다"밖에 말할 수 없는데, 실제 이유는 안 떠 있음·붙기 실패·앞
    # 동작에 물림·회로 열림으로 다 다르고 사람이 할 일도 다르다.
    @app.get("/v1/browser/frame.jpg", dependencies=[Depends(require_token)])
    def browser_frame() -> Response:
        frame = runtime.browser.live_frame()
        headers = {
            "Cache-Control": "no-store, max-age=0",
            "X-Jarvis-Frame-Url": str(frame.get("url") or "")[:900],
            "X-Jarvis-Frame-Age": f"{max(0.0, time.time() - float(frame.get('at') or 0)):.2f}",
            "X-Jarvis-Frame-Fresh": "1" if frame.get("fresh") else "0",
        }
        # 제목은 한글이 흔하다. 헤더는 latin-1 이라 그대로 실으면 응답이 깨진다.
        title = str(frame.get("title") or "")[:200]
        if title:
            headers["X-Jarvis-Frame-Title"] = quote(title)
        # 이유는 **그림이 있을 때도** 보낸다. 낡은 장을 주는 경우가 그렇다 —
        # 200 이 왔다고 새 화면이라는 뜻은 아니고, 왜 못 갱신했는지는 사람이 알아야 한다.
        reason = str(frame.get("reason") or "")[:300]
        if reason:
            headers["X-Jarvis-Frame-Reason"] = quote(reason)
        jpeg = frame.get("jpeg") or b""
        if not jpeg:
            headers.setdefault("X-Jarvis-Frame-Reason", quote("no_frame"))
            return Response(status_code=503, headers=headers)
        return Response(content=jpeg, media_type="image/jpeg", headers=headers)

    @app.post("/v1/browser/start", dependencies=[Depends(require_token)])
    def browser_start() -> dict[str, Any]:
        return runtime.browser.start()

    # ── 브라우저 무대 (2026-09-24) — 화면 밖 크롬을 온텔릭 창 안에서 보고 만진다(`live_view.py`) ──────────────
    # 스크린샷(frame.jpg)과 달리 **토큰이 있어야** 한다. 사람이 넘겨받은 화면(로그인 중)이 흐르는 길이다.
    @app.get("/v1/browser/live", dependencies=[Depends(require_token)])
    def browser_live(after: int = 0, wait: float = 1.0, painted: int = 0,
                     generation: str = "", paint_ms: int = -1) -> Response:
        view = runtime.browser.live_view
        if painted:
            view.note_paint(generation, painted, paint_ms)
        frame = view.frame(after=after, wait=wait)
        state = view.status()
        headers = {
            "Cache-Control": "no-store, max-age=0",
            "X-Live-Status": str(state.get("status") or ""),
            "X-Live-Generation": str(state.get("generation") or ""),
            "X-Live-Control": "1" if state["control"]["active"] else "0",
            "X-Live-Release-In": f"{float(state['control'].get('idle_release_in') or 0):.0f}",
        }
        if frame is None or frame.get("generation") != state.get("generation"):
            return Response(status_code=204, headers=headers)
        headers.update({
            "X-Live-Seq": str(frame["seq"]),
            "X-Live-Width": f"{float(frame.get('css_width') or 0):.0f}",
            "X-Live-Height": f"{float(frame.get('css_height') or 0):.0f}",
            "X-Live-Url": quote(str(frame.get("url") or "")[:900]),
        })
        return Response(content=frame["jpeg"], media_type="image/jpeg", headers=headers)

    @app.get("/v1/browser/live/status", dependencies=[Depends(require_token)])
    def browser_live_status() -> dict[str, Any]:
        return runtime.browser.live_view.status()

    @app.post("/v1/browser/live/input", dependencies=[Depends(require_token)])
    def browser_live_input(body: dict[str, Any]) -> dict[str, Any]:
        events = body.get("events") if isinstance(body.get("events"), list) else [body]
        results = [runtime.browser.live_view.input(item) for item in events[:64]]
        failed = [item for item in results if not item.get("ok")]
        picked = next((item["select"] for item in results if item.get("select")), None)
        return {"ok": not failed, "count": len(results), "errors": [item.get("error") for item in failed][:5],
                **({"select": picked} if picked else {})}

    # 3차(2026-09-26): 브라우저 틀 — 주소·탭·알림창·파일 고르기
    @app.get("/v1/browser/live/state", dependencies=[Depends(require_token)])
    def browser_live_state() -> dict[str, Any]:
        return runtime.browser.live_view.nav_state()

    @app.post("/v1/browser/live/nav", dependencies=[Depends(require_token)])
    def browser_live_nav(body: dict[str, Any]) -> dict[str, Any]:
        return runtime.browser.live_view.navigate(str(body.get("action") or ""), str(body.get("url") or "")[:2000])

    @app.post("/v1/browser/live/tab", dependencies=[Depends(require_token)])
    def browser_live_tab(body: dict[str, Any]) -> dict[str, Any]:
        view = runtime.browser.live_view
        if str(body.get("action") or "") == "new":
            return view.new_tab(str(body.get("url") or "")[:2000])
        return view.switch_tab(str(body.get("id") or ""))

    @app.post("/v1/browser/live/dialog", dependencies=[Depends(require_token)])
    def browser_live_dialog(body: dict[str, Any]) -> dict[str, Any]:
        view = runtime.browser.live_view
        return view.displayed_action(body.get("generation"), view.answer_dialog,
                                     bool(body.get("accept")), str(body.get("text") or ""))

    @app.post("/v1/browser/live/files", dependencies=[Depends(require_token)])
    def browser_live_files(body: dict[str, Any]) -> dict[str, Any]:
        # 경로는 사람이 **온텔릭 파일 고르기 창**(Tauri `pick_upload_files`)에서 고른 것만 온다 — 화면이 경로를 지어내지 않는다.
        paths = body.get("paths") if isinstance(body.get("paths"), list) else []
        view = runtime.browser.live_view
        return view.displayed_action(body.get("generation"), view.set_files, [str(item) for item in paths])

    @app.post("/v1/browser/live/control", dependencies=[Depends(require_token)])
    def browser_live_control(body: dict[str, Any]) -> dict[str, Any]:
        view = runtime.browser.live_view
        if str(body.get("action") or "") == "take":
            return view.take_control()
        return view.release_control(str(body.get("reason") or "button")[:40])

    @app.get("/v1/slides/fonts/{rel:path}")
    def slide_font(rel: str) -> Response:
        """장표 미리보기 칸이 쓰는 앱 글꼴(2026-10-26). 장 HTML 은 글꼴을 `FONT_ORIGIN` 주소로 적는데, 미리보기 칸(iframe)은 그 주소를
        모른다 — 화면이 이 주소로 바꿔 넣는다. 목록(`fonts.json`)에 있는 글꼴 파일만 준다(OFL 글꼴 · 비밀 아님 · 토큰 없이).
        미리보기 칸은 출처 없는 문서(sandbox)라 글꼴 요청이 다른 출처로 보여 CORS 를 연다."""
        from .slides_style import FONT_ORIGIN, font_file

        path = font_file(f"{FONT_ORIGIN}/{rel}")
        if path is None:
            raise HTTPException(status_code=404, detail="font_not_listed")
        kind = "font/woff2" if path.suffix == ".woff2" else "font/ttf"
        return Response(content=path.read_bytes(), media_type=kind,
                        headers={"Access-Control-Allow-Origin": "*", "Cache-Control": "max-age=86400"})

    @app.post("/v1/slides/answer", dependencies=[Depends(require_token)])
    def slides_answer(body: dict[str, Any]) -> dict[str, Any]:
        # 장표 같이 만들기(2026-10-25): 사람이 컴퓨터 칸에서 고른 결 · 고친 이야기판 · 남긴 한마디 · 멈춤.
        from .slides import safe_title

        try:
            return runtime.local_computer.deck_inbox.post(
                str(body.get("job_id") or "")[:80], safe_title(str(body.get("title") or "")),
                str(body.get("kind") or ""), body.get("value"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/slides/photo", dependencies=[Depends(require_token)])
    def slides_photo(body: dict[str, Any], request: Request) -> dict[str, Any]:
        # 장표 사진 넣기(2026-10-25): 사람이 컴퓨터 칸의 사진 자리에 끌어다 놓은 사진. 이 PC 화면에서만 받는다.
        client = request.client.host if request.client else ""
        if client not in {"127.0.0.1", "::1", "localhost"}:
            return {"ok": False, "error": "not_this_pc"}
        try:
            return runtime.local_computer.deck_put_photo(
                str(body.get("job_id") or "")[:80], str(body.get("title") or ""), int(body.get("index") or 0),
                str(body.get("slot") or "")[:8], str(body.get("data") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/browser/live/fit", dependencies=[Depends(require_token)])
    def browser_live_fit(body: dict[str, Any]) -> dict[str, Any]:
        return runtime.browser.live_view.fit(body.get("width"), body.get("height"))

    # ★ 2026-11-12 깃허브 연결(github_link.py · 설계 docs/설계_깃허브연결_2026-11-12.ko.md) — 순서는 코드가 쥔다.
    _github_holder: dict[str, Any] = {}

    def _github() -> Any:
        if "link" not in _github_holder:
            from .github_link import GithubLink

            _github_holder["link"] = GithubLink(runtime.config.github_dir)
        return _github_holder["link"]

    @app.get("/v1/github/status", dependencies=[Depends(require_token)])
    async def github_status() -> dict[str, Any]:
        return await asyncio.to_thread(_github().status)

    @app.post("/v1/github/install", dependencies=[Depends(require_token)])
    async def github_install() -> dict[str, Any]:
        try:
            return {"ok": True, **(await asyncio.to_thread(_github().install))}
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 — 받기 실패(인터넷 · 방화벽)는 카드에 까닭으로
            return {"ok": False, "error": f"download_failed: {type(exc).__name__}"}

    @app.post("/v1/github/login/start", dependencies=[Depends(require_token)])
    async def github_login_start() -> dict[str, Any]:
        return await asyncio.to_thread(_github().login_start)

    @app.get("/v1/github/login/poll", dependencies=[Depends(require_token)])
    async def github_login_poll() -> dict[str, Any]:
        return await asyncio.to_thread(_github().login_poll)

    @app.post("/v1/github/logout", dependencies=[Depends(require_token)])
    async def github_logout() -> dict[str, Any]:
        return await asyncio.to_thread(_github().logout)

    @app.get("/v1/google/status", dependencies=[Depends(require_token)])
    def google_status(verify: bool = False) -> dict[str, Any]:
        return runtime.google.status(verify=verify)

    @app.post("/v1/google/oauth/start", dependencies=[Depends(require_token)])
    def google_oauth_start() -> dict[str, Any]:
        try:
            return runtime.google.start_oauth()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/v1/google/picker/start", dependencies=[Depends(require_token)])
    def google_picker_start() -> dict[str, Any]:
        """드라이브에서 파일 고르기 (인수인계 H4) — 기본 브라우저에서 Google 이 고르는 화면을 띄운다."""
        try:
            return runtime.google.start_picker()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/v1/google/picker/files", dependencies=[Depends(require_token)])
    def google_picker_files() -> dict[str, Any]:
        return {"files": runtime.google.picked_files()}

    @app.get("/v1/computer/status", dependencies=[Depends(require_token)])
    def computer_status() -> dict[str, Any]:
        return runtime.local_computer.status()

    @app.get("/v1/vision/snapshot.jpg", dependencies=[Depends(require_token)])
    def vision_snapshot() -> Response:
        frame = runtime.vision.latest_jpeg()
        if not frame:
            raise HTTPException(status_code=503, detail="camera_frame_unavailable")
        return Response(content=frame, media_type="image/jpeg")

    @app.post("/v1/ui/presence", dependencies=[Depends(require_token)])
    def workspace_presence(request: PresenceRequest) -> dict[str, Any]:
        # 화면이 살아 있다는 것과 무엇을 보고 있는지를 주기적으로 알린다. 음성으로 시킨
        # 답이 전체화면에 붙을지 작은 팝업으로 뜰지가 이 한 줄에서 갈린다.
        return runtime.note_workspace_presence(
            request.session_id, request.workspace_mode, request.code_workspace
        )

    def _ptt_call(call: Any) -> dict[str, Any]:
        """말하기 버튼이 실패하면 까닭 문장을 돌려준다(2026-11-22 맥 「Load failed」).
        잡지 않은 예외는 500 이 되는데, 그 응답에는 CORS 머리가 붙지 않아 웹뷰가 본문을 못 읽고
        「Load failed」만 보였다 — 도우미가 없다는 진짜 까닭(mac_voice_helper_missing)이 사람에게 닿지 않았다."""
        try:
            return call()
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=ptt_error_text(str(error))) from error

    @app.post("/v1/voice/ptt/toggle", dependencies=[Depends(require_token)])
    def ptt_toggle(request: PttRequest | None = None) -> dict[str, Any]:
        # Preferred over start/stop: the runtime decides which one this press
        # means, so the caller can never disagree with the state machine.
        #
        # `session_id` is optional so the F9 hotkey (which sends no body) keeps
        # working; it inherits whichever conversation the workspace last named.
        return _ptt_call(lambda: runtime.ptt_toggle(request.session_id if request else ""))

    @app.get("/v1/voice/level", dependencies=[Depends(require_token)])
    def voice_level() -> dict[str, Any]:
        """듣는 동안 화면이 짧게 물어보는 소리 크기(0~1) — 「내 말을 듣고 있구나」 파형의 재료(2026-09-30)."""
        return runtime.recorder.level()

    @app.post("/v1/voice/ptt/start", dependencies=[Depends(require_token)])
    def ptt_start(request: PttRequest | None = None) -> dict[str, Any]:
        return _ptt_call(lambda: runtime.ptt_start(request.session_id if request else ""))

    @app.post("/v1/voice/ptt/stop", dependencies=[Depends(require_token)])
    def ptt_stop() -> dict[str, Any]:
        return _ptt_call(runtime.ptt_stop)

    @app.post("/v1/tts", dependencies=[Depends(require_token)])
    def tts(request: TTSRequest) -> dict[str, Any]:
        return runtime.enqueue("tts", "F1 음성 합성", request.model_dump())

    # /v1/tools 는 열쇠 없이 둔다(11-04): 도구 이름 · 설명뿐이고, 이미 떠 있는 클로드 연결 프로세스(옛 코드)가 열쇠 없이 읽는다 —
    #   잠그면 클로드 앱을 다시 켜기 전까지 열린 세션들이 손자리 세부 도구를 잃는다. 새 연결 코드는 열쇠를 싣는다.
    @app.get("/v1/tools")
    def tools() -> list[dict[str, Any]]:
        return runtime.gateway.list_tools()

    # 영수증(`receipt.py`) — 이번 주 손자리가 대신 읽은 양. 판 기록에서 세므로 토큰 없이는 안 준다.
    @app.get("/v1/receipt", dependencies=[Depends(require_token)])
    def weekly_receipt(days: int = 7) -> dict[str, Any]:
        from .receipt import weekly

        return weekly(runtime.store, days=days)

    # 첫 화면 영수증 카드의 「이미지로 저장」 — 화면이 그린 PNG 를 결과물 폴더의 고정 칸에 쓴다(경로는 받지 않는다).
    @app.post("/v1/receipt/image", dependencies=[Depends(require_token)])
    def weekly_receipt_image(body: dict[str, Any]) -> dict[str, Any]:
        import base64
        import binascii

        from .receipt import save_image

        try:
            data = base64.b64decode(str(body.get("png_base64") or ""), validate=True)
        except (binascii.Error, ValueError):
            return {"ok": False, "error": "bad_base64"}
        return save_image(runtime.config.documents_dir, data)

    # 서기 카드(`scribe.py`) — 대화 기록에서 뽑은 것이라 토큰 없이는 안 준다.
    # 설정 › 서기 — 프로젝트 목록(체크로 고름) · 훅 상태 · 카드 수. 대화 본문은 안 준다.
    @app.get("/v1/scribe/status", dependencies=[Depends(require_token)])
    def scribe_status() -> dict[str, Any]:
        return runtime.scribe_status()

    @app.get("/v1/scribe/story", dependencies=[Depends(require_token)])
    def scribe_story(session: str = "", limit: int = 30) -> dict[str, Any]:
        return runtime.scribe_story(session=session, limit=limit)

    # ── 할 수 있는 일 (R5) ───────────────────────────────────────────────────
    #
    # 도구 102개(L0 35 · L1 53 · L2 14)와 사이트 레시피와 아는 사이트가 전부 코드
    # 안에만 있었다. **쓸 수 있다는 걸 모르면 없는 기능과 같다.**
    #
    # 셋을 한 번에 주는 이유: 화면이 세 번 왕복할 이유가 없고, 세 목록은 같은 질문
    # ("자비스는 무엇을 할 수 있나")의 세 면이라 따로 낡으면 안 된다.
    # ── 첫 실행: 진단 · 모델 추천 · 받기 · 적용 (전략안 §43, P1·P2) ────────────────
    from .model_setup import SetupService

    setup_service = SetupService(
        runtime.config,
        publish=runtime.events.publish,
        patch_settings=runtime.settings.patch,
    )
    # 대화로 「그림 읽기 켜 줘」를 받는 쪽(`runtime.self_talk`)이 화면과 **같은 손**으로 바꾸게 잇는다(2026-10-20).
    runtime.setup_service = setup_service

    # ── 모델이 그래픽카드 밖으로 새면 빠른 모델로 (2026-10-30 대표 결정 · `model_fallback`) ──────────────────
    from . import model_fallback as _model_fallback
    from .model_catalog import by_key as _catalog_by_key, by_tag as _catalog_by_tag, text_only_key as _text_only_key

    def _installed_tags() -> set[str]:
        try:
            tags = setup_service._get(f"{setup_service.base_url}/api/tags") or {}
        except Exception:  # noqa: BLE001 — 못 물으면 안 깔린 것으로 본다(바꾸지 않는다)
            return set()
        names: set[str] = set()
        for row in tags.get("models") or []:
            name = str((row or {}).get("name") or "")
            names |= {name, name.removesuffix(":latest")}
        return names

    def _fast_tag() -> str:
        model = _catalog_by_key(_model_fallback.FAST_KEY)
        return model.ollama_tag if model is not None else ""

    def _is_fast(tag: str) -> bool:
        # ★ 11-11 비트 사다리: 3.6 4비트도 「빠른 모델」이다(램 부스트로 올린다) — 2비트 하나만 보면 4비트로 넘긴 뒤 판마다 다시 넘긴다.
        from .ram_boost import BOOST_LADDER

        fast = {_model_fallback.FAST_KEY, *BOOST_LADDER}
        found = _catalog_by_tag(tag)
        return (found is not None and found.key in fast) or _text_only_key(tag) in fast

    def _tag_of(key: str) -> str:
        model = _catalog_by_key(key)
        return model.ollama_tag if model is not None else ""

    from . import gpu_mode as _gpu_mode

    if not setup_service.is_satellite:
        # 램 부스트(2026-11-11) — 윈도우에서만. 맥은 통합 메모리라 해당 없다.
        _booster = None
        installer = getattr(runtime, "ollama_installer", None)
        if os.name == "nt" and installer is not None:
            from .ram_boost import Booster as _Booster

            _booster = _Booster(
                installer=installer, service=setup_service, data_dir=runtime.config.data_dir,
                audit=lambda event, payload: runtime.store.add_audit(event, str(payload.get("job_id") or ""), payload),
            )
        runtime.ram_booster = _booster
        runtime.model_fallback = _model_fallback.Fallback(
            service=setup_service, config=runtime.config, data_dir=runtime.config.data_dir,
            installed=_installed_tags, fast_tag=_fast_tag, is_fast=_is_fast, booster=_booster,
            tag_of=_tag_of, gpu_mode=lambda: _gpu_mode.read_mode(runtime.config.data_dir),
        )

    # ── 업데이트 뒤 「바뀐 것 · 이미 되는 것」 (2026-10-20 대표 · `whats_new`) ──────────────────────
    from . import whats_new as _whats_new

    def _whats_new_version() -> str:
        from . import msix as _msix_for_notes

        # 스토어 패키지면 그 판 번호. 패키지 밖(이 PC 같은 개발 · 운영 PC)은 판 번호가 없어 「바뀐 것」이 한 번도 안 떴다
        # (2026-10-27 대표) → 글이 있는 가장 높은 판을 쓴다. 새 판 글이 들어오면 다음 시작 때 한 번 뜬다.
        return _msix_for_notes.package_version() or _whats_new.newest_version()

    @app.get("/v1/whats-new", dependencies=[Depends(require_token)])
    def whats_new_status(lang: str = "ko") -> dict[str, Any]:
        from . import setup_state as _setup_state

        try:
            done = bool((_setup_state.read(runtime.config.data_dir) or {}).get("completed"))
        except Exception:  # noqa: BLE001 — 못 읽으면 막 깐 사람으로 보지 않는다(한 줄을 한 번 더 보는 쪽이 낫다)
            done = True
        return _whats_new.status(runtime.config.data_dir, _whats_new_version(), setup_done=done,
                                 lang="en" if lang == "en" else "ko")

    @app.post("/v1/whats-new/seen", dependencies=[Depends(require_token)])
    def whats_new_seen(body: dict[str, Any]) -> dict[str, Any]:
        version = str(body.get("version") or "") or _whats_new_version()
        return _whats_new.mark_seen(runtime.config.data_dir, version)

    # ── 「쓰는 법」 쇼 (2026-10-27 대표 · `usage_show`) — 아직 안 본 사람에게 한 번 ──────────────────
    from . import usage_show as _usage_show

    @app.get("/v1/usage-show", dependencies=[Depends(require_token)])
    def usage_show_status() -> dict[str, Any]:
        from . import setup_state as _setup_state

        try:
            done = bool((_setup_state.read(runtime.config.data_dir) or {}).get("completed"))
        except Exception:  # noqa: BLE001 — 못 읽으면 마법사를 마친 사람으로 본다(소개를 한 번 더 보는 쪽이 낫다)
            done = True
        return _usage_show.status(runtime.config.data_dir, setup_done=done)

    @app.post("/v1/usage-show/seen", dependencies=[Depends(require_token)])
    def usage_show_seen() -> dict[str, Any]:
        return _usage_show.mark_seen(runtime.config.data_dir)

    @app.get("/v1/setup/profile", dependencies=[Depends(require_token)])
    def setup_profile(fresh: bool = False) -> dict[str, Any]:
        return setup_service.profile(fresh=fresh)

    @app.get("/v1/setup/recommendation", dependencies=[Depends(require_token)])
    def setup_recommendation() -> dict[str, Any]:
        return setup_service.recommendation()

    # ── 짝짓기 — 이 맥(자식) ↔ 집 PC(부모) (설계_짝짓기_모델자리 순서 2 · 3 · 2026-11-03) ──────────────────────────
    from . import pairing as _pairing
    from .config import build_id as _build_id
    from .messaging.credentials import default_store as _secret_store
    from .ollama import shared_verify as _shared_verify

    # 넘기는 길(`_relay`)이 쓸 인증서 설정을 처리 고리 밖에서 미리 한 번 만든다 — 첫 요청이 고리 위에서 그 값을 치르지 않게(11-16).
    threading.Thread(target=_shared_verify, name="relay-verify-warm", daemon=True).start()

    # ★ 찾기 답(hello)은 0.35초 안에 와야 한다 — 맥은 같은 네트워크 254곳을 그 시간으로 훑는다. 그래픽카드 재기(`profile`)는 30초마다
    #   다시 재고 nvidia-smi 를 불러 그보다 길다(11-03 맥미니: 앱 안 찾기가 빈 목록). 이름은 한 번 재서 쥐고, 재는 동안은 빈 칸으로 답한다.
    _gpu_label: dict[str, Any] = {}

    def _measure_gpu_label() -> None:
        try:
            cards = (setup_service.profile() or {}).get("gpus") or []
            card = cards[0] if cards else {}
            _gpu_label["value"] = f"{card.get('name') or ''} {round(float(card.get('vram_total_gb') or 0))}GB".strip() if card else ""
        except Exception:  # noqa: BLE001 — 찾기 답이 그래픽카드 때문에 실패하면 안 된다
            _gpu_label["value"] = ""

    def _pair_info() -> dict[str, Any]:
        if "value" not in _gpu_label and not _gpu_label.get("started"):
            _gpu_label["started"] = True
            threading.Thread(target=_measure_gpu_label, name="pair-gpu-label", daemon=True).start()
        return {"name": _pairing.this_name(), "version": _build_id(), "gpu": str(_gpu_label.get("value") or "")}

    pair_host = _pairing.PairingHost(runtime.config.data_dir, publish=runtime.events.publish, info=_pair_info)
    runtime.pair_host = pair_host

    def _lends_models() -> bool:
        """모델을 빌려 줄 수 있는 손자리인가 — 자기도 남의 모델을 빌리는 중이면 아니다."""
        return str(runtime.config.jarvis_role).lower() != "satellite" and not _pairing.read_home(runtime.config.data_dir)

    @app.get("/v1/pair/hello")
    def pair_hello() -> dict[str, Any]:
        return {**pair_host.hello(), "accepting": _lends_models()}

    @app.post("/v1/pair/request")
    def pair_request(request: Request, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if not _lends_models():
            return {"ok": False, "error": "not_a_home_pc"}
        body = body or {}
        client = request.client.host if request.client else ""
        return pair_host.request(str(body.get("name") or ""), str(body.get("device_id") or ""), peer=client)

    @app.post("/v1/pair/confirm")
    def pair_confirm(body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        done = pair_host.confirm(str(body.get("request_id") or ""), str(body.get("code") or ""))
        if done.get("ok"):
            # 이 기기가 처음에 쓸 모델 — 집 PC 가 지금 쓰는 것(그 뒤 고르기는 이 기기 몫).
            done["home_model"] = runtime.config.model_for("chat")
            done["home_ctx"] = int(runtime.config.ollama_num_ctx or 0)
        return done

    @app.get("/v1/pair/pending", dependencies=[Depends(require_token)])
    def pair_pending() -> dict[str, Any]:
        return {"requests": pair_host.pending()}

    @app.post("/v1/pair/reject", dependencies=[Depends(require_token)])
    def pair_reject(body: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"ok": pair_host.reject(str((body or {}).get("request_id") or ""))}

    @app.get("/v1/pair/devices", dependencies=[Depends(require_token)])
    def pair_devices() -> dict[str, Any]:
        return {"devices": pair_host.devices()}

    @app.post("/v1/pair/revoke", dependencies=[Depends(require_token)])
    def pair_revoke(body: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"ok": pair_host.revoke(str((body or {}).get("device_id") or ""))}

    #: 빌려 주는 Ollama 길 — 대화 · 목록 · 상태만. 받기 · 지우기 · 만들기는 집 PC 에서 사람이 한다.
    _LLM_PATHS = frozenset({"api/chat", "api/generate", "api/tags", "api/ps", "api/show", "api/version", "api/embed", "api/embeddings"})

    def _relay_failure_words(exc: BaseException) -> str:
        """붙지 못한 까닭을 사람 말로(12-03) — 맥 화면 · 과제 결과에 그대로 실린다."""
        import httpx

        if isinstance(exc, httpx.ConnectError):
            return "모델 서버(Ollama)가 꺼져 있거나 켜지는 중입니다"
        if isinstance(exc, httpx.TimeoutException):
            return "모델 서버(Ollama)가 제때 답하지 않았습니다(모델을 올리는 중이거나 멈춤)"
        if isinstance(exc, (httpx.ReadError, httpx.RemoteProtocolError)):
            return "모델 서버(Ollama)가 답하다 연결을 끊었습니다(그 사이 모델이 내려졌거나 다시 켜지는 중)"
        return "모델 서버(Ollama)에 닿지 못했습니다"

    async def _home_busy_baking(base: str, body: bytes) -> Response | None:
        """이 PC 가 굽는 중이고 부른 모델이 카드에 없으면 올리지 않고 그렇다고 답한다(503) — 아니면 None(그대로 넘긴다).

        ★ 2026-12-03 저녁: 굽는 중에 맥이 빌리러 오면 그 요청이 27B(13GB)를 굽기 카드에 도로 올리고, 굽기 쪽이 다시 내리며
          맥의 요청이 끊겼다(`upstream_unreachable: ReadError`). 이미 올라와 있으면 올릴 일이 없으니 그대로 쓴다.
        """
        from .pack_ram import heavy_busy, outside_heavy

        if not heavy_busy():
            return None
        from .engine_bridge import BRIDGE_URL
        if base == BRIDGE_URL:
            # 작업 중 플래그가 올라오면 아직 살아 있는 다리에도 새 추론을 맡기지 않는다.
            return JSONResponse({"error": "home_busy: 집 PC가 굽는 동안 글 엔진이 카드를 비웁니다.",
                                 "busy": outside_heavy()}, status_code=503)
        try:
            wanted = str((json.loads(body or b"{}") or {}).get("model") or "")
        except Exception:  # noqa: BLE001
            wanted = ""
        same = getattr(type(runtime.ollama), "_same_model", None)
        try:
            import httpx

            async with httpx.AsyncClient(verify=_shared_verify(), timeout=3.0) as probe:  # 인증서 설정은 공유(11-16)
                listed = (await probe.get(f"{base}/api/ps")).json().get("models") or []
            names = [str(item.get("name") or item.get("model") or "") for item in listed]
            if wanted and any((same(name, wanted) if callable(same) else name == wanted) for name in names):
                return None
        except Exception:  # noqa: BLE001 — 못 보면 「안 올라와 있다」 쪽으로 — 올려서 굽기와 다투지 않는다
            pass
        return JSONResponse({"error": "home_busy: 집 PC 가 지금 그래픽카드로 굽는 중(3D · 영상 · 그림 등)이라 모델을 올리지 않습니다 — "
                                      "굽기가 끝나면 다시 맡겨 주세요",
                             "busy": outside_heavy()}, status_code=503)

    async def _relay(method: str, url: str, headers: dict[str, str], body: bytes,
                     on_done: Any = None, *, connect_timeout: float = 10.0, give_up: bool = True) -> Response | None:
        """give_up=False 면 붙지 못했을 때 None(다음 길을 두드리라는 뜻) — 붙은 뒤의 실패는 그대로 돌려준다.

        ★ 2026-11-16 「위성이 미치게 느리다」의 뿌리: 여기서 `httpx.AsyncClient()` 를 맨몸으로 만들면 **요청마다 인증서 묶음을
          다시 읽는다**(truststore 가 걸린 운영 PC 에서 따로 재면 0.18초, 본체 안에서는 py-spy 로 4~5초 걸려 있는 것을 세 번 잡음).
          그 일은 처리 고리 위에서 동기로 돌아서, 그동안 짝짓기 문 전체가 멈춘다 — 맥의 대화 글자 흐름 · 연결 확인까지.
          실측: PC 안 `127.0.0.1:8092/v1/pair/hello` 가 30초마다 4~8초(같은 순간 8091 은 0.03초) · 맥 연결 확인 3초 제한 실패.
          10-04 에 `ollama.py` 는 `shared_verify()` 로 고쳤는데 이 길만 빠져 있었다(사고 Q 와 같은 모양). 주소는 전부 http 다.
        """
        import httpx

        client = httpx.AsyncClient(verify=_shared_verify(),
                                   timeout=httpx.Timeout(connect=connect_timeout, read=None, write=60.0, pool=10.0))
        try:
            upstream = await client.send(client.build_request(method, url, headers=headers, content=body), stream=True)
        except Exception as exc:  # noqa: BLE001
            await client.aclose()
            if not give_up:
                return None
            if on_done:
                on_done(False)
            # ★ 12-03 저녁: 맥이 받은 것은 `upstream_unreachable: ReadError` 뿐이라 사람에겐 고장처럼만 읽혔다. 무슨 일인지 한 줄을 붙인다
            #   (앞부분 낱말은 그대로 — 기계가 가르는 자리).
            return JSONResponse({"error": f"upstream_unreachable: {type(exc).__name__} — {_relay_failure_words(exc)}"},
                                status_code=502)

        async def chunks():  # type: ignore[no-untyped-def]
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()
                if on_done:
                    on_done(upstream.status_code < 400)

        keep = {k: v for k, v in upstream.headers.items() if k.lower() == "content-type"}
        return StreamingResponse(chunks(), status_code=upstream.status_code, headers=keep)

    @app.api_route("/v1/llm/{path:path}", methods=["GET", "POST"])
    async def llm_for_paired(path: str, request: Request) -> Response:
        """짝지은 기기에게 이 PC 의 Ollama 를 빌려 준다(기기 토큰). Ollama 자체는 네트워크에 열지 않는다."""
        device = pair_host.verify(request.headers.get("x-sonjari-device", ""))
        if not device:
            return JSONResponse({"error": "not_paired"}, status_code=401)
        if path not in _LLM_PATHS or not _lends_models():
            return JSONResponse({"error": "not_allowed"}, status_code=403)
        base = str(runtime.config.ollama_base_url).rstrip("/")
        # 짝지은 기기의 대화 · 생성도 「모델을 쓰는 중」으로 센다 — 서기 · 데우기가 그 사이에 끼어들지 않게(11-08).
        speaks = path in ("api/chat", "api/generate")
        body = await request.body()
        from .engine_bridge import BRIDGE_URL

        if base == BRIDGE_URL and path in ("api/embed", "api/embeddings"):
            from .code_index import CodeIndex
            from .pack_ram import heavy_busy

            try:
                selected = json.loads(body).get("model", "")
            except (ValueError, AttributeError):
                selected = ""
            if not CodeIndex.EMBED_MODEL or selected not in (CodeIndex.EMBED_MODEL, CodeIndex.EMBED_MODEL + ":latest"):
                return JSONResponse({"error": "이 엔진에서는 지정된 임베딩 모델을 골라 주세요."}, status_code=400)
            embed_base = CodeIndex.EMBED_BASE_URL.rstrip("/")
            if not embed_base or embed_base == BRIDGE_URL:
                return JSONResponse({"error": "임베딩 서버가 설정되지 않았습니다."}, status_code=503)
            if heavy_busy():
                return JSONResponse({"error": "home_busy: 굽는 동안 임베딩 모델을 올리지 않습니다."}, status_code=503)
            base = embed_base
        if speaks:
            busy = await _home_busy_baking(base, body)
            if busy is not None:
                return busy
        note = getattr(runtime.ollama, "note_outside_call", None)
        if speaks and callable(note):
            note()
        if path == "api/chat" and base == BRIDGE_URL:
            # 맥 앞부분을 기억해 두면 엔진 판이 바뀐 뒤에도 PC 가 쉬는 틈에 데워 디스크에 남긴다(12-07 · `ollama.note_remote_front`).
            remember = getattr(runtime.ollama, "note_remote_front", None)
            if callable(remember):
                try:
                    await asyncio.to_thread(remember, json.loads(body or b"{}"))
                except Exception:  # noqa: BLE001 — 데워 두기는 덤이다
                    pass
        done = (lambda _ok: note()) if speaks and callable(note) else None
        return await _relay(request.method, f"{base}/{path}",
                            {"Content-Type": request.headers.get("content-type", "application/json")}, body,
                            on_done=done)

    # 이 맥 쪽 — 모델 호출을 집 PC 로 넘기는 길(이 기기 안에서만). 토큰은 여기서만 붙인다.
    _home_token: dict[str, str] = {}
    _home_route: dict[str, Any] = {"via": "", "lan_down_until": 0.0}

    def _ordered_home_routes(home: dict[str, Any]) -> list[tuple[str, str]]:
        routes = _pairing.home_routes(home)
        if len(routes) > 1 and time.monotonic() < float(_home_route.get("lan_down_until") or 0):
            routes = [row for row in routes if row[0] != "lan"] + [row for row in routes if row[0] == "lan"]
        return routes

    def _token_for_home() -> str:
        if "value" not in _home_token:
            try:
                _home_token["value"] = str(_secret_store().read(_pairing.SECRET_TARGET) or "")
            except Exception:  # noqa: BLE001
                _home_token["value"] = ""
        return _home_token["value"]

    @app.api_route("/v1/home-llm/{path:path}", methods=["GET", "POST"])
    async def llm_to_home(path: str, request: Request) -> Response:
        client = request.client.host if request.client else ""
        if not peer_guard.is_loopback(client):
            return JSONResponse({"error": "loopback_only"}, status_code=403)
        home = _pairing.read_home(runtime.config.data_dir)
        token = _token_for_home()
        if not home or not token:
            return JSONResponse({"error": "not_paired"}, status_code=409)
        if path not in _LLM_PATHS:
            return JSONResponse({"error": "not_allowed"}, status_code=403)
        # ★ 11-04 대표: 「Satellite 면 클로드 · 손자리가 이어지듯 한몸으로 보이게」 — 연결 띠의 구슬은 **실제로 부를 때만** 간다.
        #   대화 · 생성 부르기만 알린다(목록 · 상태 묻기는 꾸밈 움직임이 된다). 끝나면 돌아오는 구슬.
        speaks = path in ("api/chat", "api/generate")
        if speaks:
            runtime.events.publish("home_llm_call", {"phase": "start"})
        done = (lambda ok: runtime.events.publish("home_llm_call", {"phase": "end", "ok": ok})) if speaks else None
        headers = {"Content-Type": request.headers.get("content-type", "application/json"), "X-Sonjari-Device": token}
        body = await request.body()
        # ★ 11-04 밖에서도 쓰기 §2-3: 집 와이파이 길을 먼저(빠름), 안 닿으면 테일넷 길. 와이파이가 안 닿았으면 1분은 맨 뒤로 미룬다
        #   (카페에서 집 사설 주소로 매번 붙어 보며 기다리지 않게). 어느 길로 갔는지는 연결 띠의 한 단어가 된다.
        #   붙지 못한 길은 on_done 을 부르지 않으니(give_up=False → None) 끝 알림은 답한 길에서 한 번만 난다.
        routes = _ordered_home_routes(home)
        for index, (via, address) in enumerate(routes):
            last = index == len(routes) - 1
            answer = await _relay(request.method, f"http://{address}/v1/llm/{path}", headers, body, on_done=done,
                                  connect_timeout=10.0 if last else 2.5, give_up=last)
            if answer is None:
                if via == "lan":
                    _home_route["lan_down_until"] = time.monotonic() + 60.0
                continue
            if via == "lan":
                _home_route["lan_down_until"] = 0.0
            _home_route["via"] = via if answer.status_code < 500 else ""
            return answer
        if done:
            done(False)
        _home_route["via"] = ""
        return JSONResponse({"error": "upstream_unreachable"}, status_code=502)

    _pending_pair: dict[str, Any] = {}

    @app.get("/v1/pair/home", dependencies=[Depends(require_token)])
    def pair_home() -> dict[str, Any]:
        home = _pairing.read_home(runtime.config.data_dir)
        return {"paired": bool(home), "home": {**{k: home.get(k) for k in ("name", "gpu", "address", "paired_at")},
                                               "outside": bool(home.get("tailnet_address"))} if home else None,
                "waiting_code": bool(_pending_pair), "lends_models": _lends_models()}

    @app.post("/v1/pair/discover", dependencies=[Depends(require_token)])
    async def pair_discover(body: dict[str, Any] | None = None) -> dict[str, Any]:
        home = _pairing.read_home(runtime.config.data_dir)
        address = str((body or {}).get("address") or "").strip()
        me = await asyncio.to_thread(_tailnet.status)
        peers = [peer["dns_name"] for peer in me.get("peers") or [] if peer.get("online") and peer.get("dns_name")] \
            if me.get("state") == "Running" else []
        found = await _pairing.discover(remembered=str(home.get("address") or ""), extra=[address] if address else [],
                                        tailnet_peers=peers)
        return {"found": [row for row in found if row["name"] != _pairing.this_name()]}

    @app.post("/v1/pair/start", dependencies=[Depends(require_token)])
    def pair_start(body: dict[str, Any] | None = None) -> dict[str, Any]:
        import httpx

        body = body or {}
        address = str(body.get("address") or "").strip()
        if not address:
            return {"ok": False, "error": "no_address"}
        try:
            answer = httpx.post(f"http://{address}/v1/pair/request", timeout=5.0,
                                json={"name": _pairing.this_name(), "device_id": _pairing.device_id(runtime.config.data_dir)}).json()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"unreachable: {type(exc).__name__}"}
        if not answer.get("ok"):
            return {"ok": False, "error": str(answer.get("error") or "refused")}
        _pending_pair.clear()
        _pending_pair.update({"address": address, "request_id": answer["request_id"],
                              "name": str(body.get("name") or ""), "gpu": str(body.get("gpu") or "")})
        return {"ok": True, "expires_in": answer.get("expires_in")}

    @app.post("/v1/pair/finish", dependencies=[Depends(require_token)])
    def pair_finish(body: dict[str, Any] | None = None) -> dict[str, Any]:
        import httpx

        from . import model_place

        if not _pending_pair:
            return {"ok": False, "error": "no_request"}
        try:
            answer = httpx.post(f"http://{_pending_pair['address']}/v1/pair/confirm", timeout=5.0,
                                json={"request_id": _pending_pair["request_id"], "code": str((body or {}).get("code") or "")}).json()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"unreachable: {type(exc).__name__}"}
        if not answer.get("ok"):
            if answer.get("error") in {"closed", "no_request"}:
                _pending_pair.clear()
            return {"ok": False, "error": str(answer.get("error") or "refused"), "tries_left": answer.get("tries_left")}
        try:
            _secret_store().write(_pairing.SECRET_TARGET, str(answer["token"]))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"keychain: {type(exc).__name__}"}
        _home_token["value"] = str(answer["token"])
        _pairing.save_home(runtime.config.data_dir, {
            "address": _pending_pair["address"], "name": str(answer.get("home_name") or _pending_pair.get("name") or ""),
            "gpu": str(answer.get("home_gpu") or _pending_pair.get("gpu") or ""), "device_id": answer.get("device_id"),
            "home_model": str(answer.get("home_model") or ""), "home_ctx": int(answer.get("home_ctx") or 0),
            "paired_at": int(time.time()),
        })
        _pending_pair.clear()
        model_place.forget_cache(runtime.config)
        done = model_place.set_place(runtime.config, "home_pc", extra_live=[runtime.ollama_installer])
        runtime.events.publish("model_place_changed", done)
        return {**done, "ok": True}

    @app.post("/v1/pair/forget", dependencies=[Depends(require_token)])
    def pair_forget() -> dict[str, Any]:
        from . import model_place

        _pairing.forget_home(runtime.config.data_dir, _secret_store())
        _home_token.clear()
        model_place.forget_cache(runtime.config)
        if not model_place.home_url(runtime.config):
            model_place.set_place(runtime.config, "this_pc", extra_live=[runtime.ollama_installer])
        else:
            model_place.apply(runtime.config)
        runtime.events.publish("model_place_changed", model_place.view(runtime.config))
        return {"ok": True, **model_place.view(runtime.config)}

    # ── 밖에서도 쓰기 — 테일스케일 체크 목록 (설계_밖에서도쓰기_테일스케일_2026-11-04 §2-2 · §3 · §8) ───────────────
    # 단계는 백엔드가 정하고(`tailnet.plan`) 두 화면은 그 stage 만 그린다. 맥이 집 PC 에 자기 상태를 보고하고 집 PC 상태를 받아
    # 두 손자리 창이 같은 진행을 보여 준다. 사람 몫: 설치 누르기 · 로그인. 나머지(같은 계정 맞춰 보기 · 문 열기 · 밖 길 기억)는 손자리.
    from . import pair_door as _pair_door
    from . import tailnet as _tailnet

    _outside_reports: dict[str, dict[str, Any]] = {}   # 집 PC: 기기별 마지막 보고
    _serve_state: dict[str, Any] = {"running": False, "error": ""}

    def _tailnet_side(me: dict[str, Any] | None) -> dict[str, Any]:
        me = me or {}
        return {"installed": bool(me.get("installed")), "state": str(me.get("state") or ""),
                "tailnet_id": str(me.get("tailnet_id") or ""), "dns_name": str(me.get("dns_name") or "")}

    def _door_state(me: dict[str, Any], mac: dict[str, Any] | None) -> dict[str, Any]:
        """집 PC: 문(8092)이 테일넷에 나가 있나. 두 기기가 같은 테일넷에서 켜져 있으면 스스로 연다(§2-2 ④ · 사람 몫 없음)."""
        if not _pair_door.should_open(runtime.config) or me.get("state") != "Running":
            return {"open": False, "error": ""}
        if _tailnet.door_served():
            _serve_state["error"] = ""
            return {"open": True, "error": ""}
        same = bool(mac) and mac.get("state") == "Running" and mac.get("tailnet_id") == me.get("tailnet_id")
        if same and not _serve_state["running"]:
            _serve_state["running"] = True

            def open_door() -> None:
                try:
                    done = _tailnet.serve_door()
                    _serve_state["error"] = "" if done.get("ok") else str(done.get("error") or "serve_failed")
                finally:
                    _serve_state["running"] = False

            threading.Thread(target=open_door, name="tailnet-serve-door", daemon=True).start()
        return {"open": False, "error": _serve_state["error"]}

    @app.post("/v1/pair/outside")
    def pair_outside(request: Request, body: dict[str, Any] | None = None) -> Any:
        """집 PC: 짝지은 기기가 자기 테일스케일 진행을 알리고 집 PC 것을 받는다(기기 열쇠 · 짝짓기 문으로도 열림)."""
        device = pair_host.verify(request.headers.get("x-sonjari-device", ""))
        if not device:
            return JSONResponse({"error": "not_paired"}, status_code=401)
        body = body or {}
        mac = _tailnet_side(body.get("me"))
        _outside_reports[str(device.get("device_id") or "")] = {**mac, "reached": bool(body.get("reached")),
                                                                "name": str(device.get("name") or ""), "at": time.time()}
        me = _tailnet.status()
        door = _door_state(me, mac)
        # 같은 계정인지는 열쇠가 있는 기기에만 알려 준다(찾기 답 hello 에는 싣지 않는다).
        return {"pc": _tailnet_side(me), "door_open": door["open"], "serve_error": door["error"]}

    def _home_side_status(home: dict[str, Any]) -> dict[str, Any]:
        """맥(자식): 내 상태 + 집 PC 상태로 단계를 정한다. 마지막 단계(⑤)에서는 테일넷 길로 실제로 붙어 보고 기억한다."""
        import httpx

        me = _tailnet.status()
        token = _token_for_home()
        reached = bool(home.get("tailnet_address"))
        answer: dict[str, Any] | None = None
        for via, address in _ordered_home_routes(home):
            try:
                answer = httpx.post(f"http://{address}/v1/pair/outside", timeout=4.0 if via == "lan" else 8.0,
                                    json={"me": _tailnet_side(me), "reached": reached},
                                    headers={"X-Sonjari-Device": token}).json()
                break
            except Exception:  # noqa: BLE001 — 다음 길
                continue
        pc = answer.get("pc") if isinstance(answer, dict) and isinstance(answer.get("pc"), dict) else None
        if pc is not None:
            pc = {**pc, "serve_error": str(answer.get("serve_error") or "")}
        door_open = bool(answer.get("door_open")) if isinstance(answer, dict) else False
        done = _tailnet.plan(me, pc, door_open=door_open, reached=reached)
        if done["stage"] == "reach" and pc and pc.get("dns_name"):
            target = f"{pc['dns_name']}:{_pairing.PAIR_PORT}"
            try:
                ok = httpx.get(f"http://{target}/v1/llm/api/version", timeout=8.0,
                               headers={"X-Sonjari-Device": token}).status_code == 200
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                _pairing.save_home(runtime.config.data_dir, {**home, "tailnet_address": target})
                home = _pairing.read_home(runtime.config.data_dir)
                done = _tailnet.plan(me, pc, door_open=door_open, reached=True)
        started = bool(home.get("outside_started")) or bool(home.get("tailnet_address"))
        return {"role": "mac", **done, "other_name": str(home.get("name") or ""), "pc_answered": answer is not None,
                "offer": not started and not home.get("outside_later"), "later": bool(home.get("outside_later")),
                "started": started}

    @app.get("/v1/outside/status", dependencies=[Depends(require_token)])
    def outside_status() -> dict[str, Any]:
        home = _pairing.read_home(runtime.config.data_dir)
        if home:
            return _home_side_status(home)
        # 집 PC(부모): 가장 최근에 보고한 기기와 맞춰 본다. 아무도 시작하지 않았으면 체크 목록을 안 띄운다.
        me = _tailnet.status()
        recent = sorted(_outside_reports.values(), key=lambda row: row.get("at") or 0)
        if not recent or time.time() - float(recent[-1].get("at") or 0) > 900:
            return {"role": "pc", "stage": "idle", "reason": "", "pc": _tailnet_side(me), "mac": None,
                    "door_open": _tailnet.door_served() if me.get("state") == "Running" else False}
        mac = recent[-1]
        door = _door_state(me, mac)
        done = _tailnet.plan(mac, {**me, "serve_error": door["error"]}, door_open=door["open"], reached=bool(mac.get("reached")))
        return {"role": "pc", **done, "other_name": str(mac.get("name") or ""), "door_open": door["open"]}

    @app.post("/v1/outside/step/{step}", dependencies=[Depends(require_token)])
    def outside_step(step: str) -> dict[str, Any]:
        """사람이 누른 단추. 페이지 주소는 돌려주기만 하고 여는 것은 화면이 한다(디스코드 연결 화면과 같다)."""
        home = _pairing.read_home(runtime.config.data_dir)
        if step in {"start", "later"}:
            if home:
                _pairing.save_home(runtime.config.data_dir, {**home, "outside_started": step == "start",
                                                             "outside_later": step == "later"})
            return {"ok": True}
        if step == "install":
            return {"ok": True, "url": _tailnet.install_page()}
        if step == "login":
            return _tailnet.login()
        if step == "switch_account":
            return _tailnet.login(force=True)
        if step == "turn_on":
            return _tailnet.turn_on()
        if step == "recheck":
            return {"ok": True}
        return {"ok": False, "error": "unknown_step"}

    # ── 모델 자리 — 이 맥 / 집 PC (설계_짝짓기_모델자리 순서 1 · 2026-11-03) ───────────────────────────────
    def _jobs_running() -> bool:
        try:
            return any(str(row.get("status") or "") in {"running", "queued"} for row in runtime.store.list_jobs(limit=20))
        except Exception:  # noqa: BLE001 — 못 읽으면 쉬는 것으로 본다(자리 바꾸기를 막지 않는다)
            return False

    def _home_models() -> dict[str, Any]:
        """집 PC 에 깔린 모델 — 집 PC Ollama 에 직접 묻는다(짝짓기 순서 3 에서 집 PC 손자리를 거치게 바뀐다)."""
        from . import model_place
        import httpx

        url = model_place.home_url(runtime.config)
        if not url:
            return {"reachable": False, "models": []}
        try:
            answer = httpx.get(f"{url}/api/tags", timeout=12.0)
            answer.raise_for_status()   # 중계가 502 로 답하면 닿지 않은 것이다
            tags = answer.json().get("models") or []
        except Exception as exc:  # noqa: BLE001
            # 밖에서 「PC not found」 의 까닭을 한 줄로(§2-3) — 테일넷 길을 기억한 기기만.
            paired = _pairing.read_home(runtime.config.data_dir) or {}
            why = _tailnet.why_not_found(_tailnet.status(), str(paired.get("tailnet_address") or "")) if paired else ""
            return {"reachable": False, "models": [], "error": type(exc).__name__, "why": why}
        if not isinstance(tags, list):
            tags = []
        # 대화 모델만 · 집 PC 기본 모델 표시(11-04 대표: 임베딩 · 그림 부품 · 시험 별칭이 섞여 있었다)
        return {"reachable": True, "via": str(_home_route.get("via") or ""),
                "models": model_place.home_rows(tags, model_place.home_default_model(runtime.config))}

    def _apply_place_when_idle() -> None:
        from . import model_place

        def wait_then_apply() -> None:
            while _jobs_running():
                time.sleep(2.0)
            model_place.apply(runtime.config)
            runtime.ollama_installer.base_url = runtime.config.ollama_base_url
            runtime.events.publish("model_place_changed", model_place.view(runtime.config))

        threading.Thread(target=wait_then_apply, name="model-place-apply", daemon=True).start()

    @app.get("/v1/model-place", dependencies=[Depends(require_token)])
    def model_place_view(home_models: bool = True) -> dict[str, Any]:
        from . import model_place

        return {**model_place.view(runtime.config),
                "satellite": str(runtime.config.jarvis_role).lower() == "satellite",
                **({"home": _home_models()} if home_models else {})}

    @app.post("/v1/model-place", dependencies=[Depends(require_token)])
    def model_place_set(body: dict[str, Any] | None = None) -> dict[str, Any]:
        """자리를 바꾼다 — **다시 켜지 않고** 다음 모델 호출부터. 일하는 중이면 파일만 적고 그 일이 끝난 뒤 얹는다."""
        from . import model_place

        place = str((body or {}).get("place") or "")
        if _jobs_running():
            if place not in model_place.PLACES:
                return {"ok": False, "error": "unknown_place"}
            if place == "home_pc" and not model_place.home_url(runtime.config):
                return {"ok": False, "error": "no_home_pc"}
            data = model_place.read(runtime.config.data_dir)
            data["place"] = place
            model_place._write(runtime.config.data_dir, data)
            _apply_place_when_idle()
            return {"ok": True, "pending": True, **model_place.view(runtime.config)}
        done = model_place.set_place(runtime.config, place, extra_live=[runtime.ollama_installer])
        if done.get("ok"):
            runtime.events.publish("model_place_changed", done)
        return {**done, "pending": False}

    @app.post("/v1/model-place/home-model", dependencies=[Depends(require_token)])
    def model_place_home_model(body: dict[str, Any] | None = None) -> dict[str, Any]:
        """집 PC 모델 가운데 이 기기가 쓸 것. 집 PC 사용자의 선택은 바꾸지 않는다."""
        from . import model_place

        body = body or {}
        tag = str(body.get("tag") or "")
        listed = {row["tag"] for row in _home_models().get("models") or []}
        if tag and listed and tag not in listed:
            return {"ok": False, "error": "not_on_home_pc"}
        done = model_place.set_home_model(runtime.config, tag, int(body.get("num_ctx") or 0))
        if done.get("ok"):
            runtime.events.publish("model_place_changed", done)
        return done

    @app.get("/v1/setup/models", dependencies=[Depends(require_token)])
    def setup_models() -> dict[str, Any]:
        return {**setup_service.models(), "source": runtime.config.model_source}

    @app.post("/v1/setup/benchmark", dependencies=[Depends(require_token)])
    def setup_benchmark(body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        if body.get("skip_wizard") is True:
            return setup_service.benchmark(body.get("model_key"), body.get("num_ctx"), skip_wizard=True)
        if body.get("retune") is True:
            return setup_service.benchmark(body.get("model_key"), body.get("num_ctx"), retune=True)
        return setup_service.benchmark(body.get("model_key"), body.get("num_ctx"))

    # ── 컨텍스트 상한 — 이 PC 에서 올려 보고 잰다 (2026-09-23) ─────────────────────
    # 마법사(처음 적용할 때)와 제품 화면(모델 고르개)이 같은 문을 쓴다. 재는 데 몇 분 걸려 뒤에서 돌고,
    # 칸마다 `setup_context_probe` 이벤트로 알린다. 끝나면 `setup_context_measured`.
    from .model_setup import read_ceilings

    context_probe: dict[str, Any] = {"thread": None}

    def _busy() -> bool:
        # 재는 동안 모델을 내렸다 올린다 — 도는 일이 있으면 그 일이 죽는다.
        return any(runtime.store.list_job_summaries(20, status) for status in ("running", "queued"))

    # ── 컨텍스트 감시 (2026-09-23 제품 요청) — 30분마다 **보기만** 한다(nvidia-smi 한 번, 모델은 안 건드림).
    #    모델 카드에 붙은 프로그램이 잴 때와 달라지면 `context_watch` 이벤트 → 화면이 모델 칩에 작은 점을 찍는다.
    from .context_watch import assess as _watch_assess

    context_watch_state: dict[str, Any] = {"last": None}
    context_watch_gate = threading.Lock()

    def _watch_first() -> dict[str, Any]:
        """감시 루프가 아직 한 번도 안 돌았을 때의 첫 값 — **한 번만** 재서 둔다.

        ★ 2026-10-07: 루프는 30분 뒤에야 처음 돈다. 그 전에는 `/v1/setup/context` 가 불릴 때마다 `nvidia-smi` 를 두 번씩 돌렸고
          (결과를 두지 않았다), 마법사는 컨텍스트 상한을 재는 동안 이 주소를 **1초마다** 부른다. 카드가 바쁘면 `nvidia-smi` 가
          느려져 호출이 겹쳐 쌓인다. 이미 재는 호출이 있으면 기다리지 않고 「모름」을 준다 — 다음 물음이 둔 값을 받는다.
        """
        if not context_watch_gate.acquire(blocking=False):
            return {"state": "unknown"}
        try:
            if context_watch_state["last"] is None:
                context_watch_state["last"] = _watch_now()
            return context_watch_state["last"]
        finally:
            context_watch_gate.release()

    def _watch_now() -> dict[str, Any]:
        record = read_ceilings(Path(runtime.config.data_dir)).get(runtime.config.model_for("chat")) or {}
        try:
            return _watch_assess(record, setup_service.gpu_snapshot())
        except Exception:  # noqa: BLE001 — 못 보면 「모름」이다. 판을 죽이지 않는다
            return {"state": "unknown"}

    def _watch_loop() -> None:
        interval = max(60, int(getattr(runtime.config, "context_watch_interval_sec", 1800) or 1800))
        while True:
            time.sleep(interval)
            seen = _watch_now()
            before = context_watch_state["last"] or {}
            context_watch_state["last"] = seen
            # 바뀐 순간에만 알린다 — 같은 말을 30분마다 반복하면 아무도 안 본다.
            if (seen.get("state"), seen.get("left"), seen.get("joined")) != (
                    before.get("state"), before.get("left"), before.get("joined")):
                runtime.events.publish("context_watch", seen)

    threading.Thread(target=_watch_loop, name="ontelic-context-watch", daemon=True).start()

    # ── Strata 지킴이(2026-11-13 · 설계_Strata_앱이켜고지키기) — 깔린 PC 에서 Strata 를 고른 동안: 본체가 켜질 때(재부팅 뒤) 켜고,
    #    죽으면 다시 켠다. Strata · 다리는 떼어 낸 프로세스라 본체 재시작 · 클로드 종료와 상관없이 산다. 시험 중엔 안 돈다.
    from . import strata_runtime as _strata
    from .model_setup import read_selection as _read_selection

    strata_service = _strata.StrataService(
        data_dir=Path(runtime.config.data_dir), runtime=Path(runtime.config.runtime_root),
        selection=lambda: _read_selection(Path(runtime.config.data_dir)))
    if engine is None:
        _strata.start_watch(strata_service)

    @app.get("/v1/strata/status", dependencies=[Depends(require_token)])
    def strata_status() -> dict[str, Any]:
        return strata_service.status()

    @app.get("/v1/claude/mcp-freshness", dependencies=[Depends(require_token)])
    def claude_mcp_freshness() -> dict[str, Any]:
        """클로드가 쓰는 손자리 연결이 옛 판인가 — 화면이 「클로드를 다시 켜야 새 기능이 보입니다」 카드를 띄울지 가른다."""
        now = time.time()
        app_build = str((runtime.health() or {}).get("build") or "")
        recent = sorted(build for build, seen_at in mcp_builds_seen.items() if now - seen_at < 180)
        return {"stale": bool(app_build) and any(build != app_build for build in recent),
                "app_build": app_build, "mcp_builds": recent}

    @app.post("/v1/strata/switch", dependencies=[Depends(require_token)])
    def strata_switch(body: dict[str, Any]) -> dict[str, Any]:
        """Strata 로 바꾸기(to=strata) · 27B 로 되돌리기(to=ollama · 3D 작업). 일하는 중이면 거절 — 본체가 1~2분 다시 켜진다."""
        if engine:
            return {"ok": False, "error": "llamacpp_selected"}
        busy = str((runtime.health() or {}).get("state") or "idle") != "idle"
        return strata_service.switch(str(body.get("to") or ""), busy=busy)

    @app.post("/v1/strata/retry", dependencies=[Depends(require_token)])
    def strata_retry() -> dict[str, Any]:
        """지킴이가 포기(10분 3번)한 뒤 — 사람이 램을 비우고 누른다."""
        if engine:
            return {"ok": False, "error": "llamacpp_selected"}
        return strata_service.retry()

    @app.get("/v1/setup/context", dependencies=[Depends(require_token)])
    def setup_context() -> dict[str, Any]:
        from .ollama_install import _read_owned, _read_user_context_length

        thread = context_probe["thread"]
        owned = _read_owned(Path(runtime.config.data_dir) / "ollama_env_owned.json")
        current_global = _read_user_context_length()
        watch = context_watch_state["last"] or _watch_first()
        return {
            "watch": watch,
            "chat_model": runtime.config.model_for("chat"),
            "num_ctx": runtime.config.ollama_num_ctx,
            "ceilings": read_ceilings(Path(runtime.config.data_dir)),
            "measuring": bool(thread is not None and thread.is_alive()),
            "live": setup_service.context_live,
            "global": {"value": current_global,
                       "ours": bool(current_global) and current_global == owned.get("OLLAMA_CONTEXT_LENGTH")},
        }

    @app.post("/v1/setup/context/measure", dependencies=[Depends(require_token)])
    def setup_context_measure(body: dict[str, Any] | None = None) -> dict[str, Any]:
        tag = str((body or {}).get("model") or "") or None
        thread = context_probe["thread"]
        if thread is not None and thread.is_alive():
            return {"ok": False, "error": "already_measuring"}
        if _busy():
            return {"ok": False, "error": "busy"}
        def _measure_then_rewatch() -> None:
            # 재는 동안 서기 · 앞부분 데우기가 같은 모델을 다른 창으로 부르지 않게 한다(`ollama.hold_background` 머리말 · 10-25).
            with runtime.ollama.hold_background():
                setup_service.measure_context_ceiling(tag, busy=_busy)
            context_watch_state["last"] = None  # 새 기준점이 생겼다 — 옛 「바뀌었다」를 들고 있지 않는다

        worker = threading.Thread(
            target=_measure_then_rewatch,
            name="ontelic-context-ceiling", daemon=True,
        )
        context_probe["thread"] = worker
        worker.start()
        return {"ok": True, "started": True}

    @app.post("/v1/setup/context/squeeze", dependencies=[Depends(require_token)])
    def setup_context_squeeze(body: dict[str, Any] | None = None) -> dict[str, Any]:
        """잰 상한과 그 위 첫 불합격 칸 사이를 두 번 더 올려 본다(`squeeze_context_ceiling` · 10-25)."""
        from .model_setup import read_ceilings, squeeze_gap

        tag = str((body or {}).get("model") or "") or str(runtime.config.model_for("chat") or "")
        thread = context_probe["thread"]
        if thread is not None and thread.is_alive():
            return {"ok": False, "error": "already_measuring"}
        if _busy():
            return {"ok": False, "error": "busy"}
        record = read_ceilings(Path(runtime.config.data_dir)).get(tag) or {}
        if not record.get("measured_at"):
            return {"ok": False, "error": "not_measured"}
        if squeeze_gap(record) is None:
            return {"ok": False, "error": "nothing_to_squeeze"}

        def _squeeze() -> None:
            with runtime.ollama.hold_background():
                setup_service.squeeze_context_ceiling(tag, busy=_busy)
            context_watch_state["last"] = None

        worker = threading.Thread(target=_squeeze, name="ontelic-context-squeeze", daemon=True)
        context_probe["thread"] = worker
        worker.start()
        return {"ok": True, "started": True}

    @app.post("/v1/setup/context/apply", dependencies=[Depends(require_token)])
    def setup_context_apply(body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        applied = setup_service.apply_context_ceiling(str(body.get("model") or "") or None,
                                                      int(body.get("num_ctx") or 0) or None)
        # ★ 2026-09-30 대표 스크린샷: 104K 를 적용했는데 머리 칩은 「32K」 — 칩이 맞았다. 올라가 있던 32K 러너가 설정보다
        #   작으면 그 크기를 그대로 쓰는 규칙(`_options`, 09-28 남의 앱 러너를 안 뺏으려고)이 **사람이 방금 고른 값**까지
        #   눌렀다. 패널은 「다음 요청에서 다시 올립니다」라고 약속했는데 영원히 32K 였다. 도는 일이 없으면 지금 새 크기로
        #   다시 올린다(창 크기가 다르면 Ollama 가 러너를 갈아 끼운다). 도는 일이 있으면 그 일을 끊지 않는다.
        if applied.get("ok") and not _busy():
            import threading as _threading

            _threading.Thread(target=setup_service._rewarm, args=(str(applied["model"]),),
                              name="setup-context-reload", daemon=True).start()
            applied = {**applied, "reloading": True}
        if not applied.get("ok") or not body.get("also_global"):
            return applied
        # 「다른 프로그램도 이 값으로」 — 사람이 체크했을 때만. Ollama 를 다시 켜므로 도는 일이 있으면 미룬다.
        if _busy():
            return {**applied, "global": {"ok": False, "error": "busy"}}
        done = runtime.ollama_installer.set_default_context(
            int(applied["num_ctx"]), owned_path=Path(runtime.config.data_dir) / "ollama_env_owned.json")
        if done.get("ok") and done.get("restarted") not in (None, "unchanged", "not_running"):
            # 다시 켠 Ollama 는 비어 있다 — 상한으로 한 번 올려 둔다(다음 대화가 기다리지 않게).
            setup_service.benchmark(None, int(applied["num_ctx"]))
        return {**applied, "global": done}

    @app.post("/v1/setup/models/pull", dependencies=[Depends(require_token)])
    def setup_pull(body: dict[str, Any]) -> dict[str, Any]:
        eyes = body.get("eyes")
        key, ctx = str(body.get("model_key") or ""), int(body.get("apply_ctx") or 0)
        applier = None
        # 「램 부스트」 카드를 받으면 다 받은 뒤 부스트로 올린다(2026-11-11 · 아래 `setup_apply` 와 같은 길).
        if body.get("ram_boost") is True and ctx:
            applier = lambda: setup_apply({"model_key": key, "num_ctx": ctx, "ram_boost": True})  # noqa: E731
        options = {"wizard_tune": True} if body.get("wizard_tune") is True else {}
        return setup_service.start_pull(key, ctx, eyes=bool(eyes) if isinstance(eyes, bool) else None,
                                        applier=applier, **options)

    # ── 첫 실행 판정 (W2) — 앱이 이 파일이 없으면 마법사 창을 연다 ───────────────
    from . import setup_state

    @app.get("/v1/setup/state", dependencies=[Depends(require_token)])
    def setup_state_read() -> dict[str, Any]:
        return setup_state.read(runtime.config.data_dir)

    @app.post("/v1/setup/state", dependencies=[Depends(require_token)])
    def setup_state_write(body: dict[str, Any]) -> dict[str, Any]:
        steps = body.get("steps")
        return setup_state.write(runtime.config.data_dir,
                                 steps=[str(s) for s in steps] if isinstance(steps, list) else [],
                                 completed=bool(body.get("completed")))

    @app.post("/v1/setup/state/reset", dependencies=[Depends(require_token)])
    def setup_state_reset() -> dict[str, Any]:
        return setup_state.reset(runtime.config.data_dir)

    # ── Ollama 한 번 설치 (W2) ─────────────────────────────────────────────
    @app.get("/v1/setup/ollama", dependencies=[Depends(require_token)])
    def setup_ollama_status() -> dict[str, Any]:
        return runtime.ollama_installer.status()

    @app.post("/v1/setup/ollama/install", dependencies=[Depends(require_token)])
    def setup_ollama_install() -> dict[str, Any]:
        return runtime.ollama_installer.start_install()

    # 모델을 카드에 올리는 동안의 실측 진행률(2026-10-01, 헤르메스 비교에서 배움). 화면은 콜드 적재 중일 때만 2초마다 부른다 —
    # `/health` 에 넣지 않은 것은 워치독·점검 줄이 자주 부르는 곳에 nvidia-smi 를 매번 얹지 않기 위해서다.
    from .load_progress import LoadWatch

    load_watch = LoadWatch(Path(runtime.config.data_dir))

    @app.get("/v1/model/loading", dependencies=[Depends(require_token)])
    def model_loading() -> dict[str, Any]:
        health = runtime.ollama.health()
        if not health.get("ok"):
            return {"ok": False, "loading": False}
        return {"ok": True, "model": health.get("model"), **load_watch.observe(
            model=str(health.get("model") or ""), num_ctx=int(runtime.config.num_ctx_for("chat")),
            resident=bool(health.get("resident")), model_bytes=int(health.get("model_bytes") or 0),
        )}

    # 켤 때 돈 자가 점검의 결과 — 화면이 고장일 때만 한 줄 띄운다(2026-09-18). `run=1` 이면 지금 다시 본다.
    @app.get("/v1/self-check", dependencies=[Depends(require_token)])
    def self_check_status(run: int = 0) -> dict[str, Any]:
        if run:
            return runtime.self_care.boot_check(include_model=True, wait=False)
        return runtime.self_check_latest() or {"pending": True}

    # 화면의 「고치기」. 정해진 버튼만 누른다 — 고장일 때만, 고친 뒤 다시 읽는다(SelfCare.heal 규칙 그대로).
    @app.post("/v1/self-check/heal", dependencies=[Depends(require_token)])
    def self_check_heal(body: dict[str, Any]) -> dict[str, Any]:
        result = runtime.self_care.heal({"action": str(body.get("action") or "")})
        boot = runtime.self_care.boot_check(include_model=True)
        from .self_care import confirm_by_recheck  # 12-10: 바로 뒤 점검이 실제 생성을 통과하면 고쳐진 것(까닭은 함수에)

        return confirm_by_recheck(result, boot)

    # 「Ollama 고치기」를 누르기 전에 보일 것 — 다시 받는지 · 크기 · 판이 바뀌는지(12-10). 아무것도 바꾸지 않는다.
    @app.get("/v1/self-check/heal-plan", dependencies=[Depends(require_token)])
    def self_check_heal_plan(action: str = "") -> dict[str, Any]:
        if action != "repair_ollama":
            return {"action": action}
        return {"action": action, **runtime.ollama_installer.repair_plan()}

    # 고치는 동안 화면이 묻는 진행 — 단계 · 받은 바이트 · 전체 바이트 · 받는 판(설치기 상태의 `install` 칸 그대로).
    @app.get("/v1/self-check/heal-progress", dependencies=[Depends(require_token)])
    def self_check_heal_progress() -> dict[str, Any]:
        install = runtime.ollama_installer.install_state()  # 판 묻기 · 프로세스 목록 없이 — 화면이 2초마다 묻는다
        return {key: install.get(key) for key in ("phase", "received", "total", "version", "started_at", "repair", "error")
                if key in install}

    @app.post("/v1/setup/ollama/repair", dependencies=[Depends(require_token)])
    def setup_ollama_repair() -> dict[str, Any]:
        """고장난 **우리** Ollama 를 끄고 새 자리로 옮겨 켠다(2026-09-18 노트북). 사람이 깐 Ollama 는 안 건드린다."""
        return runtime.ollama_installer.repair()

    @app.post("/v1/setup/ollama/gpu-only", dependencies=[Depends(require_token)])
    def setup_ollama_gpu_only() -> dict[str, Any]:
        """마법사가 모델을 받기·올리기 **전에** 부른다 — Ollama 가 NVIDIA 카드만 쓰게 맞춘다(권고 `fixes`)."""
        return runtime.ollama_installer.fix_gpu_selection()

    @app.post("/v1/setup/models/apply", dependencies=[Depends(require_token)])
    def setup_apply(body: dict[str, Any]) -> dict[str, Any]:
        # `eyes: false` — 그림 부속을 뺀 「글만 읽기」로 올린다. 안 주면 예전 그대로다.
        eyes = body.get("eyes")
        key, ctx = str(body.get("model_key") or ""), int(body.get("num_ctx") or 0)
        # 「램 부스트」 카드(2026-11-11) — 남이 쥔 카드 몫을 재서 엔진에 비워 두라 하고, 나머지는 램으로 올린다.
        booster = getattr(runtime, "ram_booster", None)
        if body.get("ram_boost") is True and booster is not None:
            from .gpu_pressure import read_card as _read_card

            try:
                card = _read_card()
            except Exception:  # noqa: BLE001 — 못 재면 엔진 기본 여유만
                card = None
            facts = {"card_used_gb": card["used_gb"], "card_total_gb": card["total_gb"]} if card else {}
            outcome = booster.engage(key, ctx, facts, reason="wizard")
            if outcome.get("action") == "boosted":
                return {**(outcome.get("applied") or {"ok": True}), "ram_boost": outcome}
        # 부스트가 필요 없거나 실패해도 같은 모델과 창을 Ollama의 기본 배치로 적용한다.
        if booster is not None and booster.active:
            booster.release()
        return setup_service.apply(key, ctx, eyes=eyes if isinstance(eyes, bool) else None)

    # ── 목록 밖 모델 (M3) — 이미 받은 모델 · 직접 입력 ─────────────────────────────
    @app.get("/v1/setup/models/installed", dependencies=[Depends(require_token)])
    def setup_installed_models() -> dict[str, Any]:
        return setup_service.installed_models()

    # ── 받아 둔 모델 정리(2026-12-07 대표: 「모델을 지울 수 있는 설정이 아예 없더라」) — ollama_storage.py 머리말 ──
    def _model_storage():
        from .ollama_storage import OllamaStorage

        return OllamaStorage(runtime.config, setup=setup_service)

    @app.get("/v1/setup/models/storage", dependencies=[Depends(require_token)])
    def setup_model_storage() -> dict[str, Any]:
        return _model_storage().view()

    @app.post("/v1/setup/models/storage/remove", dependencies=[Depends(require_token)])
    def setup_model_storage_remove(body: dict[str, Any]) -> dict[str, Any]:
        """사람이 확인 창에서 누를 때만. `names` 는 화면이 본 묶음 — 그사이 바뀌었으면 지우지 않는다."""
        names = body.get("names")
        return _model_storage().remove(str(body.get("key") or ""),
                                       [str(name) for name in names] if isinstance(names, list) else [])

    @app.post("/v1/setup/models/pull-tag", dependencies=[Depends(require_token)])
    def setup_pull_tag(body: dict[str, Any]) -> dict[str, Any]:
        # `eyes: false` — 다 받은 뒤 「글만 읽기」로 적용한다(목록 밖 모델도). 안 주면 예전 그대로다.
        eyes = body.get("eyes")
        return setup_service.start_pull_tag(str(body.get("tag") or ""), int(body.get("apply_ctx") or 0),
                                            "code" if body.get("role") == "code" else "chat",
                                            eyes=eyes if isinstance(eyes, bool) else None)

    # ── 허깅페이스에서 직접 고르기 (2026-10-01 밤) — 이 카드에 들어가는 GGUF·양자화를 사람이 고른다 ──────
    from .hf_catalog import HfCatalog

    # 이 PC 에서 잰 기록을 같이 넘긴다 — 화면이 「추천」 대신 「이 PC 실측」을 사실로 적게(2026-10-03).
    hf_catalog = HfCatalog(measured=lambda: read_ceilings(Path(runtime.config.data_dir)))

    def _usable(raw: Any) -> float:
        try:
            return max(0.0, min(float(raw or 0), 512.0))
        except (TypeError, ValueError):
            return 0.0

    @app.get("/v1/setup/hf/search", dependencies=[Depends(require_token)])
    def setup_hf_search(q: str = "", usable_gb: float = 0.0, sort: str = "downloads") -> dict[str, Any]:
        return hf_catalog.search(q, _usable(usable_gb), sort=sort)

    @app.get("/v1/setup/hf/files", dependencies=[Depends(require_token)])
    def setup_hf_files(repo: str = "", usable_gb: float = 0.0, ctx: int = 32768) -> dict[str, Any]:
        return hf_catalog.files(repo, _usable(usable_gb), ctx)

    def _release_boost_unless_fast(tag: str, role: str = "chat") -> None:
        """다른 모델(밀집 27B 등)로 바꾸면 램 부스트를 끈다 — 그 환경은 Ollama 전체에 걸려 그 모델까지 카드 몫을 비워 느려진다(2026-11-11)."""
        booster = getattr(runtime, "ram_booster", None)
        if booster is None or not booster.active or role != "chat" or _is_fast(tag):
            return
        try:
            booster.release()
        except Exception:  # noqa: BLE001 — 못 꺼도 모델은 바꾼다
            pass

    @app.post("/v1/setup/models/apply-tag", dependencies=[Depends(require_token)])
    def setup_apply_tag(body: dict[str, Any]) -> dict[str, Any]:
        eyes = body.get("eyes")
        _release_boost_unless_fast(str(body.get("tag") or ""))
        return setup_service.apply_tag(str(body.get("tag") or ""), int(body.get("num_ctx") or 32768),
                                       eyes=eyes if isinstance(eyes, bool) else None)

    # ── 그래픽카드 쓰는 법 (2026-11-11 대표: 램 부스트를 사람이 고르게) ────────────────────
    @app.get("/v1/setup/gpu-mode", dependencies=[Depends(require_token)])
    def setup_gpu_mode() -> dict[str, Any]:
        return _gpu_mode.view(runtime.config.data_dir, getattr(runtime, "ram_booster", None))

    @app.post("/v1/setup/gpu-mode", dependencies=[Depends(require_token)])
    def setup_gpu_mode_set(body: dict[str, Any]) -> dict[str, Any]:
        mode = str(body.get("mode") or "")
        try:
            _gpu_mode.write_mode(runtime.config.data_dir, mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        booster = getattr(runtime, "ram_booster", None)
        # 「속도 우선」으로 바꾸면 켜져 있던 램 부스트를 끈다 — 다음 판부터 그래픽카드에 다 올린다.
        if mode == "speed" and booster is not None and booster.active:
            try:
                booster.release()
            except Exception:  # noqa: BLE001 — 못 꺼도 고른 것은 저장됐다
                pass
        return _gpu_mode.view(runtime.config.data_dir, booster)

    # ── 머리의 모델 이름을 눌렀을 때 (2026-09-21) ──────────────────────────────
    # 카탈로그와 이 PC 의 Ollama 를 **한 번에** 합쳐서 준다. 역할(chat·code)마다 따로.
    # ── 권한 모드 (2026-09-21) — 토글 아홉 개 말고 손잡이 하나 ────────────────
    # 사장님: 「계속 눌러야 되는 게 귀찮네」. 모드는 **새 관문이 아니라** 기존 설정값을
    # 정하는 한 곳이다 — 관문이 둘이면 언젠가 갈리고 낮은 쪽만 일한다.
    from .permissions import change_mode, public_modes

    @app.get("/v1/permissions/mode", dependencies=[Depends(require_token)])
    def permission_mode() -> dict[str, Any]:
        return public_modes(runtime.config)

    # 맥 허락 켜기 돕기(2026-11-16 · 주력 세션 요청 · 설계 §9 예정): 손님이 터미널 없이 「화면 및 시스템 오디오 녹음」 ·
    #   「기기 제어 및 데이터 접근」을 켜게. GET 은 상태만(화면이 2초마다), POST 는 한 걸음(request · open_settings · reveal · status).
    @app.get("/v1/mac/permissions", dependencies=[Depends(require_token)])
    def mac_permissions_status() -> dict[str, Any]:
        return runtime.mac_automation.permission_status()

    @app.post("/v1/mac/permissions", dependencies=[Depends(require_token)])
    def mac_permission_setup(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return runtime.mac_automation.permission_setup(str(body.get("step") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/permissions/mode", dependencies=[Depends(require_token)])
    def set_permission_mode(body: dict[str, Any]) -> dict[str, Any]:
        # 저장과 적용은 다른 일이다 — 적용됐는지 읽어 보고 안 됐으면 `ok: False` 로 돌려준다.
        return change_mode(runtime.settings, runtime.config, str(body.get("mode") or ""))

    @app.get("/v1/setup/models/picker", dependencies=[Depends(require_token)])
    def setup_model_picker(role: str = "chat") -> dict[str, Any]:
        return setup_service.picker(role)

    @app.post("/v1/setup/models/select", dependencies=[Depends(require_token)])
    def setup_model_select(body: dict[str, Any]) -> dict[str, Any]:
        _release_boost_unless_fast(str(body.get("tag") or ""), str(body.get("role") or "chat"))
        return setup_service.select(
            str(body.get("tag") or ""),
            str(body.get("role") or "chat"),
            int(body.get("num_ctx") or 0),
        )

    # ── 첫 실행: 다른 도구의 지침 가져오기 (전략안 §43, P4) ─────────────────────────
    # ★ 미리보기·넣기는 **경로가 아니라 후보 id** 만 받는다. 경로를 받으면 이 문이 곧
    #   「아무 파일이나 읽어 주는 API」가 된다. 후보는 `candidate_paths` 한 곳에서만 나온다.
    from .instruction_import import InstructionImportService

    import_service = InstructionImportService(runtime.config.database_path, publish=runtime.events.publish)

    def _str_list(value: Any) -> list[str]:
        return [str(v) for v in value] if isinstance(value, list) else []

    def _paste(value: Any) -> dict[str, Any] | None:
        return value if isinstance(value, dict) else None

    @app.get("/v1/setup/import/scan", dependencies=[Depends(require_token)])
    def setup_import_scan(project: str = "") -> dict[str, Any]:
        return import_service.scan(project)

    @app.post("/v1/setup/import/preview", dependencies=[Depends(require_token)])
    def setup_import_preview(body: dict[str, Any]) -> dict[str, Any]:
        return import_service.preview(
            str(body.get("project") or ""), _str_list(body.get("ids")), _paste(body.get("paste")),
            redact_contacts=bool(body.get("redact_contacts")),
        )

    @app.post("/v1/setup/import/commit", dependencies=[Depends(require_token)])
    def setup_import_commit(body: dict[str, Any]) -> dict[str, Any]:
        items = [i for i in body.get("items") or [] if isinstance(i, dict)]
        return import_service.commit(
            str(body.get("project") or ""), items, _paste(body.get("paste")),
            redact_contacts=bool(body.get("redact_contacts")),
        )

    @app.get("/v1/setup/import/list", dependencies=[Depends(require_token)])
    def setup_import_list() -> dict[str, Any]:
        return import_service.list()

    @app.post("/v1/setup/import/remove", dependencies=[Depends(require_token)])
    def setup_import_remove(body: dict[str, Any]) -> dict[str, Any]:
        try:
            import_id = int(body.get("import_id") or 0)
        except (TypeError, ValueError):
            import_id = 0
        return import_service.remove(import_id)

    # ── 「나에 대한 지침」 (2026-10-18) ───────────────────────────────────────────
    # ★ 매 턴 실리는 프로필 파일(`JARVIS_PROFILE.md`)은 있었는데 화면이 없었고, 지침 가져오기는 화면만 있고 아무 데도 안
    #   쓰였다(막다른 길). 둘을 이 파일 하나로 모은다 — 설명은 `about_me.py` 머리말. 경로는 받지 않는다(파일은 설정의 한 자리뿐).
    from .about_me import AboutMe

    about_me = AboutMe(runtime.config, runtime.profile, settings=runtime.settings, imports=import_service)

    def _lang(body: dict[str, Any]) -> str:
        return "en" if str(body.get("lang") or "") == "en" else "ko"

    @app.get("/v1/about-me", dependencies=[Depends(require_token)])
    def about_me_view() -> dict[str, Any]:
        return about_me.view()

    @app.put("/v1/about-me", dependencies=[Depends(require_token)])
    def about_me_save(body: dict[str, Any]) -> dict[str, Any]:
        content = body.get("content")
        if not isinstance(content, str):
            raise HTTPException(status_code=400, detail="expected_content")
        return about_me.save(content)

    @app.post("/v1/about-me/card/preview", dependencies=[Depends(require_token)])
    def about_me_card_preview(body: dict[str, Any]) -> dict[str, Any]:
        return about_me.preview_card(body.get("answers"), _lang(body))

    @app.post("/v1/about-me/card", dependencies=[Depends(require_token)])
    def about_me_card_save(body: dict[str, Any]) -> dict[str, Any]:
        return about_me.save_card(body.get("answers"), _lang(body))

    @app.get("/v1/about-me/import-lines", dependencies=[Depends(require_token)])
    def about_me_import_lines(import_id: int) -> dict[str, Any]:
        return about_me.import_lines(import_id)

    @app.post("/v1/about-me/import-lines", dependencies=[Depends(require_token)])
    def about_me_append_import(body: dict[str, Any]) -> dict[str, Any]:
        try:
            import_id = int(body.get("import_id") or 0)
        except (TypeError, ValueError):
            import_id = 0
        return about_me.append_import(import_id, body.get("lines"))

    @app.post("/v1/about-me/open", dependencies=[Depends(require_token)])
    def about_me_open(request: Request) -> dict[str, Any]:
        """설정의 파일 **하나만** 연다(경로를 받지 않는다). 연결된 편집기가 없으면 메모장으로(`file_open`)."""
        import os

        client = request.client.host if request.client else ""
        if client not in {"127.0.0.1", "::1", "localhost"}:
            return {"ok": False, "error": "not_this_pc"}
        path = about_me.ensure_file()
        from .msix import external_path

        real = external_path(path)
        if os.name != "nt" and sys.platform != "darwin":
            return {"ok": False, "error": "not_windows", "path": str(real)}
        from .file_open import open_file

        open_file(real)
        return {"ok": True, "path": str(real)}

    # ── 첫 실행: 클로드·코덱스·커서에 잇기 (전략안 §43 P5) ─────────────────────────
    # ★ 다른 프로그램의 영구 설정을 바꾸는 문이다. 화면에서 사람이 눌러야 불린다.
    from .mcp_connect import ConnectService

    connect_service = ConnectService(runtime.config, exported_tools=lambda: _exported_tools(),
                                     pack_guides=lambda: _pack_guides(), guide_lang=ui_i18n.lang)
    # 지난번에 누른 「Claude Desktop 잇기」가 재부팅·재시작으로 끊겼으면 이어서 기다린다(mcp_connect.resume_pending).
    try:
        connect_service.resume_pending()
    except Exception:  # noqa: BLE001 — 연결 대기가 앱 기동을 막으면 안 된다
        pass

    @app.get("/v1/setup/connect/scan", dependencies=[Depends(require_token)])
    def setup_connect_scan(project_dir: str | None = None) -> dict[str, Any]:
        return connect_service.scan(project_dir) if project_dir else connect_service.scan()

    from .connect2 import Connections
    connections = Connections(connect_service)

    @app.get("/v1/setup/connect/targets", dependencies=[Depends(require_token)])
    def connection_targets():
        return {"targets": connections.targets()}

    @app.get("/v1/setup/connect/receipts", dependencies=[Depends(require_token)])
    def connection_receipts():
        return {"receipts": connections.receipts()}

    @app.post("/v1/setup/connect/preview", dependencies=[Depends(require_token)])
    def connection_preview(body: ConnectionProfile):
        return connections.preview(body.profile_id)

    @app.post("/v1/setup/connect/plans/{plan_id}/connect", dependencies=[Depends(require_token)])
    def connection_apply(plan_id: str, body: HermesPlanChoice):
        return connections.connect(plan_id, body.match_model)

    @app.post("/v1/setup/connect/receipts/{receipt_id}/verify", dependencies=[Depends(require_token)])
    def connection_verify(receipt_id: str):
        return connections.verify(receipt_id)

    @app.delete("/v1/setup/connect/receipts/{receipt_id}", dependencies=[Depends(require_token)])
    def connection_disconnect(receipt_id: str):
        return connections.disconnect(receipt_id)

    @app.post("/v1/setup/connect/apply", dependencies=[Depends(require_token)])
    def setup_connect_apply(body: ConnectTarget) -> dict[str, Any]:
        return connect_service.apply(body.client_id() or "")

    @app.post("/v1/setup/connect/hermes/preview", dependencies=[Depends(require_token)])
    def setup_hermes_preview(body: HermesPreview) -> dict[str, Any]:
        return connect_service.preview_hermes(body.config_path)

    @app.post("/v1/setup/connect/hermes/plans/{plan_id}/connect", dependencies=[Depends(require_token)])
    def setup_hermes_plan_connect(plan_id: str, body: HermesPlanChoice) -> dict[str, Any]:
        return connect_service.connect_hermes(plan_id, match_model=body.match_model)

    @app.post("/v1/setup/connect/restart-desktop", dependencies=[Depends(require_token)])
    def setup_connect_restart_desktop() -> dict[str, Any]:
        # 사람이 「다시 켤까요?」에 누른 뒤에만 화면이 부른다 — Claude Desktop 을 닫고 → 잇고 → 다시 켠다.
        return connect_service.restart_desktop()

    @app.post("/v1/setup/connect/remove", dependencies=[Depends(require_token)])
    def setup_connect_remove(body: ConnectTarget) -> dict[str, Any]:
        if body.receipt_id is not None:
            if body.client != "hermes" or not body.config_path:
                raise HTTPException(status_code=422, detail="receipt_requires_hermes_profile")
            return connect_service.disconnect_hermes(body.config_path, body.receipt_id)
        return connect_service.remove(body.client_id() or "")

    @app.post("/v1/setup/connect/verify", dependencies=[Depends(require_token)])
    def setup_connect_verify(body: ConnectTarget | None = None) -> dict[str, Any]:
        if body and body.receipt_id and (body.client != "hermes" or not body.config_path):
            raise HTTPException(status_code=422, detail="receipt_requires_hermes_profile")
        if body and body.receipt_id:
            return connect_service.verify(body.client_id(), receipt_id=body.receipt_id)
        return connect_service.verify(body.client_id() if body else None)

    @app.put("/v1/setup/connect/delegation-hook", dependencies=[Depends(require_token)])
    def setup_connect_delegation_hook(body: DelegationHookTarget) -> dict[str, Any]:
        return connect_service.set_delegation_hook(body.client, body.enabled)

    @app.post("/v1/setup/connect/hook", dependencies=[Depends(require_token)])
    def setup_connect_hook(body: dict[str, Any]) -> dict[str, Any]:
        return connect_service.set_hook(bool(body.get("enabled")))

    # ── 가이드 스킬 (인수인계 H1-b) ─────────────────────────────────────────
    # 도구 표는 MCP 로 **실제 내보내는** 목록에서 뽑는다 — 같은 거름망·같은 위임 문.
    from .delegation import DELEGATION_TOOLS, DOOR_TOOL, GUIDE_TOOL
    from .guide_skill import GuideSkillService
    from .mcp_server import ToolFilter, lean_toolset

    def _pack_guides() -> list[dict[str, Any]]:
        # 켜진 팩 중 바깥 AI 용 사용서가 있는 것. 부를 때마다 읽는다 — 켜고 끄는 것이 곧바로 반영되게.
        rows: list[dict[str, Any]] = []
        for pack in runtime.packs.enabled():
            path = pack.guide_path
            if path is not None:
                rows.append({"id": pack.id, "name": pack.name, "text": path.read_text(encoding="utf-8")})
        return rows

    # 가이드 본문은 화면 언어를 따른다(2026-10-19) — 영어 화면이면 클로드·코덱스도 영어 가이드를 읽고 영어로 맡긴다.
    guide_skill = GuideSkillService(state_dir=runtime.config.data_dir, pack_guides=_pack_guides, lang=ui_i18n.lang)

    def _refresh_pack_guides() -> None:
        # ★ 게임 팩을 켜면 이미 이어 둔 클로드·코덱스의 지침에 「게임 일이면 이 사용서」가 저절로 들어간다(끄면 빠진다).
        #   잇지 않은 클라이언트에는 아무것도 새로 만들지 않는다 — 다른 프로그램의 설정은 사람이 잇기를 눌렀을 때만.
        guide_skill.refresh_packs(_exported_tools())

    runtime.packs.on_change(_refresh_pack_guides)

    def _exported_tools() -> list[dict[str, Any]]:
        # 가이드 스킬에 적는 도구 = MCP 가 실제로 내보내는 도구. 기본(맡기기 전용)이면 맡기기 문과 가이드만.
        if lean_toolset():
            return [dict(tool) for tool in DELEGATION_TOOLS] + [dict(GUIDE_TOOL), dict(DOOR_TOOL)]
        return [dict(tool) for tool in DELEGATION_TOOLS] + [dict(DOOR_TOOL)] + ToolFilter.from_env().apply(runtime.gateway.list_tools())

    # 업데이트로 가이드 문구가 바뀌었으면 이미 이어 둔 클로드·코덱스의 가이드도 맞춘다(guide_skill.refresh_installed).
    try:
        guide_skill.refresh_installed(_exported_tools())
    except Exception:  # noqa: BLE001 — 가이드를 못 고쳐도 앱은 뜬다(옛 문구가 남을 뿐이다)
        pass

    # ── 「문제 보내기」 (2026-09-29) — 보여 주고, 동의받고, 보여 준 그대로 보낸다(problem_report.py). ──
    from . import __version__ as _app_version
    from .context_watch import gpu_snapshot as _gpu_snapshot
    from . import msix as _msix
    from .problem_report import ProblemReporter, build_report, first_run_trace

    problem_reporter = ProblemReporter(url=runtime.config.problem_report_url)

    @app.get("/v1/report/preview", dependencies=[Depends(require_token)])
    def report_preview(job_id: str = "") -> dict[str, Any]:
        try:
            gpu = _gpu_snapshot()
        except Exception:  # noqa: BLE001 — GPU 를 못 읽어도 보고는 만든다
            gpu = {"gpus": []}
        # 첫 실행 자취 — 하나를 못 읽어도 나머지는 싣는다. 판이 없는 사람의 제보가 비어 오지 않게(2026-10-06).
        seen: dict[str, Any] = {}
        for name, read in (("setup", lambda: setup_state.read(runtime.config.data_dir)),
                           ("ollama", runtime.ollama_installer.status),
                           ("pulls", setup_service.pulls),
                           ("runners", runtime.ollama_installer._list_runners)):
            try:
                seen[name] = read()
            except Exception:  # noqa: BLE001 — 못 읽은 칸은 빈 채로 간다
                seen[name] = None
        # 판 번호는 스토어·채널에 올린 **패키지 번호**다. 파이썬 패키지 번호(0.1.0)는 어느 판인지 못 가린다.
        report = build_report(health=runtime.health(), jobs=runtime.store.list_jobs(40), gpu=gpu,
                              home=Path.home(), job_id=job_id,
                              app_version=_msix.package_version() or _app_version,
                              first_run=first_run_trace(**seen))
        return problem_reporter.preview(report)

    @app.post("/v1/report/send", dependencies=[Depends(require_token)])
    def report_send(body: dict[str, Any]) -> dict[str, Any]:
        return problem_reporter.send(str(body.get("id") or ""), consent=body.get("consent") is True,
                                     note=str(body.get("note") or ""), home=Path.home())

    @app.get("/v1/setup/guide-skill", dependencies=[Depends(require_token)])
    def setup_guide_skill_status() -> dict[str, Any]:
        return guide_skill.status()

    @app.post("/v1/setup/guide-skill", dependencies=[Depends(require_token)])
    def setup_guide_skill(body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action") or "")
        if action == "install_claude_code":
            return guide_skill.install_claude_code(_exported_tools())
        if action == "remove_claude_code":
            return guide_skill.remove_claude_code()
        if action == "build_zip":
            return guide_skill.build_zip(_exported_tools())
        # ★ 전역 지침 한 줄 (2026-09-16): 연결만 해 두면 안 부른다 — Codex 는 온텔릭을 0번 부르고 자기 브라우저로 했다.
        if action == "install_note":
            return guide_skill.install_note(str(body.get("client") or ""), _exported_tools())
        if action == "remove_note":
            return guide_skill.remove_note(str(body.get("client") or ""))
        if action == "manual_note":
            return {"ok": True, "text": guide_skill.manual_note()}
        raise HTTPException(status_code=400, detail="unknown_action")

    # ── 설정 화면 (W3) ──────────────────────────────────────────────────
    # 허용 목록 안의 칸만. 비밀은 이 문으로 안 받는다(`settings.SETTINGS` 에 없다).
    @app.get("/v1/settings", dependencies=[Depends(require_token)])
    def settings_view() -> dict[str, Any]:
        return runtime.settings.view()

    # ── 확장 미리보기 (12-01 · W5 첫 조각) ──────────────────────────────────
    # 문서\Sonjari\extensions\<id>\<판> 만 본다 — 정적 검사뿐 · 확장 실행 0회(extension_check). 대표 결정(가): 이 OS 에서 격리를
    # 증명하기 전에는 「허용」이 없다 — `can_allow` 는 늘 False 이고 화면은 그 까닭을 그대로 보인다.
    # ── 사람 차례 카드 · AI 이사 (12-01 · W6 첫 조각) ────────────────────────
    # 승인 목록(granted_paths) + 본체 민감 경로 검사를 그대로 넘긴다. 「확정」의 일회성 승인은 앱 창(네이티브)이 내야 한다 —
    # 작업 창은 실제 클릭과 묶인 확인표를 본체 데이터 폴더에 전달한다. HTTP만으로 발급할 수 없다.
    from .human_turn_api import human_turn_router
    app.include_router(human_turn_router(runtime.config.data_dir, require_token,
                                         lambda: runtime.local_computer.granted_paths(),
                                         sensitive_path=runtime.local_computer._sensitive_path))

    from .extension_run_api import extension_run_router, isolation_view, row_state
    app.include_router(extension_run_router(
        runtime.config.data_dir, runtime.config.documents_dir, require_token,
        lambda: runtime.config.data_dir / "control.token", runtime))

    # 답 속 「▶ 실행」 · 「설정 열기」 (12-07) — 사람 화면 전용. 모델 · MCP 도구가 아니다(run_api.py 머리말 · test_run_api_1207).
    from .run_api import RunTickets, run_router
    app.state.run_tickets = RunTickets()
    app.include_router(run_router(require_token, lambda: runtime.local_computer, app.state.run_tickets, store=runtime.store))

    @app.get("/v1/extensions/previews", dependencies=[Depends(require_token)])
    def extension_previews() -> dict[str, Any]:
        from .extension_check import inspect_extension
        root = runtime.config.documents_dir / "extensions"
        rows: list[dict[str, Any]] = []
        if root.is_dir():
            for ext_dir in sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())[:20]:
                for ver_dir in sorted(p for p in ext_dir.iterdir() if p.is_dir() and not p.is_symlink())[:5]:
                    report = dict(inspect_extension(ver_dir))
                    report["folder"] = str(ver_dir)
                    report.update(row_state(runtime.config.data_dir, report))
                    rows.append(report)
        # 12-03 ADR-SDK-1: 고정 False 를 걷고 이 PC 에서 잰 값(extension_jail 탐침)으로. 잰 적 없으면 not_measured.
        iso = isolation_view(runtime.config.data_dir)
        return {"root": str(root), "can_allow": any(r.get("can_allow") for r in rows),
                "isolation_proven": iso["isolation_proven"], "reason": iso["reason"],
                "isolation": iso["isolation"], "extensions": rows}

    @app.get("/v1/extensions/preview", dependencies=[Depends(require_token)])
    def extension_preview(request: Request, extension_id: Identifier, version: Version,
                          draft: bool = False) -> dict[str, Any]:
        from .extension_check import draft_manifest, inspect_extension

        if not peer_guard.is_loopback(request.client.host if request.client else ""):
            raise HTTPException(status_code=403, detail="loopback_only")
        try:
            relative_path(extension_id)  # Windows 장치 이름도 경로를 만들기 전에 거절한다.
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid_extension_id") from None
        folder = runtime.config.documents_dir / "extensions" / extension_id / version
        if draft:
            try:
                return {"manifest": draft_manifest(folder)}
            except OSError:
                raise HTTPException(status_code=400, detail="확장 폴더 또는 파일을 읽을 수 없습니다.") from None
            except (UnicodeError, json.JSONDecodeError, RecursionError):
                raise HTTPException(status_code=400, detail="manifest의 인코딩이나 구문을 확인하세요.") from None
            except ExtensionProblem as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
            except ValueError:
                raise HTTPException(status_code=400, detail="manifest_validation_failed") from None
        report = inspect_extension(folder)
        return {**report, "folder": str(folder), **row_state(runtime.config.data_dir, report)}

    @app.get("/v1/settings/external-search", dependencies=[Depends(require_token)])
    def external_search_status() -> dict[str, Any]:
        return runtime.external_search.status()

    @app.put("/v1/settings/external-search", dependencies=[Depends(require_token)])
    def external_search_configure(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return runtime.external_search.configure(body)
        except PermissionError:
            raise HTTPException(status_code=403, detail="managed_search_disabled") from None
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid_search_settings_or_consent") from None
        except Exception:
            raise HTTPException(status_code=503, detail="search_settings_unavailable") from None

    from .byok import ApiError as ByokError

    @app.get("/v1/settings/model-api", dependencies=[Depends(require_token)])
    def model_api_status() -> dict[str, Any]:
        return runtime.byok.status()

    # 오픈라우터 로그인으로 키 받기(12-07 · openrouter_login.py) — 사람이 설정에서 누를 때만 브라우저를 연다.
    _openrouter_login: dict[str, Any] = {}

    def _login():
        if "it" not in _openrouter_login:
            from .openrouter_login import OpenRouterLogin

            _openrouter_login["it"] = OpenRouterLogin(runtime.byok.save_openrouter_key)
        return _openrouter_login["it"]

    @app.post("/v1/settings/model-api/openrouter-login", dependencies=[Depends(require_token)])
    def model_api_openrouter_login() -> dict[str, Any]:
        return _login().start()

    @app.get("/v1/settings/model-api/openrouter-login", dependencies=[Depends(require_token)])
    def model_api_openrouter_login_status() -> dict[str, Any]:
        return _login().status()

    # (12-07) 오픈라우터 키의 한도 · 사용량(GET /api/v1/key — 5분 캐시) · 연결 끊기(이 PC 의 키만 지운다 — 오픈라우터 쪽 키는 그대로).
    @app.get("/v1/settings/model-api/openrouter-key", dependencies=[Depends(require_token)])
    def model_api_openrouter_key() -> dict[str, Any]:
        return runtime.byok.refresh_openrouter_key_info()

    @app.delete("/v1/settings/model-api/openrouter-key", dependencies=[Depends(require_token)])
    def model_api_openrouter_disconnect() -> dict[str, Any]:
        try:
            return runtime.byok.disconnect_openrouter()
        except Exception:
            raise HTTPException(503, "unavailable") from None

    _CONSENT_ERRORS = {"consent_required", "free_consent_required", "key_required"}

    @app.put("/v1/settings/model-api", dependencies=[Depends(require_token)])
    def model_api_set(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return runtime.byok.configure(body)
        except ValueError as exc:
            raise HTTPException(400, str(exc) if str(exc) in _CONSENT_ERRORS else "invalid_settings") from None
        except Exception:
            raise HTTPException(503, "unavailable") from None

    @app.post("/v1/settings/model-api/test", dependencies=[Depends(require_token)])
    def model_api_test(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return runtime.byok.probe(body)
        except ByokError as exc:
            raise HTTPException(502, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc) if str(exc) in _CONSENT_ERRORS else "invalid_settings") from None
        except Exception:
            raise HTTPException(503, "unavailable") from None

    @app.patch("/v1/settings", dependencies=[Depends(require_token)])
    def settings_patch(body: dict[str, Any]) -> dict[str, Any]:
        result = runtime.settings.patch(body.get("values") if isinstance(body.get("values"), dict) else body)
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error"))
        return result

    @app.post("/v1/settings/reset", dependencies=[Depends(require_token)])
    def settings_reset(body: dict[str, Any] | None = None) -> dict[str, Any]:
        keys = (body or {}).get("keys")
        return runtime.settings.reset([str(k) for k in keys] if isinstance(keys, list) else None)

    # ── 막히면 내 API 키로 클로드에게 묻기 (2026-10-26 · `api_escalation.py`) ──────────
    # 키는 몸통으로 **들어오지도 나가지도 않는다** — 본체가 클립보드를 직접 읽어 DPAPI 에만 둔다(디스코드 토큰과 같은 길).
    @app.get("/v1/api_escalation/status", dependencies=[Depends(require_token)])
    def api_escalation_status() -> dict[str, Any]:
        from .api_escalation import key_status

        return key_status(runtime.config)

    @app.post("/v1/api_escalation/key/from-clipboard", dependencies=[Depends(require_token)])
    def api_escalation_key_from_clipboard() -> dict[str, Any]:
        from .api_escalation import key_from_clipboard

        return key_from_clipboard(runtime.config)

    @app.delete("/v1/api_escalation/key", dependencies=[Depends(require_token)])
    def api_escalation_key_clear() -> dict[str, Any]:
        from .api_escalation import clear_key

        removed = clear_key(runtime.config)
        # 키가 없어졌으면 켜 둔 값도 일하지 않는다(`skip_reason` 의 no_key) — 화면은 status 로 다시 그린다.
        return {"ok": True, "removed": removed}

    # ── 앱 안의 Claude Agent (2026-10-26 · `claude_agent.py`) ─────────────────────
    # 클로드 코드를 띄울 때 옆에 끼워 넣을 파일(손자리 MCP 한 줄 · 「앱 안」 지침)을 데이터 폴더에 쓴다. 키는 여기로 오가지 않는다 —
    # `api_escalation` 의 DPAPI 키 하나를 같이 쓰고, 꺼내는 것은 앱(Rust)이 한다.
    @app.get("/v1/claude_agent/status", dependencies=[Depends(require_token)])
    def claude_agent_status() -> dict[str, Any]:
        from .claude_agent import status

        return status(runtime.config)

    @app.post("/v1/claude_agent/prepare", dependencies=[Depends(require_token)])
    def claude_agent_prepare(body: dict[str, Any] | None = None) -> dict[str, Any]:
        from .claude_agent import prepare

        return prepare(runtime.config, lang=str((body or {}).get("lang") or "ko"))

    # ── 디스코드 연결 (2026-10-18) ──────────────────────────────────────
    # 명령 창 마법사(`python -m alture_jarvis.messaging setup`)의 단계를 화면이 하나씩 부른다. 봇 토큰은 이 문들로
    # **들어오지도 나가지도 않는다** — 본체가 클립보드를 직접 읽고 자격 증명 관리자에만 둔다(`messaging/service.py`).
    # 실패도 200 + {"ok": false, "error": 코드, "message": 사람 말} 로 돌려준다 — 화면이 status 모양 하나로 그린다.
    @app.get("/v1/discord/status", dependencies=[Depends(require_token)])
    def discord_status() -> dict[str, Any]:
        return runtime.discord.status()

    @app.post("/v1/discord/token/from-clipboard", dependencies=[Depends(require_token)])
    def discord_token_from_clipboard() -> dict[str, Any]:
        return runtime.discord.token_from_clipboard()

    @app.post("/v1/discord/recheck", dependencies=[Depends(require_token)])
    def discord_recheck() -> dict[str, Any]:
        return runtime.discord.recheck()

    @app.post("/v1/discord/finish", dependencies=[Depends(require_token)])
    def discord_finish() -> dict[str, Any]:
        return runtime.discord.finish()

    @app.post("/v1/discord/disconnect", dependencies=[Depends(require_token)])
    def discord_disconnect() -> dict[str, Any]:
        return runtime.discord.disconnect()

    # 허용 요청(가족 · 동료 추가 카드). 주인 말고 다른 사람이 들어오는 문은 allow 하나뿐이다.
    @app.get("/v1/discord/requests", dependencies=[Depends(require_token)])
    def discord_requests() -> dict[str, Any]:
        return runtime.discord.access_requests()

    @app.post("/v1/discord/requests", dependencies=[Depends(require_token)])
    def discord_request_record(body: dict[str, Any]) -> dict[str, Any]:
        """다리(본체 안 · 따로 띄운 것)가 부른다 — 허용 목록 밖 사람이 봇에게 말을 걸었다."""
        return runtime.discord.record_access_request(body if isinstance(body, dict) else {})

    @app.post("/v1/discord/requests/{user_id}/allow", dependencies=[Depends(require_token)])
    def discord_request_allow(user_id: str) -> dict[str, Any]:
        return runtime.discord.allow_request(user_id)

    @app.post("/v1/discord/requests/{user_id}/ignore", dependencies=[Depends(require_token)])
    def discord_request_ignore(user_id: str) -> dict[str, Any]:
        return runtime.discord.ignore_request(user_id)

    @app.put("/v1/discord/settings", dependencies=[Depends(require_token)])
    def discord_settings(body: dict[str, Any]) -> dict[str, Any]:
        """디스코드 쪽 비밀 아닌 설정 — 지금은 기본 모델 별명(`default_model_alias`, 빈 값 = PC 와 같음)만."""
        return runtime.discord.update_settings(body if isinstance(body, dict) else {})

    # ── 모델 별명 표 (2026-10-18) ───────────────────────────────────────
    # 「똑똑한」 · 「빠른」 같은 짧은 이름 → Ollama 태그. 표가 없으면 깔린 모델에서 둘쯤 채운다(읽기만 — 모델을 올리지 않는다).
    @app.get("/v1/models/aliases", dependencies=[Depends(require_token)])
    def model_aliases_view() -> dict[str, Any]:
        return runtime.model_aliases.view()

    @app.put("/v1/models/aliases", dependencies=[Depends(require_token)])
    def model_aliases_replace(body: dict[str, Any]) -> dict[str, Any]:
        from .model_aliases import clean_items

        try:
            clean_items(body.get("aliases") if isinstance(body, dict) else None)
            runtime.model_aliases.replace(body.get("aliases"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc
        return {"ok": True, **runtime.model_aliases.view()}

    # ── 아껴 준 양 영수증 (2026-10-19) ─────────────────────────────────
    # 바깥 AI 가 맡긴 판에서 손자리가 대신 읽은 본문의 **하한** 토큰을 기간으로 모은다. 읽기 전용 — DB 를 `mode=ro` 로 연다.
    # 어떤 판을 세는지 · 왜 하한만 말하는지는 `savings_receipt` 머리말.
    @app.get("/v1/savings", dependencies=[Depends(require_token)])
    def savings_view(days: int = 7) -> dict[str, Any]:
        from .savings_receipt import collect

        return collect(runtime.store.path, days=days)

    @app.post("/v1/ollama/prime-front", dependencies=[Depends(require_token)])
    def ollama_prime_front() -> dict[str, Any]:
        """고정 앞부분을 지금 한 번 데운다(`ollama.prime_front`). 평소에는 한가할 때 스스로 한다 — 재 볼 때와 진단용."""
        return runtime.ollama.prime_front("asked")

    @app.get("/v1/settings/granted-paths", dependencies=[Depends(require_token)])
    def granted_paths_view() -> dict[str, list[str]]:
        return runtime.local_computer.granted_paths()

    @app.post("/v1/settings/granted-paths/revoke", dependencies=[Depends(require_token)])
    def granted_paths_revoke(body: dict[str, Any]) -> dict[str, Any]:
        path = body.get("path")
        mode = body.get("mode")
        if not isinstance(path, str) or not path.strip() or mode not in ("read", "write"):
            raise HTTPException(status_code=400, detail="path_and_mode_required")
        removed = runtime.local_computer.revoke_path_access(path, mode)
        return {"ok": removed, "granted_paths": runtime.local_computer.granted_paths()}

    # ── 스킬 온보딩 (W4) — 「주로 무엇에 쓰시나요」 ─────────────────────────
    @app.get("/v1/skills/domains", dependencies=[Depends(require_token)])
    def skills_domains() -> dict[str, Any]:
        from .skill_domains import catalog

        view = catalog(runtime.skills, tuple(runtime.config.skills_domains))
        view["route_enabled"] = bool(runtime.config.skills_route_enabled)
        return view

    @app.post("/v1/skills/domains", dependencies=[Depends(require_token)])
    def skills_domains_apply(body: dict[str, Any]) -> dict[str, Any]:
        """고른 분야를 저장하고, 비어 있지 않으면 스킬 붙이기를 켠다(분야를 골랐는데 꺼져 있으면 누른 척이다)."""
        from .skill_domains import BY_ID, catalog

        picked = [str(item) for item in (body.get("domains") or []) if str(item) in BY_ID]
        changes: dict[str, Any] = {"skills_domains": picked}
        if picked:
            changes["skills_route_enabled"] = True
        result = runtime.settings.patch(changes)
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error"))
        view = catalog(runtime.skills, tuple(runtime.config.skills_domains))
        view["route_enabled"] = bool(runtime.config.skills_route_enabled)
        return {"ok": True, **view}

    @app.post("/v1/diagnostics/export", dependencies=[Depends(require_token)])
    def diagnostics_export() -> dict[str, Any]:
        from .diagnostics import export_bundle

        return export_bundle(runtime)

    # 이 프로세스가 무엇을 쥐고 있나(손잡이 · 메모리 · 살아 있는 물건의 종류별 수) — 새는 것을 안에서 센다. 읽기만 한다.
    @app.get("/v1/diagnostics/census", dependencies=[Depends(require_token)])
    def diagnostics_census(top: int = 40, who: str = "", samples: int = 3, depth: int = 6, roots: bool = False) -> dict[str, Any]:
        from .process_census import census

        out = census(top=top, who=who, samples=samples, depth=depth, roots=roots)
        if who == "stale_browser_connections":
            # 연결을 갈아 끼운 뒤 옛 연결을 브라우저 일꾼의 어느 칸이 쥐고 있나(2026-10-14 · 재연결이 메모리를 못 풀던 것).
            from .process_census import stale_holders

            worker = runtime.browser
            current = getattr(getattr(getattr(worker, "_context", None), "_impl_obj", None), "_connection", None)
            out["stale_browser_connections"] = stale_holders(worker, current)
        return out

    @app.post("/v1/desktop/open-folder", dependencies=[Depends(require_token)])
    def desktop_open_folder(body: dict[str, Any]) -> dict[str, Any]:
        """데이터·백업·진단·가이드 스킬 zip·스킬팩·영수증 그림 폴더 **여섯 중 하나만** 연다. 경로를 받지 않는다 — 받으면 아무 폴더나 여는 문이 된다."""
        import os

        which = str(body.get("which") or "")
        folders = {
            "data": runtime.config.data_dir,
            "backup": runtime.config.memory_backup_dir,
            "diagnostics": runtime.config.output_dir / "diagnostics",
            "guide_skill": guide_skill.documents,
            # 「내 스킬팩 넣기」 — 받은 폴더를 끌어다 놓을 자리(문서 폴더 안이라 가상화 밖이다).
            "skillpacks": runtime.config.skillpacks_dir,
            # 영수증 그림(`receipt.save_image`) — 첫 화면 카드의 「폴더 열기」.
            "receipts": runtime.config.documents_dir / "receipts",
        }
        folder = folders.get(which)
        if folder is None:
            return {"ok": False, "error": "unknown_folder"}
        folder.mkdir(parents=True, exist_ok=True)
        # ★ 스토어판이면 우리 프로세스가 보는 AppData 경로는 가상화된 보기다. 탐색기(패키지 밖)는 그 경로에서
        #   빈 폴더를 연다 — 밖의 앱이 여는 실제 경로로 바꿔 연다(2026-09-15 PC 의존성 정리).
        from .msix import external_path

        real = external_path(folder)
        from .file_open import open_folder_or_url

        open_folder_or_url(str(real))  # 고정된 폴더만 — 윈도우 탐색기 · 맥 파인더(2026-11-03)
        return {"ok": True, "path": str(real)}

    # ── 기억 복제 폴더 (W1-3) ────────────────────────────────────────────────
    # 앱을 지워도 대화·배운 사실이 남는다. 첫 실행 마법사가 세대를 보고 「이전 기억을 가져올까요?」를
    # 묻고, 설정 > 데이터가 「지금 백업」·「백업까지 지우기」를 부른다.
    @app.get("/v1/backup", dependencies=[Depends(require_token)])
    def backup_status() -> dict[str, Any]:
        return runtime.backup.status()

    @app.post("/v1/backup/now", dependencies=[Depends(require_token)])
    def backup_now() -> dict[str, Any]:
        return runtime.backup.create("manual")

    @app.post("/v1/backup/restore", dependencies=[Depends(require_token)])
    def backup_restore(body: dict[str, Any]) -> dict[str, Any]:
        return runtime.backup.restore(str(body.get("generation") or ""))

    @app.post("/v1/backup/delete", dependencies=[Depends(require_token)])
    def backup_delete(body: dict[str, Any]) -> dict[str, Any]:
        return runtime.backup.delete_all(str(body.get("confirmation") or ""))

    # ── 이어받기 (전략안 §44) ──────────────────────────────────────────────────
    @app.get("/v1/takeover/sessions", dependencies=[Depends(require_token)])
    def takeover_sessions(hours: float = 12.0) -> dict[str, Any]:
        return runtime.takeover.scan(hours=max(1.0, min(hours, 168.0)))

    @app.get("/v1/takeover", dependencies=[Depends(require_token)])
    def takeover_list(status: str = "") -> dict[str, Any]:
        return runtime.takeover.list(status=status)

    @app.post("/v1/takeover/pick", dependencies=[Depends(require_token)])
    def takeover_pick(body: dict[str, Any]) -> dict[str, Any]:
        return runtime.takeover.record_card(str(body.get("session_path") or ""))

    @app.get("/v1/takeover/review-context", dependencies=[Depends(require_token)])
    def takeover_review_context(cwd: str = "") -> dict[str, Any]:
        return {"context": runtime.takeover.review_context(cwd)}

    @app.post("/v1/takeover/{takeover_id}/accept", dependencies=[Depends(require_token)])
    def takeover_accept(takeover_id: int) -> dict[str, Any]:
        return runtime.takeover.accept(takeover_id)

    @app.post("/v1/takeover/{takeover_id}/cowork", dependencies=[Depends(require_token)])
    def takeover_cowork(takeover_id: int, body: dict[str, Any]) -> dict[str, Any]:
        return runtime.takeover.prepare_cowork(
            takeover_id,
            direction=str(body.get("direction") or "continue"),
            custom=str(body.get("custom") or ""),
        )

    @app.post("/v1/takeover/{takeover_id}/dismiss", dependencies=[Depends(require_token)])
    def takeover_dismiss(takeover_id: int) -> dict[str, Any]:
        return runtime.takeover.dismiss(takeover_id)

    @app.post("/v1/takeover/{takeover_id}/discard", dependencies=[Depends(require_token)])
    def takeover_discard(takeover_id: int) -> dict[str, Any]:
        return runtime.takeover.discard(takeover_id)

    @app.get("/v1/genimage/status", dependencies=[Depends(require_token)])
    def genimage_status() -> dict[str, Any]:
        """그림 모델이 이 PC 에서 바로 쓸 수 있나(2026-11-25) — 입력칸 + 단추의 「그림 만들기」가 이것을 보고 뜬다.
        능력 목록의 enabled 는 「등록됐다」일 뿐이라 쓰지 않는다(손님 PC 에서도 True 였다)."""
        try:
            ready = runtime.genimage_tools.runner.ready()
        except Exception as exc:  # noqa: BLE001 — 못 보면 「안 됨」(버튼을 안 띄운다)
            return {"ready": False, "problems": [f"check_failed: {exc.__class__.__name__}"]}
        out: dict[str, Any] = {"ready": bool(ready.get("ok")), "problems": list(ready.get("problems") or [])}
        # 받기 카드(11-25)가 한 번에 그리게 — 줄마다 크기 · 라이선스 · 받은 양. 못 읽으면 칸을 빼고 ready 는 그대로.
        try:
            out["models"] = runtime.genimage_models.status(GENIMAGE_PACK_ID)
        except Exception:  # noqa: BLE001
            pass
        return out

    # ── 그림 모델 받기(기본 기능 · 11-25 대표 「모델 없는 PC 에서 누르면 받을까요 카드 · 누른 것이 동의」) ──
    #   팩 받기 주소와 같은 모양(`PackModelsStatus`) — 팩이 아니라 켜기 단계가 없다.
    @app.get("/v1/genimage/models", dependencies=[Depends(require_token)])
    def genimage_models_status() -> dict[str, Any]:
        return runtime.genimage_models.status(GENIMAGE_PACK_ID)

    @app.post("/v1/genimage/models/fetch", dependencies=[Depends(require_token)])
    def genimage_models_fetch() -> dict[str, Any]:
        outcome = runtime.genimage_models.fetch(GENIMAGE_PACK_ID)
        if outcome.get("error") == "not_enough_disk":
            raise HTTPException(status_code=507, detail=outcome)
        return outcome

    @app.post("/v1/genimage/models/cancel", dependencies=[Depends(require_token)])
    def genimage_models_cancel() -> dict[str, Any]:
        return runtime.genimage_models.cancel(GENIMAGE_PACK_ID)

    # ── 그림 무대(11-26 대표 「현상으로 가자 · 실제 그림이랑 연결」) — 설계 docs/설계_그림무대_현상_2026-11-26.ko.md ──
    #   진행은 `genimage_stage` 사건으로 간다. 파일 · 단추는 그림 판 번호(gen_id) 하나만 받는다 — 경로 인자 없음.
    _GENIMAGE_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

    def _genimage_fail(exc: Exception) -> HTTPException:
        from .genimage.runner import GenImageError

        if isinstance(exc, GenImageError):
            return HTTPException(status_code=409, detail=str(exc))
        if isinstance(exc, FileNotFoundError):
            return HTTPException(status_code=404, detail=str(exc))
        return HTTPException(status_code=400, detail=str(exc))

    @app.post("/v1/genimage/draw", dependencies=[Depends(require_token)])
    async def genimage_draw(request: Request) -> dict[str, Any]:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body_must_be_object")
        try:
            return runtime.genimage_tools.draw(body)
        except Exception as exc:  # noqa: BLE001
            raise _genimage_fail(exc) from exc

    @app.get("/v1/genimage/{gen_id}/file/{name}", dependencies=[Depends(require_token)])
    def genimage_file(gen_id: str, name: str) -> Response:
        target = runtime.genimage_tools.file_for(gen_id, name)
        if target is None or target.suffix.lower() not in _GENIMAGE_MEDIA:
            raise HTTPException(status_code=404, detail="file_not_in_folder")
        return Response(content=target.read_bytes(), media_type=_GENIMAGE_MEDIA[target.suffix.lower()],
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/v1/genimage/{gen_id}/download", dependencies=[Depends(require_token)])
    def genimage_download(gen_id: str) -> dict[str, Any]:
        try:
            return runtime.genimage_tools.download(gen_id)
        except Exception as exc:  # noqa: BLE001
            raise _genimage_fail(exc) from exc

    @app.post("/v1/genimage/{gen_id}/reveal", dependencies=[Depends(require_token)])
    def genimage_reveal(gen_id: str) -> dict[str, Any]:
        try:
            return runtime.genimage_tools.reveal(gen_id)
        except Exception as exc:  # noqa: BLE001
            raise _genimage_fail(exc) from exc

    @app.post("/v1/genimage/{gen_id}/redo", dependencies=[Depends(require_token)])
    async def genimage_redo(gen_id: str, request: Request) -> dict[str, Any]:
        body = await request.json()
        try:
            return runtime.genimage_tools.redo(gen_id, str((body or {}).get("job_id") or ""))
        except Exception as exc:  # noqa: BLE001
            raise _genimage_fail(exc) from exc

    @app.get("/v1/capabilities", dependencies=[Depends(require_token)])
    def capabilities() -> dict[str, Any]:
        tools = runtime.gateway.list_tools()
        by_risk: dict[str, int] = {}
        for tool in tools:
            level = str(tool.get("risk_level") or "L0")
            by_risk[level] = by_risk.get(level, 0) + 1
        recipes = runtime.site_recipes.list_actions() if runtime.site_recipes else {"sites": []}
        return {
            "tools": tools,
            "tool_count": len(tools),
            "by_risk": by_risk,
            # 사이트 레시피 — 사람이 한 번 뚫으면 다음부터 안 막히는, 자율이 저절로
            # 늘어나는 유일한 축이다. 그런데 지금 몇 개인지 아무 데도 안 보였다.
            "recipes": recipes.get("sites", []),
            "sites": runtime.agent.atlas.known(),
        }

    @app.post("/v1/tools/execute", dependencies=[Depends(require_token)])
    def execute_tool(request: ToolRequest) -> dict[str, Any]:
        result = runtime.gateway.execute(request.name, request.arguments)
        return result.to_dict()

    @app.get("/v1/approvals", dependencies=[Depends(require_token)])
    def approvals(limit: int = 50, status: str = "") -> list[dict[str, Any]]:
        # 저장은 인자만 한다 — 사람이 읽을 칸(실제 경로·자리)은 보여 줄 때 붙인다.
        return [runtime.gateway.describe_approval(item) for item in runtime.store.list_approvals(limit, status)]

    # ★ 승인 카드의 사진 (2026-11-26 · 설계_레시피_발행승인). 발행 승인은 사람이 **완성 화면을 보고** 누른다 — 앱 카드 · 디스코드 카드가
    #   이 문 하나로 받는다. 경로는 **인자로 안 받는다**: 그 승인의 증거 기록(proof.screenshot · 게이트웨이가 만든 값)에서, 그것도
    #   브라우저 증거 폴더 안의 png 만 준다(쇼케이스 문과 같은 경로 순회 막기).
    @app.get("/v1/approvals/{nonce}/shot", dependencies=[Depends(require_token)])
    def approval_shot(nonce: str) -> Response:
        found = runtime.store.get_approval(nonce)
        if found is None:
            raise HTTPException(status_code=404, detail="approval_not_found")
        raw = str((found.get("proof") or {}).get("screenshot") or "") if isinstance(found.get("proof"), dict) else ""
        try:
            home = Path(runtime.config.browser_evidence_dir).resolve()
            target = Path(raw).resolve() if raw else None
        except (OSError, ValueError):
            target = None
        if target is None or not target.is_relative_to(home) or target.suffix.lower() != ".png":
            raise HTTPException(status_code=404, detail="approval_shot_outside_evidence")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="approval_shot_missing")
        return Response(content=target.read_bytes(), media_type="image/png",
                        headers={"Cache-Control": "private, max-age=600"})

    @app.post("/v1/approvals/{nonce}", dependencies=[Depends(require_token)])
    def decide_approval(nonce: str, request: ApprovalDecision) -> dict[str, Any]:
        decision = runtime.decide_approval(nonce, request.approve, request.answer)
        if decision is None:
            raise HTTPException(status_code=404, detail="approval_not_found")
        return decision

    @app.get("/v1/external-actions/{action_id}", dependencies=[Depends(require_token)])
    def external_action_preview(action_id: str) -> dict[str, Any]:
        preview = runtime.external_actions.public_preview(action_id)
        if preview is None:
            raise HTTPException(status_code=404, detail="external_action_not_found")
        return preview

    # ── people the camera knows ──────────────────────────────────────────────
    # These bypass the L2 approval that guards the model's equivalent tool, and
    # that is the intent: the gate exists so the model cannot write a
    # colleague's face to disk off a spoken sentence. A person pressing the
    # button in the app, holding the control token, *is* the human decision the
    # gate was asking for -- making them approve their own click twice would
    # only teach them to dismiss approval cards.
    @app.get("/v1/people", dependencies=[Depends(require_token)])
    def list_people() -> dict[str, Any]:
        if runtime.face_identity is None:
            return {"enabled": False, "registered": [], "ready": False}
        report = runtime.face_identity.available()
        return {"enabled": True, **report}

    @app.post("/v1/people/discover", dependencies=[Depends(require_token)])
    def discover_person(request: NewPersonRequest) -> dict[str, Any]:
        """Sweep the room and register whoever is not on file yet."""
        try:
            return runtime.person_tools.register_new_person({"name": request.name})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.delete("/v1/people/{name}", dependencies=[Depends(require_token)])
    def forget_person(name: str) -> dict[str, Any]:
        if runtime.face_identity is None:
            raise HTTPException(status_code=409, detail="face_recognition_disabled")
        return runtime.face_identity.forget(name)

    @app.post("/v1/agents/{job_id}/continue", dependencies=[Depends(require_token)])
    def continue_agent(job_id: str, request: ContinuationDecision) -> dict[str, Any]:
        try:
            return runtime.agent.continue_job(job_id, request.action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.websocket("/v1/ws")
    async def websocket_events(websocket: WebSocket) -> None:
        # ★ HTTP 미들웨어는 여기 안 걸린다 (2026-08-24).
        #
        # `@app.middleware("http")` 는 이름 그대로 HTTP 만 본다. 소켓은 통째로
        # 비켜 간다 — 문지기를 달아 놓고 **정작 실시간 이벤트 통로가 열려 있는**
        # 상태가 될 뻔했다. 토큰이 막아 주긴 하지만, 여는 범위는 여기서도 같아야
        # 한다. 한 곳만 좁히면 좁힌 줄 알고 넘어가게 된다.
        client = websocket.client.host if websocket.client else ""
        if not peer_guard.is_allowed(client, extra_allowed):
            await websocket.close(code=4403)
            return
        protocols = [
            item.strip()
            for item in websocket.headers.get("sec-websocket-protocol", "").split(",")
            if item.strip()
        ]
        protocol_token = protocols[1] if len(protocols) >= 2 and protocols[0] == "jarvis" else ""
        legacy_query_token = websocket.query_params.get("token", "")
        supplied_token = protocol_token or legacy_query_token
        if supplied_token != runtime.config.control_token:
            await websocket.close(code=4401)
            return
        await websocket.accept(subprotocol="jarvis" if protocol_token else None)
        cursor = runtime.events.sequence
        await websocket.send_json({"event": "connected", "sequence": cursor})
        # HUD가 꺼진 동안 승인 요청이 생기면 이벤트는 이미 지나가 있다. 새 소켓은
        # 현재 sequence부터 듣기 때문에 그 카드를 영원히 못 받고, 백엔드만
        # waiting_approval에 남는다. 연결 직후 아직 유효한 최신 승인 하나를 해당
        # 클라이언트에만 재생한다. 이벤트 버스에 다시 publish하지 않으므로 다른
        # 화면에 중복 카드를 만들지 않는다(잡 러너가 직렬이라 live pending은 하나다).
        pending = runtime.store.list_approvals(limit=1, status="pending")
        if pending:
            # ★ 11-16 맥 실측: 다시 붙을 때 날것 승인을 보내 `target`(팩 카드 · 질문 선택지 · 경로 이름표)이 빠졌다 —
            #   창을 다시 연 사람은 팩 켜기 카드 대신 「미리보기 없음 + 날것 값」 일반 카드를 봤다. 처음 보낼 때와 같이 설명을 붙인다.
            await websocket.send_json(
                {
                    "event": "approval_requested",
                    "sequence": cursor,
                    "timestamp": time.time(),
                    "payload": ui_i18n.translate_payload(runtime.gateway.describe_approval(pending[0])),
                    "replayed": True,
                }
            )
        try:
            while True:
                records = await asyncio.to_thread(runtime.events.wait_since, cursor, 15.0)
                if not records:
                    await websocket.send_json({"event": "heartbeat", "sequence": cursor})
                    continue
                for record in records:
                    await websocket.send_json(ui_i18n.translate_payload(record.to_dict()))
                    cursor = record.seq
        except WebSocketDisconnect:
            return

    return app


def __getattr__(name: str) -> Any:
    """`alture_jarvis.api:app` 은 **쓰일 때** 만든다 (2026-10-09).

    여기에 `app = create_app()` 가 있었다. 그러면 이 모듈을 **불러오기만 해도** 기본 설정으로 런타임이 통째로 만들어지고,
    기본 뿌리(사용자의 앱 데이터 폴더)의 DB 가 열린다. `create_app` 만 가져다 쓰려는 시험 수십 개가 그 문을 지났다 —
    손자리를 깔아 둔 PC 에서 시험을 돌리면 수집 단계에서 **진짜 설치본의 DB** 를 여는 것이다. 시험 쪽에
    「임시 폴더 밖의 DB 는 거절」을 넣고서야 드러났다(그 문은 수집이 끝난 뒤에 서서, 이 불러오기는 그 전에 지나갔다).

    서버를 띄우는 쪽(`__main__` 의 `uvicorn.run("alture_jarvis.api:app")`)은 이름으로 `app` 을 찾으니 그대로 된다.
    """
    if name == "app":
        instance = create_app()
        globals()["app"] = instance
        return instance
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
