"""확장 실행 문 — 가두개 측정 · 가둔 시험 · 허용 (ADR-SDK-1 · 12-03).

순서는 바꿀 수 없다: 이 PC 에서 가두개가 증명(proven)되지 않았으면 남의 코드는 0회 실행 → 시험이 같은 지문(digest)으로 통과해야
「허용」 가능 → 허용은 지문 하나에만 걸리고, 파일이 한 바이트라도 바뀌면 다시 처음부터.
"""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import TypeAdapter, ValidationError

from . import extension_jail, peer_guard
from .human_turn_approval import consume_native_click
from .extension_manifest import ExtensionProblem, Identifier, Version, parse_manifest, relative_path

_lock = threading.Lock()
_ID = TypeAdapter(Identifier)
_VER = TypeAdapter(Version)


def _ident(body: dict[str, Any]) -> tuple[str, str]:
    try:
        return _ID.validate_python(body.get("extension_id")), _VER.validate_python(body.get("version"))
    except ValidationError:
        raise HTTPException(status_code=400, detail="invalid_extension_id_or_version") from None


def _trial_path(data_dir: Path, extension_id: str, version: str) -> Path:
    return Path(data_dir) / "ext_trials" / f"{extension_id}@{version}.json"


def _allowed_path(data_dir: Path) -> Path:
    return Path(data_dir) / "ext_allowed.json"


