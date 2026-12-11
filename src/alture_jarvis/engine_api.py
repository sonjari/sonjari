"""Windows text-engine settings for the desktop server."""
from __future__ import annotations

import json
import math
import os
import statistics
import subprocess
import sys
from collections import OrderedDict
from datetime import UTC, datetime
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock, Thread
from typing import Literal
from uuid import UUID

from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, Field, StrictBool

from . import engine_runtime as er
from .config import JarvisConfig, keep_private, setting
from .engine_assets import AssetError, EngineAssets, variant_for_capability
from .engine_bridge import MANAGED
from .engine_prepare import mode_catalog
from .model_catalog import QWEN4
from .model_setup import read_selection
from .settings import read_text_engine
from .strata_runtime import is_selected

PAUSED_FEATURES = (
    "짝지은 기기는 이 PC의 Qwen4를 사용합니다.",
    "Ollama 전용 모델과 헤르메스 모델 빌려 쓰기가 쉽니다.",
    "그림·영상·3D를 굽는 동안 엔진이 그래픽카드를 비웁니다.",
    "끄면 Ollama 를 원래대로 되살립니다.",
)


def receipt_summary(path):
    try:
        with path.open("rb") as stream:
            # Receipts contain counters only. Bound reads even on a long-running installation.
            end = stream.seek(0, 2)
            stream.seek(max(0, end - 65536))
            if end > 65536:
                stream.readline(65536)
            lines = stream.read().splitlines()[-10:]
    except FileNotFoundError:
        return None, None
    first = []
    cached = total = 0
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(row, dict) or row.get("status") != "ok" or row.get("prime"):
            continue
        value = row.get("first_chunk_s")
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            first.append(value)
        c, p = row.get("cache_n"), row.get("prompt_n")
        if type(c) is int and type(p) is int and min(c, p) >= 0:
            cached += c
            total += c + p
    return statistics.median(first) if first else None, cached / total if total else None


_VISIBLE_KEEP = 2048


def _recent_visible(path):
    recent = OrderedDict()
    try:
        with path.open("rb") as stream:
            end = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, end - 1024 * 1024))
            lines = stream.read(1024 * 1024).splitlines()[-_VISIBLE_KEEP:]
    except OSError:
        return recent
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict) and isinstance(row.get("job_id"), str) and row.get("kind") in ("tool", "answer"):
            recent[row["job_id"], row["kind"]] = None
    return recent


def _safe_pagefile_state():
    try:
        return er.pagefile_state()
    except Exception:  # noqa: BLE001 — 안내용이라 못 읽으면 없음
        return None


