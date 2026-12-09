"""답 속 「▶ 실행」 문 + 「설정 열기」 문 (2026-12-07 · 설계_파일칸_실행단추 §3).

**사람이 누를 때만 실행한다.** 이 문들은 앱 화면 전용이다 — 토큰이 있어야 하고, 모델 · 에이전트 · MCP 도구 목록에는 없다
(시험: `test_run_api_1207.py` 가 모든 도구 목록과 소스를 훑어 이 문 이름이 없음을 본다).

왜 이렇게 좁게 짰나 — 답은 웹 페이지를 읽고 쓴다. 페이지에 숨은 지시가 답의 명령 칸으로 섞일 수 있다.
그래서 사람이 **전문을 보고** 누르는 한 단계가 마지막 막음이다. 그 단계가 새지 않게:

1. `prepare` 가 명령 전문의 sha256(명령 + 셸)에 묶인 **일회용 확인표**를 서버에만 쓴다(60초). 화면이 들고 있는 것은 확인표 글자뿐이다.
2. `execute` 는 **서버가 기억한 명령**을 돌린다. 화면이 명령을 다시 보내도 해시가 다르면 거절하고 확인표를 태운다(바꿔치기).
3. 지움 · 관리자 등급은 `confirmed_high: true` 가 있어야 한다(없으면 확인표는 살려 둔다 — 체크하고 다시 누르면 된다).
4. 등급은 **기존 `LocalComputer._shell_risk` 하나**로 매긴다(두 벌이면 갈린다 · 사고 Q). 아래 `classify` 는 그 등급을 **올리기만** 한다.
5. 셸 실행은 기존 `LocalComputer.run_shell` 을 쓴다. 인자 없는 `http.server` 와 숫자 포트만 준 형식은 작업 폴더 미리보기로 띄운다.

한계(정직하게): 확인표는 「`prepare` 를 부른 토큰 보유자」를 증명할 뿐 「진짜 사람 클릭」은 아니다. 확장 허용 문(12-03)은 네이티브(러스트)
확인 창이 쓴 클릭 표를 소비해 그것까지 막지만, 이 문은 답 속 한 줄을 누르는 가벼운 길이라 화면 클릭 + 전문 보이기 + 등급 + 고위험 재확인까지다.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from . import code_consent, peer_guard
from .jobs import JobStore
from .local_computer import _SHELL_FORBIDDEN_PATHS, _SHELL_NEVER, _SETTINGS_PAGES, settings_page
from .models import RiskLevel

TICKET_TTL_SEC = 60.0
_KEEP_USED_SEC = 300.0
_MAX_TICKETS = 64
_MAX_COMMAND = 2000          # run_shell 의 상한과 같다
_MAX_RUNNING = 2
RUN_JOB_ID = "human_run"     # 사람이 누른 명령의 작업 자리(작업 폴더 아래 한 칸)

# 윈도우는 PowerShell 한 가지, 그 밖은 /bin/sh 한 가지만 실제로 돈다(`run_shell`). 맞지 않는 셸은 돌리지 않고 「복사해서 직접」으로 돌려보낸다.
_POWERSHELL = frozenset({"powershell", "pwsh", "ps1"})
_POSIX = frozenset({"bash", "sh", "zsh"})
_KNOWN_SHELLS = _POWERSHELL | _POSIX | {"cmd"}
_HTTP_PREVIEW = re.compile(r"(?:python3?|py)[ \t]+-m[ \t]+http\.server(?:[ \t]+([0-9]{1,5}))?")

#: 사람 눈에 안 보이거나 줄 모양을 속이는 글자 — 화면에 보인 명령과 돌아갈 명령이 달라 보이게 하는 길(방향 바꿈 · 폭 없음 · 제어문자).
_HIDDEN_CHARS = re.compile("[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f​-‏‪-‮⁠-⁤⁦-⁩﻿]")

#: **올리기만** 하는 겹침 — `_shell_risk` 가 낮게 매겨도 사람 화면에서는 「지움 · 관리자」로 보여야 하는 것들.
_HIGH = re.compile(
    r"\b(?:remove-item|remove-\w+|rm|del|erase|rmdir|rd|format-volume|clear-disk|clear-recyclebin|"
    r"stop-process|stop-computer|restart-computer|shutdown|taskkill|kill|killall|sudo|runas|su|"
    r"mkfs|dd|chmod|chown)\b|-verb\s+runas|git\s+(?:reset\s+--hard|clean)|\bcurl\b[^|\n]*\|\s*(?:sh|bash|iex)|\biex\b|invoke-expression",
    re.IGNORECASE,
)
#: 이름은 「보기만」 목록에 있지만 **자기 코드를 도는** 프로그램 — 무엇을 하는지 이름으로는 모른다. 화면에서는 읽기만으로 보이면 안 된다.
_CODE_RUNNERS = frozenset({"python", "py", "node", "npm", "pnpm", "yarn", "cargo", "pytest", "ruff", "mypy"})

_CATEGORIES = {"read": "읽기만", "change": "설정 바꿈", "high": "지움 · 관리자"}


def _now() -> float:
    return time.monotonic()


def command_hash(command: str, shell: str) -> str:
    return hashlib.sha256(f"{shell}\x00{command}".encode("utf-8")).hexdigest()


def classify(local: Any, command: str) -> dict[str, Any]:
    """기존 `_shell_risk` 등급 + 올리기만 하는 겹침. 반환: {risk: 'L1'…, category: read|change|high}."""
    base = RiskLevel.parse(local._shell_risk({"command": command}))
    read_only = bool(local._shell_looks_read_only(command))
    level = base
    # 자동 실행 설정이 켜져 있으면 `_shell_risk` 가 바꾸는 명령도 L1 로 내린다 — 모델 쪽 승인 생략일 뿐, 사람 화면의 표는 그대로 「바꿈」이어야 한다.
    if not read_only and level < RiskLevel.L2:
        level = RiskLevel.L2
    if level < RiskLevel.L2:
        heads = {local._shell_head(piece) for piece in re.split(r"&&|\|\||;|\|", command) if piece.strip()}
        if heads & _CODE_RUNNERS:
            level = RiskLevel.L2
    high = level >= RiskLevel.L3 or (level >= RiskLevel.L2 and bool(_HIGH.search(command)))
    category = "high" if high else ("read" if level <= RiskLevel.L1 else "change")
    return {"risk": f"L{int(level)}", "category": category, "high": high}


def blocked_reason(local: Any, command: str) -> str:
    """`run_shell` 이 어차피 거절할 명령은 확인표를 내기 전에 알린다(같은 규칙 · 새 규칙 없음)."""
    if _SHELL_NEVER.search(command):
        return "security_setting_change_blocked"
    if _SHELL_FORBIDDEN_PATHS.search(command):
        return "system_folder_blocked"
    if not local._shell_looks_read_only(command) and local.names_our_own_install(command):
        return "own_install_blocked"
    return ""


class RunTickets:
    """일회용 확인표 장부 — 서버 메모리에만. 다시 떠도 사라지고, 한 번 쓰면 끝이다."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: dict[str, dict[str, Any]] = {}

    def _prune(self, now: float) -> None:
        for key in [k for k, row in self._rows.items() if now > row["expires"] + _KEEP_USED_SEC]:
            del self._rows[key]
        while len(self._rows) >= _MAX_TICKETS:           # 쌓이지 않게 — 가장 오래된 것부터
            del self._rows[min(self._rows, key=lambda k: self._rows[k]["expires"])]

    def issue(self, command: str, shell: str, info: dict[str, Any], *, job_id: str = "") -> tuple[str, float]:
        now = _now()
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            self._prune(now)
            self._rows[ticket] = {"command": command, "shell": shell, "hash": command_hash(command, shell), "job_id": job_id,
                                  "high": bool(info["high"]), "expires": now + TICKET_TTL_SEC, "used": False}
        return ticket, TICKET_TTL_SEC

    def consume(self, ticket: str, *, shown_command: str | None, confirmed_high: bool) -> dict[str, Any]:
        """검사를 다 지나면 확인표를 쓴 것으로 하고 그 행을 돌려준다. 못 지나면 HTTPException(409/403)."""
        now = _now()
        with self._lock:
            row = self._rows.get(str(ticket or ""))
            if row is None:
                raise HTTPException(status_code=409, detail="ticket_unknown")
            if row["used"]:
                raise HTTPException(status_code=409, detail="ticket_used")
            if now > row["expires"]:
                row["used"] = True
                raise HTTPException(status_code=409, detail="ticket_expired")
            # 장부가 들고 있는 명령이 발급 때 해시와 같은가 + 화면이 다시 보낸 명령이 있으면 그것도 같은가.
            same_store = hmac.compare_digest(command_hash(row["command"], row["shell"]), row["hash"])
            same_shown = shown_command is None or hmac.compare_digest(command_hash(shown_command, row["shell"]), row["hash"])
            if not (same_store and same_shown):
                row["used"] = True          # 바꿔치기 시도 — 이 확인표는 태운다
                raise HTTPException(status_code=409, detail="command_changed")
            if row["high"] and confirmed_high is not True:
                raise HTTPException(status_code=403, detail="high_risk_confirmation_required")   # 확인표는 살린다
            row["used"] = True
            return dict(row)


