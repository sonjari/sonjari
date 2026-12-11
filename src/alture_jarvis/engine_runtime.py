"""Private Windows llama-server lifecycle. Nothing runs on import."""

from __future__ import annotations

import ctypes
import hashlib
import ipaddress
import json
import logging
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

import psutil

from . import engine_http, winapi
from .config import setting
from .engine_assets import CUDA12, AssetError, EngineAssets, MODEL_NAME, PROJECTOR, SERVER, asset_root, variant_for_capability
from .engine_bridge import BRIDGE_URL, MODEL, EngineBridge
from .engine_tune import EngineTuning, profile_name
from .gpu_process_memory import PUSHED_MIN_MIB

LOG = logging.getLogger(__name__)
ENGINE_PORT = 8099
BRIDGE_PORT = 11437
ENGINE_URL = f"http://127.0.0.1:{ENGINE_PORT}"
DEFAULT_EXE = SERVER
DEFAULT_MODEL = MODEL_NAME
TASK = "RoboMetaFit-Ollama-Watchdog"
RESTORE_TIMEOUT = 45
SPILL_MARGIN_MIB = 300
#: 엔진 카드 몫이 밀렸나를 이만큼마다 잰다(한 번 약 0.08초 · 12-07).
CARD_LOOK_SECONDS = 10
#: 10초 간격 세 표본(첫 표본에서 셋째까지 20초)에서 확인한 밀림만 조치한다. 짧은 화면 작업과 읽지 못한 계수는 다음 표본부터 다시 센다.
CARD_PUSH_CONSECUTIVE = 3
CARD_DOWNSHIFT = object()
PLACEMENT_MARGIN_MIB = 512
RETRY_DELAYS = (60, 300, 900)
#: 손님판(`on_failure` 가 걸린 판)이 Ollama 로 물러나기 전에 다시 띄워 보는 간격(12-09). 전에는 한 번 실패로 바로 물러나
#:   꺼진 채 남았다 — 백엔드를 다시 켤 때 한 번 난 시간 초과(`TimeoutExpired`)로 PC 엔진이 50분 꺼져 맥 판들이 「모델 없음」.
CUSTOMER_RETRY_DELAYS = (10, 30)
FAILURE_LOG = "engine_failures.jsonl"
FAILURE_LOG_LIMIT = 256 * 1024
HEALTHY_RESET_SECONDS = 60
GENERATION_CHECK_SECONDS = 600
#: 느린 상태로 굳은 엔진을 다시 띄우는 간격의 하한(12-07) — 판정이 헛걸려도 30분에 한 번을 넘지 않는다.
STALE_RESTART_GAP_SECONDS = 1800
#: 칸당 문맥 저장점 상한(llama.cpp 기본 32). 하나가 63MB(Qwen4 · 12-08 실측) — 하룻밤 엔진에 66개(약 4.1GB)가 쌓였다.
CTX_CHECKPOINTS = 4
#: 무게 적재 방식(12-08). mmap 이면 낱말 표 per_layer_token_embd(10.7GB · CPU)가 파일 캐시에만 있어 램 압박에 밀려나고
#: 처음 보는 글 읽기가 디스크를 퍼 오느라 초당 3,047 → 466. none 은 표를 엔진 램으로 읽어 28GB 압박 뒤에도 2,892 · 3,252.
LOAD_MODE = "none"
SICK_LIMIT = 3
# 유휴 재기의 설정 자리만 둔다. 마법사 밖에서는 실행 경로가 없다.
BACKGROUND_TUNING_DEFAULT = False
MIN_CUSTOMER_RAM_GIB = 32
# BIOS나 OS에 잡히는 예약 메모리 때문에 32GiB 장치가 31.9GiB로 보이는 경우를 포함한다.
INSTALLED_RAM_TOLERANCE_GIB = 0.15


class EngineConfigurationError(RuntimeError):
    """설정이나 장치가 바뀌어야 해결되는 기동 오류."""


class RetryStatus:
    def __init__(self):
        self.clear()

    def clear(self):
        self.view = dict(last_error=None, next_attempt_at=None, consecutive_failures=0, retryable=None)

    def attempt(self):
        self.view = {**self.view, "next_attempt_at": None}

    def fail(self, exc):
        count = self.view["consecutive_failures"] + 1
        retryable = not isinstance(exc, EngineConfigurationError)
        delay = RETRY_DELAYS[min(count - 1, len(RETRY_DELAYS) - 1)] if retryable else None
        # 공개 health에 파일명이나 외부 프로그램의 출력을 넣지 않는다.
        detail = str(exc) if type(exc) in (RuntimeError, EngineConfigurationError) else type(exc).__name__
        self.view = dict(last_error=detail, consecutive_failures=count, retryable=retryable,
                         next_attempt_at=(datetime.now(UTC) + timedelta(seconds=delay)).isoformat() if delay else None)
        return delay


def configure(config):
    if setting("JARVIS_TEXT_ENGINE", "ollama").lower() != "llamacpp":
        return False
    config.ollama_base_url = BRIDGE_URL
    config.model_roles = dict.fromkeys((*config.model_roles, "chat", "code"), MODEL)
    config.ollama_autostart = False
    return True


def engine_files(data, variant=CUDA12):
    root = asset_root(data, variant)
    return (Path(setting("JARVIS_LLAMA_EXE", "").strip() or root / "bin" / DEFAULT_EXE),
            Path(setting("JARVIS_LLAMA_MODEL", "").strip() or root / DEFAULT_MODEL))


def manual_install():
    return bool(setting("JARVIS_LLAMA_EXE", "").strip() and setting("JARVIS_LLAMA_MODEL", "").strip())


def managed_files_ready(data, variant=None):
    # 수동으로 직접 지정한 두 경로는 기존 연구·관리 설치와 호환한다.
    return manual_install() or EngineAssets(data, variant=variant or managed_distribution()).ready()


@dataclass(frozen=True)
class Profile:
    context: int  # total across slots
    slots: int
    kv: str
    cpu_layers: int = 0  # -1: 모든 MoE 전문가를 CPU에 둔다.
    moe_cache: int = 0
    #: 슬롯들이 창 하나(context)를 함께 쓴다(`--kv-unified`) — 슬롯마다 창이 쪼개지지 않는다.
    unified: bool = False
    auto_fit: bool = False
    vision: bool = False
    min_ram_gib: int = 12
    measured_vram_mib: int = 0
    min_commit_gib: int = 0
    estimated_vram_mib: int = 0
    op_offload: bool = True
    moe_cpu_share: float = 0.0
    #: 모델 안의 MTP 층으로 추측 생성(`--spec-type draft-mtp --spec-draft-n-max N`). 0 이면 끔.
    mtp: int = 0

    @property
    def window(self) -> int:
        """대화 하나가 쓸 수 있는 창. 공유면 전체, 아니면 슬롯 수로 나눈 몫."""
        return self.context if self.unified else self.context // self.slots


