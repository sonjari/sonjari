"""카드별 임대를 프로세스 간에 공유한다."""
from __future__ import annotations

import ctypes
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

# 실행기 한 번의 상한(초). PID가 재사용된 임대에는 이 시간의 절반만큼 여유를 준다.
RUN_TIMEOUT_SEC = 1800
_MAX_LEASE_NS = RUN_TIMEOUT_SEC * 3 * 1_000_000_000 // 2


@dataclass(frozen=True)
class Lease:
    path: Path
    pid: int
    started: int


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        from _winapi import GetExitCodeProcess, WaitForSingleObject, WAIT_TIMEOUT
        from ..winapi import kernel32

        handle = kernel32.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # 접근이 제한된 주인의 카드도 보호한다.
        try:
            # 259(STILL_ACTIVE)로 종료한 프로세스도 있어 핸들의 종료 신호까지 본다.
            return GetExitCodeProcess(handle) == 259 and WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """같은 경로를 쓰는 프로세스끼리 짧은 파일 갱신을 직렬화한다."""
    # 파일은 남겨 둔다. 잠금 자체는 핸들을 닫거나 프로세스가 끝나면 풀린다.
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _read(path: Path) -> dict:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _held(path: Path) -> bool:
    record = _read(path)
    started = record.get("started")
    if type(started) is not int or time.time_ns() - started > _MAX_LEASE_NS:
        return False
    pid = record.get("pid")
    return type(pid) is int and 0 < pid <= 0x7fffffff and _alive(pid)


def leased(lease_dir: Path) -> set[int]:
    folder = Path(lease_dir)
    if not folder.is_dir():
        return set()
    with file_lock(folder / ".gpu_lease.lock"):
        return {int(path.stem[4:]) for path in folder.glob("gpu_*.json")
                if path.stem[4:].isdecimal() and _held(path)}


def acquire(lease_dir: Path, index: int, what: str) -> Lease:
    folder = Path(lease_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"gpu_{int(index)}.json"
    with file_lock(folder / ".gpu_lease.lock"):
        if _held(path):
            raise FileExistsError(f"busy: GPU {index}번을 다른 작업이 쓰고 있다")
        lease = Lease(path, os.getpid(), time.time_ns())
        record = {"index": int(index), "pid": lease.pid, "what": what, "started": lease.started}
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return lease


def release(lease: Lease) -> None:
    with file_lock(lease.path.parent / ".gpu_lease.lock"):
        record = _read(lease.path)
        if record.get("pid") == lease.pid == os.getpid() and record.get("started") == lease.started:
            lease.path.unlink()