def load_allowed(data_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads(_allowed_path(data_dir).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def last_trial(data_dir: Path, extension_id: str, version: str) -> dict[str, Any] | None:
    try:
        return json.loads(_trial_path(data_dir, extension_id, version).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def isolation_view(data_dir: Path) -> dict[str, Any]:
    """미리보기 화면용 — 잰 적 없으면 「아직 안 잼」(proven False)."""
    if not extension_jail.supported():
        return {"isolation_proven": False, "reason": "os_not_supported_yet", "isolation": None}
    cached = extension_jail.cached_isolation(data_dir)
    if not cached:
        return {"isolation_proven": False, "reason": "not_measured", "isolation": None}
    return {"isolation_proven": bool(cached.get("proven")), "reason": cached.get("reason"), "isolation": cached}


def row_state(data_dir: Path, report: dict[str, Any]) -> dict[str, Any]:
    """확장 한 줄의 시험 · 허용 상태. can_allow = 증명 ∧ 같은 지문으로 시험 통과 ∧ 아직 허용 전."""
    ext_id, version, digest = report.get("id"), report.get("version"), report.get("package_digest")
    if not (ext_id and version and digest) or report.get("status") != "preview":
        return {"trial": None, "allowed": False, "can_allow": False}
    trial = last_trial(data_dir, ext_id, version)
    fresh = bool(trial and trial.get("digest") == digest)
    allowed = load_allowed(data_dir).get(f"{ext_id}@{version}", {}).get("digest") == digest
    proven = isolation_view(data_dir)["isolation_proven"]
    from .extension_model_check import last_result
    checked = last_result(data_dir, ext_id, version)
    return {"trial": trial if fresh else None, "allowed": allowed,
            "can_allow": bool(proven and fresh and trial.get("passed") and not allowed),
            "model_check": checked if checked and checked.get("digest") == digest else None}


def extension_run_router(data_dir: Path, documents_dir: Path, require_token: Callable[..., Any],
                         token_path: Callable[[], Path | None], runtime: Any = None) -> APIRouter:
    router = APIRouter()
    model_checks: dict[str, threading.Thread] = {}

    def _loopback(request: Request) -> None:
        if not peer_guard.is_loopback(request.client.host if request.client else ""):
            raise HTTPException(status_code=403, detail="loopback_only")

    def _folder(extension_id: str, version: str) -> Path:
        try:
            relative_path(extension_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid_extension_id") from None
        return Path(documents_dir) / "extensions" / extension_id / version

    @router.post("/v1/extensions/isolation", dependencies=[Depends(require_token)])
    def measure(request: Request) -> dict[str, Any]:
        _loopback(request)
        if not extension_jail.supported():
            return {"isolation_proven": False, "reason": "os_not_supported_yet", "isolation": None}
        with _lock:
            try:
                result = extension_jail.measure_isolation(data_dir, token_path=token_path())
            except extension_jail.JailError as exc:
                return {"isolation_proven": False, "reason": "probe_failed", "detail": str(exc), "isolation": None}
        return {"isolation_proven": bool(result.get("proven")), "reason": result.get("reason"), "isolation": result}

    @router.post("/v1/extensions/trial", dependencies=[Depends(require_token)])
    def run_trial(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _loopback(request)
        from .extension_check import inspect_extension

        extension_id, version = _ident(body)
        folder = _folder(extension_id, version)
        if not isolation_view(data_dir)["isolation_proven"]:
            raise HTTPException(status_code=409, detail="isolation_unproven_on_this_os")
        report = inspect_extension(folder)
        if report.snapshot is None:
            raise HTTPException(status_code=409, detail="preview_blocked")
        try:
            m = parse_manifest(report.snapshot.files["sonjari-ext.json"], folder)
        except (ExtensionProblem, ValueError):
            raise HTTPException(status_code=409, detail="preview_blocked") from None
        if m.runtime != "python":
            raise HTTPException(status_code=409, detail="runtime_not_supported_yet")
        files = {k: v for k, v in report.snapshot.files.items() if k != "sonjari-ext.json"}
        with _lock:
            result = extension_jail.trial(
                data_dir, extension_id=m.id, version=m.version, digest=report.snapshot.digest, files=files,
                entry=m.entry, cwd=m.server.cwd, checks=[c.model_dump() for c in m.checks],
                seconds=m.limits.seconds, memory_mib=m.limits.memory_mib, response_bytes=m.limits.response_bytes)
        result["at"] = time.time()
        path = _trial_path(data_dir, m.id, m.version)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return result

    @router.post("/v1/extensions/allow", dependencies=[Depends(require_token)])
    def allow(request: Request, body: dict[str, Any], x_ext_click: str = Header("")) -> dict[str, Any]:
        """허용은 앱 창의 실제 클릭으로만 — 네이티브 확인 창이 쓴 일회용 확인표(클릭 · 지문에 묶임)를 한 번 소비한다.
        토큰만으로는 허용할 수 없다(클로드 · 스크립트가 HTTP 로 「허용」을 만들 수 없게)."""
        _loopback(request)
        from .extension_check import inspect_extension

        extension_id, version = _ident(body)
        digest = str(body.get("digest") or "")
        try:
            consume_native_click(Path(data_dir), x_ext_click, f"extension:{extension_id}@{version}",
                                 {"action": "allow", "digest": digest})
        except PermissionError:
            raise HTTPException(status_code=403, detail="human_approval_required") from None
        folder = _folder(extension_id, version)
        report = inspect_extension(folder)
        if report.snapshot is None or report.snapshot.digest != digest:
            raise HTTPException(status_code=409, detail="digest_changed")   # 화면에서 본 판과 지금 파일이 다르다
        state = row_state(data_dir, report)
        if not state["can_allow"]:
            raise HTTPException(status_code=409, detail="not_allowable")
        with _lock:
            allowed = load_allowed(data_dir)
            allowed[f"{extension_id}@{version}"] = {"digest": digest, "at": time.time()}
            _allowed_path(data_dir).write_text(json.dumps(allowed, ensure_ascii=False), encoding="utf-8")
        return {"ok": True, "allowed": True, "digest": digest}

    @router.post("/v1/extensions/model-check", dependencies=[Depends(require_token)])
    def model_check(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        """그 PC 모델로 N번(기본 5) — 허용된 같은 지문의 확장만. 오래 걸려 뒤에서 돌고 결과는 파일로 남는다."""
        _loopback(request)
        from . import extension_model_check
        from .extension_check import inspect_extension

        extension_id, version = _ident(body)
        if runtime is None:
            raise HTTPException(status_code=503, detail="runtime_unavailable")
        folder = _folder(extension_id, version)
        report = inspect_extension(folder)
        allowed = load_allowed(data_dir).get(f"{extension_id}@{version}", {})
        if report.snapshot is None or allowed.get("digest") != report.snapshot.digest:
            raise HTTPException(status_code=409, detail="not_allowed_or_changed")
        trial = last_trial(data_dir, extension_id, version) or {}
        if trial.get("digest") != report.snapshot.digest or not trial.get("tools"):
            raise HTTPException(status_code=409, detail="trial_first")
        m = parse_manifest(report.snapshot.files["sonjari-ext.json"], folder)
        key = f"{extension_id}@{version}"
        if key in model_checks and model_checks[key].is_alive():
            return {"ok": True, "running": True}
        n = max(1, min(int(body.get("n") or 5), 10))

        def work() -> None:
            out = extension_model_check.run(
                runtime, extension_id=m.id, version=m.version, digest=report.snapshot.digest,
                tool=trial["tools"][0], arguments=dict(m.checks[0].arguments), expected=m.checks[0].expected, n=n)
            path = extension_model_check.result_path(data_dir, m.id, m.version)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        model_checks[key] = threading.Thread(target=work, daemon=True)
        model_checks[key].start()
        return {"ok": True, "running": True, "n": n}

    @router.post("/v1/extensions/revoke", dependencies=[Depends(require_token)])
    def revoke(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _loopback(request)
        extension_id, version = _ident(body)
        key = f"{extension_id}@{version}"
        with _lock:
            allowed = load_allowed(data_dir)
            removed = allowed.pop(key, None) is not None
            _allowed_path(data_dir).write_text(json.dumps(allowed, ensure_ascii=False), encoding="utf-8")
        return {"ok": True, "removed": removed}

    return router