# 12-05 대표 「256 이 딱 좋다」 → 처음엔 슬롯 하나 256K + 저장·복원으로 갔다.
# 그런데 첫 실기(네이버 항공권 · 영수증 engine_calls.jsonl 15:40~41)에서 앞부분이 바뀔 때마다
# 6만 토큰 상태를 디스크에 썼다 되살려 첫 조각이 30.6초 · 40.0초 걸렸다(저장·복원 1.1초는 2만 토큰 실험값이었다).
# → 슬롯 셋이 창 256K 를 함께 쓴다(P2 판: 슬롯 둘 + 공유 카드 23.2GB · 번갈아 0.64~0.72초). 대화 하나는 여전히 256K 까지.
# ★ 12-07 저녁 대표 「D로 하자」 — 기억 칸(KV)을 f16 → q8_0. 같은 날 3090 · 256K × 3칸 실측(generated_reports/engine_headroom_1207.jsonl):
#   f16 카드 23,538MiB · 앞부분 읽기 2,943~3,267 · 글 105.6 / q8_0 21,076MiB · 읽기 3,130~3,202 · 글 88.0.
#   여유 약 1GB → 3.4GB. f16 은 다른 프로그램이 카드를 조금만 잡아도 넘침 문턱(12-04 실측 약 24.2GB) 바로 아래였다.
#   긴 대화 답 품질 차이는 재지 않았다(확인 전).
LARGE = Profile(262144, 3, "q8_0", unified=True)
# 3090의 262K 그림 부품 호스트 배치 실측은 23,566MiB였다(f16 때 · 그림 부품은 호스트라 카드 몫은 같다).
LARGE_VISION = replace(LARGE, vision=True)
SINGLE = Profile(262144, 1, "q8_0", auto_fit=True, min_ram_gib=16)
# moec.txt M2에서 100K, 전문가 20층과 3,000MiB 캐시로 14,684MiB를 기록했다.
MEDIUM_Q8 = Profile(100000, 1, "q8_0", 20, 3000, min_ram_gib=14, measured_vram_mib=14684, min_commit_gib=14)
# ★ 12-08 16GB 흉내(3090 · 6만 토큰 · 각 1번 · scripts/engine_bench/sim_16gb.py): q8_0·20층 카드 최대 14,762MiB · 쓰기 67 · 읽기 1,669 /
#   f16·20층 15,694MiB(넘칠 위험) · 88 / f16·24층 14,476MiB · 81 · 1,497. 대표 「하자」 → f16·24층이 첫 후보, q8_0·20층은 마법사 예비.
#   CPU 로 보낸 4층만큼 램을 더 쓴다(층당 약 0.4GB 짐작 · 하한을 14→16GB 로).
MEDIUM = Profile(100000, 1, "f16", 24, 3000, min_ram_gib=16, measured_vram_mib=14476, min_commit_gib=16)
# 16GB·100K에서는 미실측. 12GB 실측보다 카드와 호스트의 시작 여유를 넉넉히 잡는다.
# 12-08: 첫 후보(MEDIUM)와 같은 기억 칸 형식이어야 사다리를 내려가도 저장한 대화를 잇는다 → f16. f16 의 늘어난 몫(100K 에서 약 0.9GB ·
#   16GB 흉내의 q8_0→f16 차이)을 더한 추정 · 미실측.
MEDIUM_LOW_VRAM = Profile(100000, 1, "f16", -1, 2048, min_ram_gib=20, min_commit_gib=22,
                          estimated_vram_mib=10000, moe_cpu_share=0.85)
MEDIUM_FIT = Profile(100000, 1, "q8_0", auto_fit=True, min_ram_gib=18)
# m3060_1205.txt의 64K 실측. 22층은 36.1~40.8 t/s, 30층+1,500MiB는 20.4~27.8 t/s였다.
# 카드 점유량에서 시작 전 화면·다른 앱의 몫을 뺀 관측값을 시작 후보 예측에만 쓴다.
SMALL = Profile(65536, 1, "f16", 22, min_ram_gib=13, measured_vram_mib=10137, min_commit_gib=12)
# 캐시 없는 26·28층은 미실측이다. 26층 실측 증가 10,371MiB에서 캐시 768MiB를 빼고
# 올림한 추정 상한을 두 후보에 똑같이 둔다. 실제 사용량은 기동 후 따로 확인한다.
SMALL_26 = Profile(65536, 1, "f16", 26, min_ram_gib=14, min_commit_gib=13, estimated_vram_mib=9700)
SMALL_28 = Profile(65536, 1, "f16", 28, min_ram_gib=15, min_commit_gib=14, estimated_vram_mib=9700)
SMALL_LOW_VRAM = Profile(65536, 1, "f16", -1, 2048, min_ram_gib=20, min_commit_gib=22,
                         measured_vram_mib=7245, moe_cpu_share=0.85)
SMALL_FIT = Profile(65536, 1, "f16", auto_fit=True, min_ram_gib=20)


#: 12-08 맞대기: 칸 하나 · 창 256K 를 혼자 쓴다(`--kv-unified` 없음). 칸 셋이 창을 같이 쓰면 판 도중 지웠다 다시 쓴 자리가
#: 구멍으로 남아 어텐션이 실제보다 긴 대화를 훑었다 — 깨끗한 엔진 7만 토큰 초당 67 · 실제 판 6만 6천 토큰 초당 37.
#: 12-05 에 칸 하나를 버린 까닭(판 도중 앞부분이 바뀌면 6만 토큰 저장 · 복원 30~40초)은 생각 켬 · 끔 앞부분 하나(12-08)로 줄었다.
#: ★ 12-08 대표 「컨텍스트 100k · 16비트로」 — llama-bench 3090 단독(IQ3_XXS · 각 2번): 쓰기 q8_0 108/86/71 · f16 114/107/101
#:   (깊이 0 / 3만 2천 / 6만 5천), 읽기 q8_0 2,608/2,391/2,378 · f16 3,617/3,033/2,832. q8_0 은 12-07 「D안」(256K×3칸 카드 여유)이었다 —
#:   칸 하나 · 100K 면 f16 으로도 여유가 더 크다. 양자화(Q4_K_XL 116/108)는 차이가 없어 IQ3_XXS 그대로.
#: ★ 12-08 밤 MTP 깊이 2 (대표 「전부 들어가자」) — 3090 · 500토큰 쓰기 · 각 2번: 끔 106~109 / 깊이 1 122~140 · 2 144~147 · 3 117~126
#:   (4.3만 문맥 끔 103 → 깊이 2 142~144). b13071 + ISTA IQ3_XXS 면 160~167 · 149~152. 깊이 ≥2 CUDA 오류 보고(llama.cpp #33673) — 긴 판으로 확인.
#: ★ 12-09 카드 몫을 적는다 — 비어 있으면 `profile_problem` 의 카드 검사를 그냥 통과해, 다른 프로그램(3ds Max 등)이 카드를 이미 잡은
#:   24GB PC 에서도 이 판으로 떴다가 밀린 뒤에야 내려갔다. 3090 실측 17,523MiB(엔진 프로세스만 · 그림 부품 포함 · b13071 + ISTA ·
#:   MTP 2 · `gpu_process_memory.dedicated_mib`). 손님 조합(b12973 + unsloth)은 미실측 — 같은 크기로 본다.
#: ★ 12-10 대표 「MTP3로 가고」 — 깊이 2 → 3. 같은 b13071 + ISTA · 칸 하나 100K f16 · 시험 포트로 맞대기(bench/engine_spec_1209 ·
#:   정답 9/9 같음 · 초당): 표 옮겨 쓰기 181→200 · 도구 162→176 · 코드 183→211 · 긴 생각 149~155→155~158 · 생각 끈 글짓기 111→103.
#:   12-08 위 줄의 「3 117~126」은 옛 엔진 판 값이라 이번 판과 다르다. 긴 판 CUDA 오류(#33673)는 운영 영수증으로 지켜본다.
LARGE_ONE_SLOT = replace(LARGE, context=100000, slots=1, kv="f16", unified=False, mtp=3, measured_vram_mib=17523)


def ram_swap_enabled() -> bool:
    """칸 교대 때 디스크 저장 · 되살리기 대신 엔진 램 캐시(`--cache-ram`)에 맡기는 시험 스위치(12-10 · 기본 꺼짐).

    맞대기(bench/engine_spec_1209/cache_ab.py · 앞부분 4.95만 토큰 · n=3): 되살리기 시작부터 이어짐 끝까지 디스크 1.67~1.71초 ·
    램 0.59~0.64초. 운영에선 램 되살리기 8건 중 1건이 709ms 뒤 전부 다시 읽었다(엔진 로그) — 꼬리 · 실패를 운영에서 하루 재기 전엔
    기본값으로 바꾸지 않는다(아스트라 검토 2 · 설계_모드대기 12절). 켜려면 JARVIS_ENGINE_RAM_SWAP=1.
    """
    try:
        from .config import setting

        return str(setting("JARVIS_ENGINE_RAM_SWAP", "0")).strip().lower() in {"1", "true", "on", "yes"}
    except Exception:  # noqa: BLE001
        return False


def ram_prompt_cache_on(profile) -> bool:
    """이 설정으로 띄운 엔진에 램 캐시가 켜져 있나 — 실행 인자를 직접 본다(64K · 자동 배치는 `--cache-ram 0`)."""
    args = engine_argv("engine", "model", profile, "slots")
    return not any(a == "--cache-ram" and b == "0" for a, b in zip(args, args[1:]))


def one_slot_enabled() -> bool:
    try:
        from .config import setting

        # 12-08 대표 결정으로 기본 켬 — 끄려면 JARVIS_ENGINE_ONE_SLOT=0 (예전 256K×3칸 q8_0 공유).
        return str(setting("JARVIS_ENGINE_ONE_SLOT", "1")).strip().lower() in {"1", "true", "on", "yes"}
    except Exception:  # noqa: BLE001
        return False


def profiles_for(total_mib):
    # Driver reports usable MiB, sometimes slightly below the nominal capacity.
    if total_mib >= 24000:
        return (LARGE_ONE_SLOT, SINGLE) if one_slot_enabled() else (LARGE, SINGLE)
    if total_mib >= 15800:
        return (MEDIUM, MEDIUM_LOW_VRAM, MEDIUM_FIT)
    if total_mib >= 11700:
        return (SMALL, SMALL_26, SMALL_28, SMALL_LOW_VRAM, SMALL_FIT)
    return ()