def device_memory():
    cmd = ["nvidia-smi", "-i", setting("JARVIS_LLAMA_GPU", "0"),
           "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"]
    try:
        line = subprocess.check_output(cmd, text=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        name, total, used = line.strip().rsplit(",", 2)
        return name.strip(), int(total), int(used)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, None, None


def _select(mode):
    # The normal entry point absorbs inherited JARVIS_* before building the app.
    # Explicit process overrides used by embedding callers follow the same selection.
    # 물려받은 환경 값은 지워서 저장한 선택이 이기게 한다(환경에서 설정을 읽거나 쓰지 않는다 · test_our_settings_stay_out_of_the_environment).
    os.environ.pop("JARVIS_TEXT_ENGINE", None)
    keep_private("JARVIS_TEXT_ENGINE", mode, override=True)


def model_present(data, variant=None):
    variant = variant or er.managed_distribution()
    _, path = er.engine_files(data, variant)
    try:
        return (er.managed_files_ready(data, variant) and path.suffix.lower() == ".gguf" and
                all(p.is_file() for p in er.model_shards(path)))
    except (OSError, ValueError):
        return False


class EngineSettings:
    def __init__(self, runtime):
        self.runtime = runtime
        self.config = runtime.config
        self.data = Path(self.config.data_dir)
        self.lock = RLock()
        self.service = None
        self.original = {}
        self.assets = EngineAssets(self.data, install_guard=lambda: er.asset_install_guard(self.data))
        self.start_lease_recovery = lambda: None
        self.fallback_error = None
        self.pull_thread = None
        self.pull_requested = False
        self.pull_wizard = False

    def _choose_assets(self, variant):
        if variant and self.assets.variant != variant and not self.assets.installing():
            self.assets = EngineAssets(self.data, variant=variant,
                                      install_guard=lambda: er.asset_install_guard(self.data))

    def route(self):
        cfg = self.config
        if not self.runtime.ollama_keeper.pause_for_engine():
            raise HTTPException(409, "busy")
        self.original = {k: getattr(cfg, k) for k in
                         ("ollama_base_url", "model_roles", "ollama_autostart", "ollama_num_ctx", "model_num_ctx")}
        _select("llamacpp")
        er.configure(cfg)
        service = er.EngineService(cfg)
        self._choose_assets(service.assets.variant)
        self.service = service
        service.customer_checks = True
        service.can_probe = lambda: er.engine_idle(self.runtime)
        # 종료 스레드가 전환 잠금을 기다리면 끄기와 교착한다.
        service.on_failure = lambda error: Thread(target=self.fallback, args=(service, error), daemon=True).start()
        self.runtime.setup_service.engine_pictures = self.pictures

    def fallback(self, service, error):
        with self.lock:
            if self.service is not service or service.stop_event.is_set():
                return
            self.fallback_error = error
            self.unroute()
            self.start_lease_recovery()

    def benchmark(self, retune=False, *, skip_wizard=False):
        with self.lock:
            service = self.service
            if skip_wizard:
                self.pull_wizard = False
                if service:
                    service.tune.skip_wizard()
                return {"ok": True, **(service.tune.view if service else {"state": "disabled"})}
            if retune:
                return {"ok": False, "error": "wizard_only"}
            return {"ok": True, **service.tune.view} if service else {"ok": False, "error": "engine_off"}

    def requirements(self, total, assets, cuda=None):
        tiers = er.profiles_for(total) if total else ()
        driver, capability = cuda if cuda is not None else er.cuda_details() if tiers else (None, None)
        variant = variant_for_capability(capability) or self.assets.variant
        try:
            ram, commit = er.memory_room()
        except OSError:
            ram, commit = None, None
        physical = er.installed_memory_gib()
        reason = er.customer_ram_problem(physical)
        blockers = [reason] if reason else []
        if not tiers:
            blockers.append("gpu_memory")
        elif not er.manual_install() and (problem := er.cuda_problem(driver, capability)):
            blockers.append(problem)
        if tiers and (ram is None or not any(ram >= p.min_ram_gib for p in tiers)):
            blockers.append("ram")
        elif tiers and (commit is None or not any(not er.profile_problem(p, total, 0, ram, commit) for p in tiers)):
            blockers.append("commit")
        if assets["disk_free"] < assets["required_free"]:
            blockers.append("disk_space")
        return {"min_driver": variant.min_driver, "driver": driver, "gpu_generations": list(variant.generations.values()),
                "physical_ram_gib": round(physical, 1),
                "gpu_mib": 11700, "free_ram_gib": round(ram, 1) if ram is not None else None,
                "free_commit_gib": round(commit, 1) if commit is not None else None,
                "min_ram_gib": min((p.min_ram_gib for p in tiers), default=10),
                "min_commit_gib": min((p.min_commit_gib or p.min_ram_gib for p in tiers), default=9),
                "disk_free": assets["disk_free"], "blockers": blockers,
                # 12-10: 커밋 부족일 때 화면이 「가상 메모리 꺼짐 · 고정 · 자동」에 맞춰 다음 한 걸음을 말하고 설정 창을 연다.
                "pagefile": _safe_pagefile_state() if "commit" in blockers else None}

    def download(self, action):
        if sys.platform != "win32" or self.runtime.setup_service.is_satellite:
            raise HTTPException(409, "unsupported")
        if action == "cancel":
            self.pull_requested = False
            self.pull_wizard = False
            return self.assets.cancel()
        if self.service:
            raise HTTPException(409, "busy")
        total = device_memory()[1]
        cuda = er.cuda_details() if total else (None, None)
        self._choose_assets(variant_for_capability(cuda[1]))
        reasons = self.requirements(total, self.assets.status(), cuda)["blockers"]
        if reasons:
            raise HTTPException(409, reasons[0])
        if self.fallback_error in {"runtime_integrity", "model_integrity"}:
            started = self.assets.start(repair=True)
            self.fallback_error = None
            return started
        return self.assets.start()

    def delete_assets(self):
        with self.lock:
            if sys.platform != "win32" or self.runtime.setup_service.is_satellite:
                raise HTTPException(409, "unsupported")
            if self.service or self.assets.installing() or (self.pull_thread and self.pull_thread.is_alive()):
                raise HTTPException(409, "engine_busy")
            try:
                self.assets.remove()
            except (AssetError, OSError) as exc:
                raise HTTPException(409, str(exc) if isinstance(exc, AssetError) else "asset_delete_failed") from exc
            self.runtime.settings.save_text_engine("ollama")
            _select("ollama")
            self.pull_requested = self.pull_wizard = False
            self.pull_thread = None
            self.fallback_error = None
            return self.status()

    def setup_pull_status(self):
        if not self.pull_requested and not self.pull_thread:
            return None
        value = self.assets.status()
        status = value["status"]
        return {**value, "model_key": QWEN4.key,
                "status": "done" if status == "ready" else "failed" if status in ("failed", "cancelled")
                else "pulling", "phase": status}

    def setup_pull(self, apply, *, wizard_tune=False):
        with self.lock:
            try:
                self.download("start")
            except HTTPException as exc:
                return {"ok": False, "error": exc.detail}
            self.pull_requested = True
            if apply and not (self.pull_thread and self.pull_thread.is_alive()):
                self.pull_wizard = wizard_tune
                self.pull_thread = Thread(target=self._activate_after_pull, daemon=True)
                self.pull_thread.start()
            return {"ok": True, **(self.setup_pull_status() or {})}

    def _activate_after_pull(self):
        worker = self.assets.worker
        if worker:
            worker.join()
        with self.lock:
            if self.pull_requested and self.assets.status()["status"] == "ready":
                try:
                    self.switch(True, wizard_tune=self.pull_wizard)
                except HTTPException as exc:
                    self.fallback_error = str(exc.detail)
                finally:
                    self.pull_wizard = False

    def pictures(self, enabled=None):
        with self.lock:
            bridge = self.service.bridge if self.service and self.service.ready.is_set() else None
            if enabled is not None:
                if not bridge or (enabled and not bridge.projector_loaded):
                    return {"ok": False, "error": "projector_unavailable"}
                bridge.set_picture_input(enabled)
                memory = getattr(self.runtime.ollama, "_sight_memory", {})
                memory.clear()
            return {"ok": True, "tag": er.MODEL, "source_tag": er.MODEL, "listed": False,
                    "reads_pictures": bool(bridge and "vision" in bridge.capabilities()),
                    "can_switch": bool(bridge and bridge.projector_loaded), "saves_gb": 0.0}


    def unroute(self):
        for key, value in self.original.items():
            setattr(self.config, key, value)
        self.runtime.ollama_keeper.enabled = (self.config.ollama_autostart and
                                             not (self.data / "engine_card_lease.json").is_file())
        _select("ollama")
        self.service = None
        self.runtime.setup_service.engine_pictures = None

    def progress(self):
        svc = self.service
        if svc is None:
            return {"stage": "off"}
        if svc.stop_event.is_set():
            return {"stage": "restoring_ollama"}
        progress = svc.progress
        if progress["stage"] == "ready" and not svc.ready.is_set():
            return {"stage": "starting"}
        return progress

    def status(self):
        with self.lock:
            svc = self.service
            ready = bool(svc and svc.ready.is_set())
            profile = svc.active_profile if ready else None
            supported = sys.platform == "win32" and not self.runtime.setup_service.is_satellite
            card, total, used = device_memory() if supported else (None, None, None)
            first, ratio = receipt_summary(self.data / "engine_calls.jsonl")
            sizes = []
            folder = svc.bridge.folder if ready and svc.bridge else self.data / "engine_slots"
            for p in folder.glob("front-*.bin"):
                if MANAGED.fullmatch(p.name):
                    try:
                        sizes.append(p.stat().st_size)
                    except FileNotFoundError:
                        pass
            from .cold_cowork import enabled as compact_cowork
            tiers = er.profiles_for(total) if total else ()
            cuda = er.cuda_details() if total else (None, None)
            if not svc:
                self._choose_assets(variant_for_capability(cuda[1]))
            variant = self.assets.variant
            asset_status = self.assets.status() if supported else None
            if asset_status is not None:
                try:
                    asset_status["delete_bytes"] = self.assets.removable_bytes()
                except (OSError, AssetError):
                    asset_status["delete_bytes"] = 0
            requirements = self.requirements(total, asset_status, cuda) if supported else None
            return dict(supported=supported, enabled=svc is not None, running=ready,
                        compact_cowork=bool(svc and compact_cowork(self.config)),
                        state=("running" if ready else "failed" if svc and svc.progress["stage"] == "failed" else
                               "paused" if svc and svc.paused else "starting" if svc else "off"),
                        installed=model_present(self.data, variant),
                        executable=er.managed_files_ready(self.data, variant) and er.engine_files(self.data, variant)[0].is_file(),
                         assets=asset_status, requirements=requirements, fallback_error=self.fallback_error,
                         ollama_recovery_pending=bool(supported and svc is None and (self.data / "engine_card_lease.json").is_file()),
                        tuning=svc.tune.view if svc else None, background_tuning=er.BACKGROUND_TUNING_DEFAULT,
                        planned_window=tiers[0].window if tiers else None,
                        min_free_ram_gib=tiers[0].min_ram_gib if tiers else None,
                        card=card, total_mib=total, used_mib=used, threshold_mib=total-er.SPILL_MARGIN_MIB if total else None,
                        profile=(f"{profile.context:,} · {profile.kv.upper()} · MoE CPU {profile.cpu_layers}"
                                 if profile else None),
                        slots=profile.slots if profile else None, window=profile.window if profile else None,
                        eyes=self.pictures() if svc else None,
                        saved=len(sizes), saved_bytes=sum(sizes), first_chunk_s=first, cache_ratio=ratio,
                        paused_features=PAUSED_FEATURES, model=QWEN4.public())

    def switch(self, enabled, *, wizard_tune=False):
        with self.lock:
            if enabled == (self.service is not None):
                if not enabled and self.fallback_error:
                    self.runtime.settings.save_text_engine("ollama")
                    self.fallback_error = None
                return self.status()
            if sys.platform != "win32" or self.runtime.setup_service.is_satellite:
                raise HTTPException(409, "unsupported")
            if any(self.runtime.store.list_job_summaries(1, s) for s in ("running", "queued")):
                raise HTTPException(409, "busy")
            if enabled:
                if problem := er.customer_ram_problem():
                    raise HTTPException(409, problem)
                if self.assets.installing() or (self.data / "engine_card_lease.json").is_file():
                    raise HTTPException(409, "busy")
                total = device_memory()[1]
                cuda = er.cuda_details() if total else (None, None)
                self._choose_assets(variant_for_capability(cuda[1]))
                variant = self.assets.variant
                if not model_present(self.data, variant) or not er.engine_files(self.data, variant)[0].is_file():
                    raise HTTPException(409, "files_missing")
                if is_selected(read_selection(self.data)) or any(
                    p.get("status") == "pulling" for key, p in self.runtime.setup_service.pulls().items() if key != QWEN4.key
                ):
                    raise HTTPException(409, "busy")
                if not er.manual_install():
                    reasons = self.requirements(total, self.assets.status(), cuda)["blockers"]
                    if reasons:
                        raise HTTPException(409, reasons[0])
                self.fallback_error = None
                self.route()
                try:
                    if wizard_tune:
                        self.service.tune.request_wizard()
                    self.service.start()
                    self.runtime.settings.save_text_engine("llamacpp")
                except Exception:
                    self.service.stop()
                    self.unroute()
                    raise
            else:
                self.service.stop()
                self.runtime.settings.save_text_engine("ollama")
                self.unroute()
                self.start_lease_recovery()
            return self.status()


class Switch(BaseModel):
    enabled: StrictBool
    wizard_tune: StrictBool = False


class AssetAction(BaseModel):
    action: Literal["start", "cancel"]


class ModeIntent(BaseModel):
    mode: Literal["code", "cowork"]
    client_id: UUID
    sequence: int = Field(ge=1, le=2**53-1)
    scope: str = Field(default="", max_length=128)


class FirstVisible(BaseModel):
    mode: Literal["code", "cowork"]
    client_id: UUID
    sequence: int = Field(ge=1, le=2**53-1)
    job_id: UUID
    kind: Literal["tool", "answer"]
    elapsed_ms: float = Field(ge=0, le=86_400_000, allow_inf_nan=False)


def create_app(config=None, *, start_services=True):
    from .api import create_app as core_app
    cfg = config or JarvisConfig.from_env()
    prior = setting("JARVIS_TEXT_ENGINE", "ollama")
    desired = read_text_engine(cfg.data_dir) or prior
    # The original standalone factory owns a fixed engine for its entire lifespan.
    # Construct the core in Ollama mode so the desktop controller is the sole owner.
    _select("ollama")
    try:
        app = core_app(cfg, start_services=start_services)
    except BaseException:
        _select(prior)
        raise
    control = EngineSettings(app.state.jarvis)
    app.state.desktop_engine = control
    setup = control.runtime.setup_service
    setup.engine_bench = control.benchmark
    setup.engine_pull = control.setup_pull
    setup.engine_pull_status = control.setup_pull_status
    control.start_lease_recovery = app.state.start_lease_recovery
    # /health 가 「엔진 바꾸는 중」을 알 수 있게 진행 읽기를 본체에 건다(12-05) — 바꾸는 동안 Ollama 가 꺼져
    #   대화 화면이 「Ollama 를 켜지 못했습니다」로 잘못 말하던 자리. 잠금을 기다리지 않는 읽기다.
    app.state.jarvis.engine_progress = control.progress
    if desired == "llamacpp" and sys.platform == "win32" and not control.runtime.setup_service.is_satellite:
        if problem := er.customer_ram_problem():
            control.fallback_error = problem
        elif (start_services and not (control.data / "engine_card_lease.json").is_file()
                and not model_present(control.data)):
            control.fallback_error = "files_missing"
        else:
            control.route()
    inherited = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        try:
            async with inherited(application):
                if start_services and control.service:
                    control.service.start()
                yield
        finally:
            if control.service:
                control.service.stop()
    app.router.lifespan_context = lifespan

    def require_token(x_jarvis_token: str = Header(default="")):
        if not cfg.control_token or x_jarvis_token != cfg.control_token:
            raise HTTPException(401, "invalid_control_token")

    @app.get("/v1/engine", dependencies=[Depends(require_token)])
    def engine_status():
        return control.status()

    @app.post("/v1/engine", dependencies=[Depends(require_token)])
    def engine_switch(body: Switch):
        return control.switch(body.enabled, wizard_tune=body.wizard_tune)

    @app.post("/v1/engine/assets", dependencies=[Depends(require_token)])
    def engine_assets(body: AssetAction):
        with control.lock:
            return control.download(body.action)

    @app.delete("/v1/engine/assets", dependencies=[Depends(require_token)])
    def delete_engine_assets():
        return control.delete_assets()

    @app.post("/v1/engine/pagefile-settings", dependencies=[Depends(require_token)])
    def open_pagefile_settings():
        # 12-10: 「커밋 여유 부족」에서 윈도우 가상 메모리 설정 창만 연다(바꾸는 건 사람).
        try:
            return {"opened": bool(er.open_pagefile_settings())}
        except OSError:
            return {"opened": False}

    @app.get("/v1/engine/progress", dependencies=[Depends(require_token)])
    def engine_progress():
        # The switch lock can be held until the old engine finishes shutting down.
        return control.progress()

    @app.post("/v1/engine/prepare-mode", dependencies=[Depends(require_token)], status_code=202)
    def prepare_mode(body: ModeIntent):
        svc = control.service
        bridge = svc.bridge if svc and svc.ready.is_set() else None
        if bridge is None:
            return {"state": "unavailable", "mode": body.mode, "sequence": body.sequence}
        return control.runtime.ollama.prepare_mode(
            body.mode, str(body.client_id), body.sequence, scope=body.scope, generation=bridge,
            is_current=lambda: (control.service is svc and svc.ready.is_set() and svc.bridge is bridge),
            catalog=lambda: mode_catalog(control.runtime.agent, body.mode),
        )

    visible_path = control.data / "first_visible.jsonl"
    visible_seen = _recent_visible(visible_path)
    visible_lock = RLock()

    @app.post("/v1/engine/first-visible", dependencies=[Depends(require_token)])
    def first_visible(body: FirstVisible):
        job_id = str(body.job_id)
        key = (job_id, body.kind)
        with visible_lock:
            job = control.runtime.store.get_job(job_id)
            if not job or job["kind"] != "chat":
                raise HTTPException(404, "unknown_chat_job")
            if (job["payload"].get("workspace_mode") or "cowork") != body.mode:
                raise HTTPException(409, "mode_mismatch")
            if key in visible_seen:
                return {"recorded": False}
            row = {**body.model_dump(mode="json"), "at": datetime.now(UTC).isoformat()}
            with visible_path.open("a", encoding="utf-8") as out:
                out.write(json.dumps(row) + "\n")
            visible_seen[key] = None
            if len(visible_seen) > _VISIBLE_KEEP:
                visible_seen.popitem(last=False)
        return {"recorded": True}

    return app