def _preview_root(local: Any, store: JobStore | None, job_id: str) -> Path:
    if not job_id:
        return local.job_workspace(RUN_JOB_ID, create=True)
    if store is None:
        raise ValueError("preview_workspace_unavailable")
    job = store.get_job(job_id)
    if not job or job.get("status") != "completed":
        raise ValueError("preview_workspace_unavailable")
    delegated = store.delegated_workspace(job_id)
    if delegated:
        root = Path(delegated["scope"]["workspace"])
        if code_consent.identity(root) != delegated["workspace_id"]:
            raise ValueError("preview_workspace_unavailable")
        return root
    return local.code_workspace(job_id) or local.project_folder(job_id) or local.job_workspace(job_id)


def run_router(require_token: Callable[..., Any], local_computer: Callable[[], Any],
               tickets: RunTickets | None = None, *, store: JobStore | None = None) -> APIRouter:
    router = APIRouter()
    book = tickets or RunTickets()
    running = {"n": 0}
    gate = threading.Lock()

    def _loopback(request: Request) -> None:
        if not peer_guard.is_loopback(request.client.host if request.client else ""):
            raise HTTPException(status_code=403, detail="loopback_only")

    @router.post("/v1/run/prepare", dependencies=[Depends(require_token)])
    def prepare(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _loopback(request)
        command = body.get("command")
        shell = str(body.get("shell") or "").strip().lower()
        if not isinstance(command, str) or not command.strip():
            raise HTTPException(status_code=400, detail="command_required")
        if len(command) > _MAX_COMMAND:
            raise HTTPException(status_code=400, detail="command_too_long")
        if _HIDDEN_CHARS.search(command):
            raise HTTPException(status_code=400, detail="command_has_hidden_characters")
        wanted = _POWERSHELL if os.name == "nt" else _POSIX
        preview = _HTTP_PREVIEW.fullmatch(command.strip())
        if shell == "auto" and preview:
            shell = "powershell" if os.name == "nt" else "sh"
        if shell not in _KNOWN_SHELLS:
            raise HTTPException(status_code=400, detail="shell_unknown")
        if shell not in wanted:
            # 이 PC 의 셸이 아니다 — 돌리면 엉뚱하게 해석된다. 복사해서 직접.
            raise HTTPException(status_code=409, detail="shell_not_supported_here")
        local = local_computer()
        reason = blocked_reason(local, command)
        if reason:
            raise HTTPException(status_code=403, detail=reason)
        info = classify(local, command)
        job_id = body.get("job_id")
        ticket, ttl = book.issue(command, shell, info, job_id=job_id if preview and isinstance(job_id, str) else "")
        return {"ticket": ticket, "expires_in_sec": ttl, "command": command, "shell": shell,
                "risk": info["risk"], "category": info["category"], "high": info["high"],
                "command_sha256": command_hash(command, shell)}

    @router.post("/v1/run/execute", dependencies=[Depends(require_token)])
    def execute(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _loopback(request)
        shown = body.get("command")
        row = book.consume(str(body.get("ticket") or ""), shown_command=shown if isinstance(shown, str) else None,
                           confirmed_high=body.get("confirmed_high") is True)
        with gate:
            if running["n"] >= _MAX_RUNNING:
                raise HTTPException(status_code=429, detail="too_many_running")
            running["n"] += 1
        try:
            local = local_computer()
            try:
                if preview := _HTTP_PREVIEW.fullmatch(row["command"].strip()):
                    port = int(preview[1] or "8000")
                    if port > 65535:
                        raise ValueError("preview_port_invalid")
                    root = _preview_root(local, store, row["job_id"])
                    address = local.start_workspace_preview(root, port)
                    return {"ok": True, "exit_code": None, "timed_out": False, "output": address,
                            "preview_url": address, "took_ms": None, "secrets_hidden": 0}
                result = local.run_shell({"command": row["command"], "timeout_sec": 120, "__job_id": RUN_JOB_ID})
            except PermissionError as exc:     # 거부 목록 — prepare 를 지난 뒤 규칙이 바뀐 경우까지 한 번 더 막는다
                raise HTTPException(status_code=403, detail=str(exc)[:300]) from None
            except (ValueError, RuntimeError, OSError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)[:300]) from None
        finally:
            with gate:
                running["n"] -= 1
        out = "".join(part for part in (result.get("stdout"), result.get("stderr")) if part)
        return {"ok": bool(result.get("verified")), "exit_code": result.get("exit_code"),
                "timed_out": bool(result.get("timed_out")), "output": out, "took_ms": result.get("took_ms"),
                "secrets_hidden": result.get("secrets_hidden", 0)}

    @router.get("/v1/settings-pages", dependencies=[Depends(require_token)])
    def pages(request: Request) -> dict[str, Any]:
        _loopback(request)
        return {"pages": sorted({v for v in _SETTINGS_PAGES.values() if v != "ms-settings:"})}

    @router.post("/v1/settings-page", dependencies=[Depends(require_token)])
    def open_settings(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _loopback(request)
        name = str(body.get("name") or "")
        page = settings_page(name)
        if page is None:
            raise HTTPException(status_code=400, detail="settings_page_not_allowed")
        if os.name != "nt":
            raise HTTPException(status_code=409, detail="settings_unsupported_here")
        os.startfile(page)  # noqa: S606 — 정해 둔 ms-settings: 주소만(`settings_page` 가 목록 밖은 None)
        return {"ok": True, "opened": page}

    return router