def wizard_candidates(base):
    if base.context == 65536:
        candidates = (base, SMALL_26, SMALL_28, SMALL_LOW_VRAM)
    elif base.context == 100000:
        # M2의 3,000MiB 캐시를 줄인 차액만 뺀 보수적 추정이다.
        # 후보는 카드를 점점 덜 쓰는 순서다(카드 몫이 밀리면 다음으로 내려간다). q8_0·20층(14,684MiB)은 첫 후보(14,476)보다
        # 카드를 더 써서 이 사다리에 못 넣는다(12-08 test_engine_fix4 가 잡음).
        candidates = (base, replace(base, cpu_layers=28, moe_cache=768, min_ram_gib=18, min_commit_gib=18,
                                    measured_vram_mib=0, estimated_vram_mib=12500),
                      replace(base, moe_cache=0, measured_vram_mib=0, estimated_vram_mib=11700), MEDIUM_LOW_VRAM)
    else:
        candidates = (base, replace(base, cpu_layers=4, estimated_vram_mib=23566, min_ram_gib=16),
                      replace(base, cpu_layers=8, moe_cache=768, estimated_vram_mib=23566, min_ram_gib=18))
    return candidates + tuple(replace(p, op_offload=False) for p in candidates if p.cpu_layers and p.op_offload)


def installed_memory_gib():
    if sys.platform == "win32":
        amount_kib = ctypes.c_ulonglong()
        if winapi.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(amount_kib)):
            return amount_kib.value / 1024**2
    return psutil.virtual_memory().total / 1024**3


def customer_ram_problem(physical_gib=None):
    amount = installed_memory_gib() if physical_gib is None else physical_gib
    return "physical_ram" if amount < MIN_CUSTOMER_RAM_GIB - INSTALLED_RAM_TOLERANCE_GIB else None


def profile_problem(profile, total, used, ram_gib, commit_gib):
    if ram_gib < profile.min_ram_gib:
        return "ram"
    if commit_gib < (profile.min_commit_gib or profile.min_ram_gib):
        return "commit"
    footprint = profile.measured_vram_mib or profile.estimated_vram_mib
    if footprint and used + footprint > total - PLACEMENT_MARGIN_MIB:
        return "vram"
    return None


#: 가상 메모리가 늘어날 몫을 셀 때 그 드라이브에 남겨 둘 빈자리(모델 받기 · 앞부분 저장본 몫) — 12-10.
PAGEFILE_DISK_RESERVE_GIB = 10.0
_MEMORY_MANAGEMENT_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"


def paging_files():
    """레지스트리 `PagingFiles` 를 읽는다 → [(드라이브, 최대 MiB 또는 None=시스템 관리)] · 페이지 파일 없음 [] · 못 읽음 None.

    값 꼴(윈도우): `?:\\pagefile.sys`(모든 드라이브 자동 관리) · `C:\\pagefile.sys 0 0`(그 드라이브 시스템 관리) ·
    `C:\\pagefile.sys 4096 8192`(처음 · 최대 MiB 고정).
    """
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MEMORY_MANAGEMENT_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, "PagingFiles")
    except OSError:
        return None
    return parse_paging_files(value)


def parse_paging_files(value):
    """`PagingFiles` 값 → [(드라이브, 최대 MiB 또는 None=시스템 관리)]."""
    entries = []
    for line in value if isinstance(value, (list, tuple)) else [value]:
        parts = str(line or "").split()
        if not parts:
            continue
        path = parts[0]
        if path.startswith("?:"):
            entries.append((os.environ.get("SystemDrive", "C:"), None))
            continue
        sizes = [int(p) for p in parts[1:3] if p.isdigit()]
        entries.append((path[:2], None if len(sizes) < 2 or sizes[1] == 0 else sizes[1]))
    return entries


def pagefile_state(entries=None):
    """화면 안내용 가상 메모리 상태 — "off"(없음) · "fixed"(크기 고정) · "auto"(시스템 관리) · None(못 읽음 · 윈도우 아님)."""
    entries = paging_files() if entries is None else entries
    if entries is None:
        return None
    if not entries:
        return "off"
    return "auto" if any(max_mib is None for _drive, max_mib in entries) else "fixed"


def open_pagefile_settings():
    """윈도우 「성능 옵션」 창을 연다(12-10 대표 「설정을 띄워 주자」). 여는 것만 한다 — 바꾸는 건 사람이 그 창에서
    (바꿀 때만 윈도우가 관리자 권한을 묻는다). 손자리가 시스템 설정을 몰래 바꾸지 않는다."""
    if sys.platform != "win32":
        return False
    windir = os.environ.get("SystemRoot", r"C:\Windows")
    exe = Path(windir) / "System32" / "SystemPropertiesPerformance.exe"
    if not exe.is_file():
        return False
    # 콘솔 창만 숨긴다 — 성능 옵션은 GUI 창이라 그대로 뜬다.
    subprocess.Popen([str(exe)], close_fds=True,  # noqa: S603 — 고정 경로의 윈도우 기본 프로그램
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return True


def pagefile_growth_gib(physical_gib, current_pagefile_gib, entries=None, disk_usage=None):
    """윈도우가 커밋이 모자랄 때 페이지 파일을 알아서 늘려 줄 수 있는 몫(GiB) — 12-10 지인 PC(램 64GB · 5080) 「커밋 여유 부족」.

    예전엔 「지금 한도 − 지금 예약」만 봐서, 가상 메모리가 자동 관리라 실제로는 켜질 PC 도 막았다. 시스템 관리 최대치는
    마이크로소프트 규칙대로 max(램 × 3, 4GB) 를 드라이브 크기의 1/8 로 묶은 값, 고정이면 적힌 최대치. 어느 쪽이든 그 드라이브의
    빈자리(− `PAGEFILE_DISK_RESERVE_GIB`)를 넘지 않는다. 페이지 파일이 없거나 못 읽으면 0 — 그땐 예전처럼 지금 여유만 본다.
    """
    entries = paging_files() if entries is None else entries
    if not entries:
        return 0.0
    usage_of = disk_usage or shutil.disk_usage
    ceiling = free = 0.0
    seen = set()
    for drive, max_mib in entries:
        if drive.upper() in seen:
            continue
        seen.add(drive.upper())
        try:
            usage = usage_of(drive + "\\")
        except OSError:
            continue
        volume_gib = usage.total / 1024**3
        ceiling += (min(max(3 * physical_gib, 4.0), volume_gib / 8) if max_mib is None else max_mib / 1024)
        free += max(0.0, usage.free / 1024**3 - PAGEFILE_DISK_RESERVE_GIB)
    return max(0.0, min(ceiling - current_pagefile_gib, free))


def memory_room():
    ram = psutil.virtual_memory().available / 1024**3
    if sys.platform != "win32":
        return ram, ram

    class PerformanceInfo(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong)] + [
            (name, ctypes.c_size_t) for name in ("commit_total", "commit_limit", "commit_peak",
                "physical_total", "physical_available", "system_cache", "kernel_total",
                "kernel_paged", "kernel_nonpaged", "page_size")
        ] + [(name, ctypes.c_ulong) for name in ("handles", "processes", "threads")]

    info = PerformanceInfo()
    info.cb = ctypes.sizeof(info)
    if not winapi.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
        raise OSError("Windows 커밋 여유를 확인하지 못했습니다")
    page = info.page_size / 1024**3
    commit_now = (info.commit_limit - info.commit_total) * page
    # 12-10: 지금 한도에 윈도우가 페이지 파일을 늘려 줄 몫을 더한다(`pagefile_growth_gib`) — 「지금 한도」만 보면 너무 깐깐하다.
    current_pagefile = max(0.0, (info.commit_limit - info.physical_total) * page)
    try:
        growth = pagefile_growth_gib(info.physical_total * page, current_pagefile)
    except Exception:  # noqa: BLE001 — 셈이 틀어지면 예전처럼 지금 여유만 본다
        growth = 0.0
    return ram, commit_now + growth


def cuda_details():
    cmd = ["nvidia-smi", "-i", setting("JARVIS_LLAMA_GPU", "0"),
           "--query-gpu=driver_version,compute_cap", "--format=csv,noheader,nounits"]
    try:
        raw = subprocess.check_output(cmd, text=True, timeout=3,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        driver, capability = (s.strip() for s in raw.strip().split(","))
        return driver, capability
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, None


def managed_distribution():
    if sys.platform != "win32" or manual_install():
        return CUDA12
    return variant_for_capability(cuda_details()[1]) or CUDA12


def tune_hardware(device):
    memory = psutil.virtual_memory()
    return (device, platform.processor(), platform.version(), psutil.cpu_count(logical=False),
            psutil.cpu_count(), memory.total)


def cuda_problem(driver, capability):
    variant = variant_for_capability(capability)
    if capability and variant is None:
        return "gpu_generation"
    if not driver or not re.fullmatch(r"\d+(?:\.\d+)+", driver):
        return "driver_unknown"
    if variant is None:
        return "gpu_generation"
    if tuple(map(int, driver.split("."))) < tuple(map(int, variant.min_driver.split("."))):
        return "driver_old"
    return None


#: 표를 엔진 램으로 읽어도 되는 램 하한(GiB). 32GB PC 는 윈도우에서 31.x GiB 로 보인다. 그보다 작으면 표(10.7GB)와
#: CPU 쪽 전문가를 통째로 쥐는 것이 오히려 위험해 mmap(필요할 때 디스크)으로 둔다 — 작은 램 설정의 하한이 mmap 기준 실측이다.
IN_RAM_MIN_GIB = 31.0


def load_mode_for(ram_gib=None):
    if ram_gib is None:
        ram_gib = psutil.virtual_memory().total / 2**30
    return LOAD_MODE if ram_gib >= IN_RAM_MIN_GIB else "mmap"


def engine_argv(exe, model, profile, slots_dir, *, projector=None, port=ENGINE_PORT, ram_gib=None):
    if profile.auto_fit and (profile.cpu_layers or profile.moe_cache or profile.moe_cpu_share):
        raise ValueError("자동 배치에 전문가 층 수나 캐시를 따로 지정할 수 없습니다")
    args = [
        str(exe),
        "-m",
        str(model),
        "--alias",
        MODEL,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-lv", "4", "--log-prefix", "--log-timestamps", "--log-colors", "off",
        "-c",
        str(profile.context),
        "-np",
        str(profile.slots),
        "-fa",
        "on",
        "--fit",
        "on" if profile.auto_fit else "off",
        "--load-mode",
        load_mode_for(ram_gib),
        "--lazy-mode",
        "off",
        "--ctx-checkpoints",
        str(CTX_CHECKPOINTS),
        "-ctk",
        profile.kv,
        "-ctv",
        profile.kv,
        "--slot-save-path",
        str(slots_dir),
        "--temp",
        "1.0",
        "--top-p",
        "0.95",
        "--top-k",
        "20",
        "--min-p",
        "0.01",
    ]
    if projector:
        args.extend(["--mmproj", str(projector), "--no-mmproj-offload"])
    else:
        args.append("--no-mmproj")
    if profile.unified:
        args.extend(["--kv-unified", "--no-cache-idle-slots"])
    if profile.mtp > 0:
        args.extend(["--spec-type", "draft-mtp", "--spec-draft-n-max", str(profile.mtp)])
    if profile.auto_fit:
        # b12973 자동 배치는 사용자가 -ot 또는 -ngl을 주면 보정할 수 없다.
        args.extend(["--fit-target", "1024", "--cache-ram", "0"])
    else:
        args.extend(["-ngl", "99", "-ot", "per_layer_token_embd=CPU"])
    if not profile.op_offload:
        args.append("--no-op-offload")
    if profile.cpu_layers:
        args.extend(["-cmoe"] if profile.cpu_layers < 0 else ["--n-cpu-moe", str(profile.cpu_layers)])
        if profile.moe_cache:
            args.extend(["--moe-cache-mib", str(profile.moe_cache)])
        if profile.context == 65536:
            args.extend(["--cache-ram", "0"])
    if profile.moe_cpu_share > 0:
        args.extend(["--moe-cache-cpu-share", str(profile.moe_cpu_share)])
    return args


_SERVER_DIAGNOSTIC = re.compile(
    r"^\s*[\d.:]+\s+[A-Z]\s+(?:slot|srv|que|cmn)\s+[\w()]+:\s*"
    r"(?:id\s+\d+\s*\|\s*task\s+-?\d+\s*\|\s*)?(?:-\s+)?"
    r"(?:checking checkpoint|(?:created|restored|superseding|erased invalidated) context checkpoint|"
    r"(?:appended|restored) \d+ context checkpoint|context checkpoints enabled|cached n_tokens|"
    r"prompt (?:cache|eval time|processing)|cache state|saving (?:idle slot|prompt with length)|"
    r"clearing prompt with|updating prompt cache|slot \d+: prompt cache|idle slots|all slots are idle|"
    r"new (?:slot|prompt|task)|selected slot|defer task|pop deferred task|requested slot is unavailable|"
    r"no slot is available|processing task|stop processing|eval time|total time|init sampler|"
    r"model loaded|initializing|common_params_print_info: (?:build|verbosity))\b",
    re.I,
)


def record_failure(data, exc, attempt, *, retry):
    """엔진이 왜 못 떴는지를 이 PC 에만 남긴다(12-09 — 「TimeoutExpired」 한 낱말만 남아 무엇이 늦었는지 못 가렸다).

    공개 health 에는 여전히 종류만 나간다(`RetryStatus.fail`). 여기엔 마지막 몇 칸의 파일:줄과 함수 이름까지 적는다.
    """
    import traceback

    try:
        frames = traceback.extract_tb(exc.__traceback__)[-6:]
        entry = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "attempt": attempt,
            "retry": retry,
            "type": type(exc).__name__,
            "detail": str(exc)[:300],
            "where": [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames],
        }
        path = Path(data) / FAILURE_LOG
        if path.is_file() and path.stat().st_size > FAILURE_LOG_LIMIT:
            path.replace(path.with_suffix(".jsonl.1"))
        with path.open("a", encoding="utf8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        LOG.debug("engine failure record skipped", exc_info=True)


def capture_server_log(pipe, path, *, limit=8 * 1024**2):
    """Keep native timing/slot diagnostics with wall-clock UTC for receipt correlation."""
    handler = None
    try:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(path, maxBytes=limit, backupCount=2, encoding="utf8")
        except OSError:
            LOG.warning("engine diagnostic log unavailable")
        with pipe:
            for raw in iter(lambda: pipe.readline(64 * 1024), b""):
                if handler is None:
                    continue  # Keep draining so the child cannot block on a full pipe.
                line = raw.decode("utf8", "replace").rstrip()
                if _SERVER_DIAGNOSTIC.search(line):
                    stamp = datetime.now(UTC).isoformat(timespec="milliseconds")
                    record = logging.LogRecord(__name__, logging.INFO, "", 0,
                                               f"{stamp} {line[:2048]}", (), None)
                    handler.emit(record)
    finally:
        if handler is not None:
            handler.close()


def file_sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def model_shards(path):
    split = re.fullmatch(r"(.+)-(\d{5})-of-(\d{5})\.gguf", path.name)
    shards = [path]
    if split:
        if int(split[2]) != 1:
            raise ValueError("configure the first GGUF shard")
        shards = [
            path.with_name(f"{split[1]}-{n:05}-of-{split[3]}.gguf") for n in range(1, int(split[3]) + 1)
        ]
    return shards


def model_identity(path, progress=None, *, expected=None, stop=None):
    shards = model_shards(path)
    size = sum(s.stat().st_size for s in shards)
    read = 0
    hashes = []
    if progress:
        progress("verify_model", 0, size)
    for shard in shards:
        digest = hashlib.sha256()
        with shard.open("rb") as stream:
            for chunk in iter(lambda: stream.read(4 * 1024**2), b""):
                if stop and stop():
                    raise InterruptedError("엔진 시작 취소")
                digest.update(chunk)
                read += len(chunk)
                if progress:
                    progress("verify_model", read, size)
        value = digest.hexdigest()
        if expected is not None and expected.get(shard.name) != value:
            raise ValueError("GGUF 해시 불일치")
        hashes.append(value)
    # Keep the first file's SHA in the name, and include other shards in the build identity.
    return (
        hashes[0][:16],
        hashlib.sha256("".join(hashes).encode()).hexdigest()[:16],
        size,
    )


def build_identity(exe):
    result = subprocess.run(
        [str(exe), "--version"],
        capture_output=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
    )
    match = re.search(
        rb"\(build\s+(\d+),\s*commit\s+([0-9a-f]+)\)", result.stdout + result.stderr, re.IGNORECASE
    )
    if not match:
        raise RuntimeError("could not identify llama-server build")
    return f"b{match[1].decode()}-{match[2].decode()}-{file_sha(exe)[:16]}"


def gpu():
    device = setting("JARVIS_LLAMA_GPU", "0")
    result = subprocess.check_output(
        [
            "nvidia-smi",
            "-i",
            device,
            "--query-gpu=uuid,memory.total,memory.used",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=8,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    uuid, total, used = result.strip().split(",")
    return uuid.strip(), int(total), int(used)


def listening(port):
    return next(
        (
            c
            for c in psutil.net_connections(kind="tcp")
            if c.status == psutil.CONN_LISTEN
            and c.laddr.port == port
            and (port == 11434 or c.laddr.ip in ("0.0.0.0", "127.0.0.1", "::", "::1"))
        ),
        None,
    )


def watchdog(action):
    # Query the actual task; permissions errors must stop startup.
    commands = {
        "state": (
            f"$task = Get-ScheduledTask -ErrorAction Stop | Where-Object {{ $_.TaskPath -eq '\\' -and $_.TaskName -eq '{TASK}' }}; "
            "if ($task) { $task.State.ToString() } else { 'Absent' }"
        ),
        "disable": f"Disable-ScheduledTask -TaskName '{TASK}' -ErrorAction Stop | Out-Null",
        # Disabling a trigger leaves an already-running watchdog inside its cycle.
        "drain": (
            r"$m = [Threading.Mutex]::new($false, 'Global\RoboMetaFit-Ollama-Watchdog-Lock'); "
            "try { try { $ok = $m.WaitOne(150000) } catch [Threading.AbandonedMutexException] { $ok = $true }; "
            "if (!$ok) { throw 'watchdog still running' }; $m.ReleaseMutex() } finally { $m.Dispose() }"
        ),
    }
    return subprocess.check_output(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", commands[action]],
        text=True,
        timeout=160 if action == "drain" else 20,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).strip()


def ollama_call(path, body=None, *, timeout=15):
    payload = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        "http://127.0.0.1:11434" + path, payload, {"Content-Type": "application/json"}
    )
    with engine_http.urlopen(req, timeout=timeout) as res:
        return json.load(res)


def identity(proc):
    return {"pid": proc.pid, "created": proc.create_time()}


def same_process(record, name):
    if not record:
        return None
    try:
        proc = psutil.Process(record["pid"])
        if proc.create_time() == record["created"] and proc.name().lower() == name:
            return proc
    except psutil.NoSuchProcess:
        pass
    return None


class CardLease:
    """Journal the old task and serve command before vacating the card."""

    def __init__(self, data, progress=None):
        self.progress = progress
        self.journal = Path(data) / "engine_card_lease.json"
        self.engine_exe = None
        # The scheduled task and standalone cleaner may have different JARVIS_DATA_DIR values.
        self.locator = None
        if os.name == "nt":
            self.locator = Path(os.environ["LOCALAPPDATA"]) / "Sonjari" / "engine_card_lease.path"
        self.port = None
        self.state = {}

    def record(self):
        tmp = self.journal.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state), encoding="utf8")
        tmp.replace(self.journal)

    def acquire(self):
        if self.progress:
            self.progress("pause_watchdog")
        if self.journal.exists():
            self.restore()
        task_state = watchdog("state")
        if task_state not in {"Ready", "Running", "Queued", "Disabled", "Absent"}:
            raise RuntimeError("Ollama 감시 작업의 상태를 확인할 수 없습니다")
        enabled = task_state not in {"Disabled", "Absent"}
        self.state = {"watchdog": enabled, "phase": "active",
                      "engine_exe": str((self.engine_exe or engine_files(self.journal.parent)[0]).resolve())}
        if self.locator and self.locator.exists():
            previous = Path(self.locator.read_text(encoding="utf8"))
            if previous.is_file():
                raise RuntimeError("먼저 기존 엔진 일지를 복구해야 합니다")
        self.record()
        try:
            if self.locator:
                self.locator.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.locator.with_suffix(".tmp")
                tmp.write_text(str(self.journal.resolve()), encoding="utf8")
                tmp.replace(self.locator)
            if enabled:
                watchdog("disable")
            if task_state != "Absent":
                if watchdog("state") not in {"Disabled", "Absent"}:
                    raise RuntimeError("Ollama 감시 작업이 아직 동작 중입니다")
                watchdog("drain")
            conn = listening(11434)
            proc = psutil.Process(conn.pid) if conn else None
            runners = set()
            if proc:
                if proc.name().lower() != "ollama.exe":
                    raise RuntimeError("unrecognized owner of port 11434")
                args = proc.cmdline()[1:]
                exe = Path(proc.exe())
                if not exe.is_absolute() or exe.name.lower() != "ollama.exe" or "serve" not in args:
                    raise RuntimeError("unrecognized owner of port 11434")
                try:
                    model_location = next((value for name, value in proc.environ().items()
                                           if name.upper() == "OLLAMA_MODELS"), None)
                except (psutil.AccessDenied, psutil.NoSuchProcess) as error:
                    raise EngineConfigurationError("ollama_model_location_unavailable") from error
                host = getattr(getattr(conn, "laddr", None), "ip", None)
                self.state["ollama"] = {**identity(proc), "exe": str(exe), "args": args, "host": host,
                                        "model_location": model_location}
                self.record()
                runners = self._runners(proc)
            # Look only at the tray and the confirmed listener. A scout can run another serve.
            for tray in psutil.process_iter(["name"]):
                if (tray.info["name"] or "").lower() == "ollama app.exe":
                    try:
                        tray.terminate()
                        tray.wait(10)
                    except psutil.NoSuchProcess:
                        pass
            if proc and same_process(self.state["ollama"], "ollama.exe"):
                self._stop_daemon(proc, runners)
            if runners and psutil.wait_procs(runners, timeout=5)[1]:
                raise RuntimeError("Ollama runner survived unload")
            deadline = time.monotonic() + 5
            while listening(11434):
                if time.monotonic() >= deadline:
                    raise RuntimeError("port 11434 is still in use")
                time.sleep(0.1)
            dual = socket.has_dualstack_ipv6()
            self.port = socket.socket(socket.AF_INET6 if dual else socket.AF_INET, socket.SOCK_STREAM)
            if dual:
                self.port.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            self.port.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.port.bind(("::" if dual else "0.0.0.0", 11434))
        except BaseException:
            self.restore()
            raise

    @staticmethod
    def _runners(proc):
        found = set()
        for child in proc.children(recursive=True):
            try:
                name = child.name().lower()
                if "runner" in name or "llama-server" in name or "runner" in child.cmdline()[1:]:
                    found.add(child)
            except psutil.NoSuchProcess:
                continue
        return found

    def _stop_daemon(self, proc, runners):
        if self.progress:
            self.progress("unload_ollama")
        for model in ollama_call("/api/ps")["models"]:
            ollama_call("/api/generate", {"model": model["name"], "keep_alive": 0, "stream": False})
        deadline = time.monotonic() + 20
        while ollama_call("/api/ps")["models"]:
            if time.monotonic() >= deadline:
                raise RuntimeError("Ollama model is still resident")
            time.sleep(0.25)
        runners.update(self._runners(proc))
        if self.progress:
            self.progress("stop_ollama")
        proc.terminate()
        proc.wait(10)

    def _restore_daemon(self, saved):
        deadline = time.monotonic() + RESTORE_TIMEOUT
        if not listening(11434) and not same_process(self.state.get("restarted_ollama"), "ollama.exe"):
            if not saved.get("exe"):
                raise EngineConfigurationError("옛 일지에 11434를 다시 띄울 Ollama 명령이 없습니다")
            exe = Path(saved["exe"])
            args = saved["args"]
            if not exe.is_absolute() or exe.name.lower() != "ollama.exe" or "serve" not in args:
                raise EngineConfigurationError("일지의 Ollama 명령이 올바르지 않습니다")
            # 이전 수신 범위를 보존한다. 주소 기록이 없는 일지는 루프백에서 복구한다.
            host = ipaddress.ip_address(saved.get("host") or "127.0.0.1")
            endpoint = f"[{host}]:11434" if host.version == 6 else f"{host}:11434"
            environment = {**os.environ, "OLLAMA_HOST": endpoint}
            if "model_location" in saved:
                if saved["model_location"] is None:
                    environment.pop("OLLAMA_MODELS", None)
                else:
                    environment["OLLAMA_MODELS"] = saved["model_location"]
            child = subprocess.Popen([str(exe), *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     # ★ 12-08: DETACHED 면 Ollama 가 띄우는 자식마다 새 터미널 창이 번쩍인다 — 숨은 콘솔을 물려준다.
                                     stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW |
                                     subprocess.CREATE_NEW_PROCESS_GROUP,
                                     env=environment)
            self.state["restarted_ollama"] = identity(psutil.Process(child.pid))
            self.record()
        while True:
            conn = listening(11434)
            if conn and psutil.Process(conn.pid).name().lower() != "ollama.exe":
                raise RuntimeError("unrecognized owner of port 11434 during restore")
            try:
                if ollama_call("/api/version", timeout=1).get("version"):
                    return
            except (OSError, ValueError):
                pass
            if time.monotonic() >= deadline:
                raise RuntimeError("복구 시한 안에 Ollama 11434가 응답하지 않았습니다")
            time.sleep(0.25)

    def restore(self):
        if self.port:
            self.port.close()
            self.port = None
        if not self.journal.exists():
            return
        try:
            self.state = json.loads(self.journal.read_text(encoding="utf8"))
        except ValueError as exc:
            raise EngineConfigurationError("카드 복구 일지의 형식이 올바르지 않습니다") from exc
        if not isinstance(self.state, dict):
            raise EngineConfigurationError("카드 복구 일지의 형식이 올바르지 않습니다")
        try:
            for key in ("trial_child", "child"):
                child = same_process(self.state.get(key), "llama-server.exe")
                if child:
                    child.terminate()
                    child.wait(15)
            saved = self.state.get("ollama")
            if saved and not saved.get("exe"):
                # A journal from the old suspend-based implementation.
                proc = same_process(saved, "ollama.exe")
                if proc and proc.status() == psutil.STATUS_STOPPED:
                    proc.resume()
            self.state["phase"] = "restoring"
            self.record()
            if saved:
                self._restore_daemon(saved)
        except Exception as exc:
            # Include a diagnostic without copying argv or model names into the error.
            detail = str(exc) if type(exc) is RuntimeError else type(exc).__name__
            self.state["restore_error"] = f"Ollama 11434 복구 실패 ({detail})"
            self.record()
            raise
        if self.locator and self.locator.exists() and Path(self.locator.read_text(encoding="utf8")) == self.journal.resolve():
            self.locator.unlink()
        self.journal.unlink()
        self.state = {}


class EngineService:
    def __init__(self, config):
        self.config = config
        self.data = Path(config.data_dir)
        self.assets = EngineAssets(self.data, variant=managed_distribution())
        self.exe, self.model = engine_files(self.data, self.assets.variant)
        configured = setting("JARVIS_LLAMA_MMPROJ", "").strip()
        self.projector = (Path(configured) if configured else self.model.with_name(PROJECTOR)
                          if self.model.name == MODEL_NAME else None)
        self.progress = {"stage": "starting"}
        self.lease = CardLease(self.data, self._progress)
        self.lease.engine_exe = self.exe
        self.stop_event = threading.Event()
        self.thread = self.server = self.child = self.bridge = None
        self.server_thread = None
        self.log_thread = None
        self.error = ""
        self.retry = RetryStatus()
        self.probe_status = {"state": "waiting", "consecutive_failures": 0}
        self.card_pressure = {"downshifts": 0, "reason": None, "pushed_mib": 0}
        self.can_probe = lambda: True
        # 굳은 엔진 다시 띄우기(`_monitor`) — 마지막 시각(monotonic)과 횟수.
        self.stale_restart_at = -STALE_RESTART_GAP_SECONDS
        self.stale_restarts = 0
        self.on_failure = None
        self.customer_checks = False
        self.tune = EngineTuning(self.data)
        self.active_profile: Profile | None = None
        self.paused = False
        self.ready = threading.Event()
        self.card_released = threading.Event()
        self.card_released.set()
        self.original_window = config.ollama_num_ctx
        self.original_roles = dict(config.model_num_ctx)

    def _progress(self, stage, read=None, total=None):
        snapshot = {"stage": stage}
        if read is not None:
            snapshot.update(read_bytes=read, total_bytes=total)
        self.progress = snapshot

    def _apply_window(self, resident):
        from .config import JarvisConfig
        from .settings import read_user_values

        default = JarvisConfig.__dataclass_fields__["ollama_num_ctx"].default
        explicit = (self.original_window != default or bool(setting("JARVIS_OLLAMA_NUM_CTX", ""))
                    or "ollama_num_ctx" in read_user_values(self.data))
        window = min(self.original_window, resident) if explicit else resident
        self.config.ollama_num_ctx = window
        self.config.model_num_ctx = {
            role: min(limit, window) if limit else 0 for role, limit in self.original_roles.items()
        }
        LOG.info("Engine context: resident=%d configured=%d effective=%d source=%s",
                 resident, self.original_window, window, "limit" if explicit else "profile")

    def start(self):
        if self.thread:
            raise RuntimeError("engine service already started")
        self.thread = threading.Thread(target=self._watch, name="sonjari-llama-engine", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join()

    def _launch(self, profile, device):
        if listening(ENGINE_PORT) or listening(8097):
            raise RuntimeError("engine or Strata port is already in use")
        argv = engine_argv(self.exe, self.model, profile, self.bridge.folder,
                           projector=self.projector if profile.vision else None)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("JARVIS_", "LLAMA_ARG_"))}
        env.update(CUDA_VISIBLE_DEVICES=device, CUDA_DEVICE_ORDER="PCI_BUS_ID")
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        kwargs = {
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
        }
        try:
            self.child = subprocess.Popen(
                argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kwargs
            )
        except PermissionError:
            self.child = subprocess.Popen(argv, creationflags=flags, **kwargs)
        self.log_thread = threading.Thread(target=capture_server_log, daemon=True,
                                           args=(self.child.stdout, self.data / "logs" / "engine_server.log"))
        self.log_thread.start()
        self.lease.state["child"] = identity(psutil.Process(self.child.pid))
        self.lease.record()

    def _down(self, *, save_state=True):
        self.ready.clear()
        self.tune.stop()
        self.active_profile = None
        if self.server_thread:
            self.server.shutdown()
            self.server_thread.join()
            self.server_thread = None
        if self.bridge:
            self.bridge.checkpoint(closing=True, save=save_state)
        if self.child and self.child.poll() is None:
            self.child.terminate()
            self.child.wait(15)
        if self.customer_checks:
            trial = same_process(self.lease.state.get("trial_child"), "llama-server.exe")
            if trial:
                trial.terminate()
                trial.wait(15)
        self.card_released.set()
        if self.log_thread:
            self.log_thread.join()
            self.log_thread = None
        if self.server:
            self.server.server_close()
        self.server = self.child = self.bridge = None

    def keeper_status(self):
        return {"stage": self.progress["stage"], **self.retry.view, "generation_probe": self.probe_status,
                "card_pressure": self.card_pressure,
                "tuning": self.tune.view}

    def tuning_resources(self):
        ram, commit = memory_room()
        try:
            used = gpu()[2]
        except subprocess.SubprocessError as exc:
            raise OSError("그래픽카드 실측값을 읽지 못했습니다") from exc
        return used, round(ram * 1024), round(commit * 1024)

    @contextmanager
    def tuning_trial(self, profile, resources, busy):
        if self.child or self.ready.is_set() or listening(ENGINE_PORT):
            raise RuntimeError("운영 엔진이 떠 있는 동안은 후보를 재지 않습니다")
        with tempfile.TemporaryDirectory(prefix="trial-", dir=self.data) as directory:
            with socket.socket() as reserved:
                reserved.bind(("127.0.0.1", 0))
                port = reserved.getsockname()[1]
            argv = engine_argv(self.exe, self.model, profile, directory, port=port,
                               projector=self.projector if profile.vision else None)
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("JARVIS_", "LLAMA_ARG_"))}
            env.update(CUDA_VISIBLE_DEVICES=self.tune_device, CUDA_DEVICE_ORDER="PCI_BUS_ID")
            if busy():
                raise InterruptedError()
            proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                self.lease.state["trial_child"] = identity(psutil.Process(proc.pid))
                self.lease.record()
                deadline = time.monotonic() + 25
                while proc.poll() is None and time.monotonic() < deadline:
                    if busy():
                        raise InterruptedError()
                    used, ram, commit = resources()
                    if used > self.tune_total - SPILL_MARGIN_MIB or min(ram, commit) < 1024:
                        raise RuntimeError("측정용 엔진 자원 부족")
                    try:
                        with engine_http.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.5) as response:
                            healthy = json.load(response).get("status") == "ok"
                    except (OSError, ValueError):
                        healthy = False
                    if healthy:
                        owner = listening(port)
                        if owner and owner.pid == proc.pid:
                            yield port
                            return
                        break
                    time.sleep(0.2)
                raise RuntimeError("측정용 엔진 기동 실패")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(15)
                self.lease.state.pop("trial_child", None)
                self.lease.record()

    def _retry(self, exc):
        delay = self.retry.fail(exc)
        self.error = self.retry.view["last_error"]
        self._progress("retry_wait" if delay else "failed")
        LOG.warning("엔진 장애. 다음 시도까지 %s초. %s", delay, self.error)
        return delay is not None and not self.stop_event.wait(delay)

    def _watch(self):
        from .pack_ram import engine_yield, heavy_busy

        while not self.stop_event.is_set():
            try:
                if (sys.platform != "win32" or not self.exe.is_file() or not self.model.is_file()
                        or not managed_files_ready(self.data)):
                    raise EngineConfigurationError("Windows, llama-server.exe와 GGUF가 필요합니다")
                if listening(BRIDGE_PORT) or listening(8097):
                    raise RuntimeError("다리 또는 Strata 포트를 이미 사용 중입니다")
                self.retry.attempt()
                self._progress("starting")
                with owner_lock(self.data), engine_yield(self.card_released.wait):
                    self._run(heavy_busy)
                return
            except Exception as exc:
                LOG.exception("엔진 기동 또는 복구 실패")
                if self.stop_event.is_set():
                    return
                if self.on_failure:
                    self.retry.fail(exc)
                    count = self.retry.view["consecutive_failures"]
                    again = self.retry.view["retryable"] and count <= len(CUSTOMER_RETRY_DELAYS)
                    record_failure(self.data, exc, count, retry=again)
                    if again:
                        self._progress("retry_wait")
                        if self.stop_event.wait(CUSTOMER_RETRY_DELAYS[count - 1]):
                            return
                        continue
                    self.on_failure(self.retry.view["last_error"])
                    return
                if not self._retry(exc):
                    return

    def _look_card_push(self):
        """새 표본을 다리에 적고 돌려준다. 계수를 못 읽은 동안 다리의 마지막 표시를 유지한다."""
        from .gpu_process_memory import dedicated_mib, pushed_mib

        bridge = self.bridge
        now = dedicated_mib(self.child.pid)
        if now is None:
            return
        base = getattr(bridge, "dedicated_base_mib", None)
        # 엔진이 스스로 몫을 늘린 것(KV 확보)은 새 기준으로 삼는다 — 줄어든 것만 밀림이다.
        if not base or now > base:
            bridge.dedicated_base_mib = base = now
        pushed = pushed_mib(base, now)
        if pushed and not getattr(bridge, "pushed_mib", 0):
            LOG.warning("engine card memory pushed out: %d MiB (base %d, now %d)", pushed, base, now)
        bridge.pushed_mib = pushed
        return pushed

    def _monitor(self, profile, heavy_busy, *, can_downshift=True):
        ready_since = time.monotonic()
        next_probe = ready_since + GENERATION_CHECK_SECONDS
        sick = probe_failures = 0
        probing = profile.unified and profile.slots >= 3
        self.probe_status = {"state": "waiting" if probing else "unsupported_profile", "consecutive_failures": 0}
        next_card_look = ready_since
        card_push_samples = 0
        while not self.stop_event.wait(1) and not heavy_busy():
            if self.child.poll() is not None:
                return "엔진 프로세스 종료"
            fresh_card_sample = time.monotonic() >= next_card_look
            if fresh_card_sample:
                next_card_look = time.monotonic() + CARD_LOOK_SECONDS
                pushed = self._look_card_push()
                card_push_samples = (card_push_samples + 1
                                     if pushed is not None and pushed >= PUSHED_MIN_MIB else 0)
            healthy = self.bridge.ready()
            sick = 0 if healthy else sick + 1
            if sick >= SICK_LIMIT:
                return "엔진 health 연속 실패"
            if (healthy and fresh_card_sample and can_downshift and card_push_samples >= CARD_PUSH_CONSECUTIVE
                    and self.can_probe()):
                return CARD_DOWNSHIFT
            now = time.monotonic()
            if healthy and now - ready_since >= HEALTHY_RESET_SECONDS and not probe_failures and self.error:
                self.retry.clear()
                self.error = ""
            if probing and healthy and now >= next_probe and self.can_probe():
                next_probe = now + GENERATION_CHECK_SECONDS
                probe = self.bridge.probe_generation()
                if probe is not None:
                    probe_failures = 0 if probe else probe_failures + 1
                self.probe_status = {"state": "skipped" if probe is None else "ok" if probe else "failed",
                                     "checked_at": datetime.now(UTC).isoformat(),
                                     "consecutive_failures": probe_failures}
                if probe_failures >= SICK_LIMIT:
                    return "1토큰 생성 확인 연속 실패"
            if healthy and not probe_failures:
                self.bridge.checkpoint()
            # ★ 느린 상태로 굳은 엔진은 쉴 때 저장하고 다시 띄운다 (2026-12-07). 같은 엔진이 09:05 뒤 앞부분 읽기 초당
            #   2,700→650 으로 굳어 첫 글자가 107초 · 다른 일 없이 재도 650 · 다시 띄우자 3,500. 실패로 돌려주면
            #   `on_failure` 가 옛 모델로 내려앉히므로(같은 날 실측) 실패가 아니라 「그냥 다시 띄움」(None)으로 나간다.
            if (healthy and now - self.stale_restart_at >= STALE_RESTART_GAP_SECONDS
                    and self.bridge.stale_reads() is True and self.can_probe()):
                self.stale_restart_at = now
                self.stale_restarts += 1
                LOG.warning("engine prefill stuck slow (best %.0f tok/s) — saving slots and relaunching",
                            self.bridge.best_read_rate)
                return None
        return None

    def _run(self, heavy_busy):
        self.card_pressure = {"downshifts": 0, "reason": None, "pushed_mib": 0}
        if (self.data / "engine_card_lease.json").is_file():
            self._progress("restoring_ollama")
        self.lease.restore()
        if self.customer_checks and (problem := customer_ram_problem()):
            raise EngineConfigurationError(problem)
        device, total, _ = gpu()
        self.tune_device, self.tune_total = device, total
        driver = None
        if self.customer_checks and not manual_install():
            driver, capability = cuda_details()
            if problem := cuda_problem(driver, capability):
                raise EngineConfigurationError(problem)
            if variant_for_capability(capability) != self.assets.variant or not self.assets.verify_runtime():
                raise EngineConfigurationError("runtime_integrity")
        profiles = profiles_for(total)
        if not profiles:
            raise EngineConfigurationError("이 카드에 검증된 엔진 프로필이 없습니다")
        # Ollama를 내린 뒤 실제 용량으로 후보를 판정한다.
        tune_profiles = profiles
        projector_id = ""
        if self.projector and self.projector.is_file():
            projector_sha = file_sha(self.projector)
            if self.customer_checks and not manual_install() and self.assets.manifest.get(PROJECTOR) != projector_sha:
                raise EngineConfigurationError("model_integrity")
            projector_id = projector_sha[:16]
            profiles = tuple(candidate for profile in profiles
                             for candidate in (replace(profile, vision=True), profile))
        try:
            if self.customer_checks and not manual_install():
                sha, shards, size = model_identity(self.model, self._progress,
                    expected=self.assets.manifest, stop=self.stop_event.is_set)
            else:
                sha, shards, size = model_identity(self.model, self._progress)
        except (FileNotFoundError, ValueError) as exc:
            raise EngineConfigurationError("model_integrity") from exc
        # Executable bytes identify even a replacement build under the same directory.
        build = build_identity(self.exe) + "-" + shards
        if self.stop_event.is_set():
            return
        if self.customer_checks and not driver:
            driver, _ = cuda_details()
        if self.customer_checks and driver:
            if not manual_install():
                build_for_tune = build + "-" + file_sha(self.assets.component)
            else:
                build_for_tune = build
            self.tune.configure(tune_hardware(device), driver, sha, build_for_tune + projector_id,
                                wizard_candidates(tune_profiles[0]))
        self.lease.acquire()
        try:
            if self.tune.wizard_requested and self.tune.key:
                self._progress("measure_engine")
                self.card_released.clear()
                self.tune.measure(self, heavy_busy, vision=bool(projector_id))
            index = 0
            rung_width = 2 if projector_id else 1
            downshift = None
            downshift_blocked = False
            while not self.stop_event.is_set():
                if heavy_busy():
                    self.paused = True
                    self._progress("paused")
                    self._down()
                    self.stop_event.wait(1)
                    continue
                self.paused = False
                baseline_used = gpu()[2]
                if self.customer_checks:
                    ram, commit = memory_room()
                else:
                    ram = commit = psutil.virtual_memory().available / 1024**3
                preferred = (self.tune.winner() if downshift is None
                             and not self.card_pressure["downshifts"] else None)
                priorities = ((replace(preferred, vision=True), preferred) if projector_id else (preferred,)) if preferred else ()
                candidates = priorities + tuple(p for p in profiles if p not in priorities) if index == 0 else profiles[index:]
                if downshift is not None:
                    candidates = profiles[index:(index // rung_width + 1) * rung_width]
                for profile in candidates:
                    problem = profile_problem(profile, total, baseline_used, ram, commit)
                    if not problem:
                        if profile in profiles:
                            index = profiles.index(profile)
                        break
                else:
                    if downshift is None:
                        raise EngineConfigurationError(problem or "vram")
                    # 카드 여유와 별개로 다음 배치의 호스트 메모리가 모자랄 수 있다.
                    profile, index, pushed = downshift
                    downshift = None
                    downshift_blocked = True
                    self.card_pressure = {**self.card_pressure, "reason": f"next_profile_{problem}", "pushed_mib": pushed}
                    LOG.warning("engine card pressure: next profile unavailable (%s); restoring %s",
                                problem, profile_name(profile))
                preferred_attempt = bool(preferred and preferred != tune_profiles[0] and profile in priorities)
                self.active_profile = profile
                window = profile.window
                vision = profile.vision
                self.bridge = EngineBridge(
                    ENGINE_URL, self.data, sha, build + ("-v" + projector_id if vision else ""),
                    profile.kv, window, profile.slots, size=size,
                    cache_dir=self.data / "engine_slots_vision" if vision else None,
                    ram_swap=ram_swap_enabled() and ram_prompt_cache_on(profile),
                )
                self.retry.attempt()
                self._progress("load_engine")
                # 팩 표시를 본 뒤에만 띄운다. 이미 시작했다면 자식 종료까지 팩이 기다린다.
                self.card_released.clear()
                if heavy_busy() or self.stop_event.is_set():
                    self.card_released.set()
                    self._down()
                    continue
                self._launch(profile, device)
                deadline = time.monotonic() + 300
                while not self.stop_event.is_set() and not heavy_busy() and self.child.poll() is None:
                    if self.bridge.ready():
                        owner = listening(ENGINE_PORT)
                        if owner is None or owner.pid != self.child.pid:
                            raise RuntimeError("health responder is not the managed engine")
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError("기동 시한 안에 엔진 health가 응답하지 않았습니다")
                    self.stop_event.wait(0.5)
                if self.stop_event.is_set() or heavy_busy():
                    self._down()
                    continue
                if profile.auto_fit and self.child.poll() is None and not self.bridge.window_matches(window):
                    raise RuntimeError("자동 배치 엔진에서 지정한 컨텍스트를 확인할 수 없습니다")
                if vision and (self.child.poll() is not None or not self.bridge.probe_projector()):
                    LOG.warning("Vision profile unavailable; trying text profile")
                    self._down()
                    if preferred_attempt:
                        self.tune.abandon(tune_profiles[0])
                        index = 0
                    else:
                        index += 1
                    continue
                self.bridge.projector_loaded = vision
                used = gpu()[2]
                if profile.slots >= 3 and self.child.poll() is None and used <= total - SPILL_MARGIN_MIB:
                    self._progress("prepare_slots")
                    self.bridge.preload(lambda: self.stop_event.is_set() or heavy_busy())
                    used = gpu()[2]
                    if self.stop_event.is_set() or heavy_busy():
                        self._down()
                        continue
                exited = self.child.poll() is not None
                if exited or used > total - SPILL_MARGIN_MIB:
                    self._down(save_state=False)
                    if preferred_attempt:
                        self.tune.abandon(tune_profiles[0])
                        index = 0
                        continue
                    index += 1
                    if index >= len(profiles):
                        if exited or baseline_used >= 1024:
                            raise RuntimeError("엔진 프로필 기동 중 프로세스가 종료됐거나 카드가 바쁩니다")
                        raise EngineConfigurationError("검증된 프로필이 모두 카드 메모리 문턱을 넘었습니다")
                    continue
                self.bridge.vram = max(0, used - baseline_used) * 1024**2
                # 켜진 직후 엔진이 쥔 카드 전용 몫 — 뒤에 다른 프로그램이 카드를 잡아 윈도우가 밀어내면 줄어든다(12-07 · gpu_process_memory).
                from .gpu_process_memory import dedicated_mib

                self.bridge.dedicated_base_mib = dedicated_mib(self.child.pid)
                self.bridge.pushed_mib = 0
                self._apply_window(window)
                self.server = ThreadingHTTPServer(("127.0.0.1", BRIDGE_PORT), self.bridge.handler())
                self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
                self.server_thread.start()
                self.ready.set()
                self.tune.current(profile)
                self._progress("ready")
                if downshift is not None:
                    previous, _, pushed = downshift
                    self.card_pressure = {"downshifts": self.card_pressure["downshifts"] + 1,
                                          "reason": "dedicated_memory_pushed", "pushed_mib": pushed}
                    LOG.warning("engine card pressure: %d MiB pushed; changed %s -> %s",
                                pushed, profile_name(previous), profile_name(profile))
                    downshift = None
                # 위저드의 옮기기 변형과 그림/글 쌍은 같은 카드 메모리 단계다.
                rung_profile = replace(profile, op_offload=True)
                rung_index = profiles.index(rung_profile) if rung_profile in profiles else index
                next_index = (rung_index // rung_width + 1) * rung_width
                can_downshift = total < 24000 and not downshift_blocked and next_index < len(profiles)
                failure = self._monitor(profile, heavy_busy, can_downshift=can_downshift)
                if failure is CARD_DOWNSHIFT:
                    pushed = self.bridge.pushed_mib
                    self._down(save_state=True)
                    downshift = (profile, index, pushed)
                    index = next_index
                    continue
                self._down(save_state=not failure)
                if failure and not self.stop_event.is_set():
                    if self.on_failure:
                        raise RuntimeError(failure)
                    if not self._retry(RuntimeError(failure)):
                        return
        finally:
            try:
                self._down()
            finally:
                self.lease.restore()


@contextmanager
def owner_lock(data):
    import msvcrt

    # Both the app and a smoke run with a private data directory operate the same Windows task.
    directory = Path(os.environ["LOCALAPPDATA"]) / "Sonjari"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "engine_card.lock").open("a+b") as card, (Path(data) / "engine_owner.lock").open("a+b") as lock:
        card.seek(0)
        msvcrt.locking(card.fileno(), msvcrt.LK_NBLCK, 1)
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


@contextmanager
def asset_install_guard(data):
    # 다른 본체나 실측 도구가 같은 엔진을 쥐고 있어도 실행 파일을 덮지 않는다.
    with ExitStack() as locks:
        try:
            locks.enter_context(owner_lock(data))
        except (OSError, ImportError) as exc:
            raise AssetError("engine_busy") from exc
        if listening(ENGINE_PORT) or (Path(data) / "engine_card_lease.json").is_file():
            raise AssetError("engine_busy")
        yield


def recover(data):
    with owner_lock(data):
        CardLease(data).restore()


def engine_idle(runtime):
    try:
        return (runtime.state.snapshot().state.value == "idle"
                and not any(runtime.store.list_job_summaries(1, state) for state in ("running", "queued")))
    except (OSError, sqlite3.Error):
        return False


class LeaseRecovery:
    """본체를 띄운 채 남은 카드 일지를 복구한다."""

    def __init__(self, data, recovered):
        self.data = data
        self.recovered = recovered
        self.retry = RetryStatus()
        self.stopping = threading.Event()
        self.stage = "restoring_ollama"
        self.thread = threading.Thread(target=self._run, name="sonjari-lease-recovery", daemon=True)

    def status(self):
        return {"stage": self.stage, **self.retry.view}

    def stop(self):
        self.stopping.set()
        self.thread.join(timeout=1)

    def _run(self):
        while not self.stopping.is_set():
            try:
                self.stage = "restoring_ollama"
                self.retry.attempt()
                recover(self.data)
            except Exception as exc:
                delay = self.retry.fail(exc)
                self.stage = "retry_wait" if delay else "failed"
                LOG.exception("Ollama 카드 일지 복구 실패")
                if delay is None or self.stopping.wait(delay):
                    return
            else:
                self.retry.clear()
                self.stage = "recovered"
                if not self.stopping.is_set():
                    self.recovered()
                return
