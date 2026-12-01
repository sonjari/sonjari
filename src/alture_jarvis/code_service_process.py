"""한 조회의 자식 전부를 한 수명에 묶는다. 준비 신호 전에는 서버를 띄우지 않는다."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


class WindowsJob:
    def __init__(self):
        from ctypes import wintypes as w

        from .winapi import kernel32 as k
        self.kernel = k
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

        class Limits(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                        ("flags", w.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                        ("processes", w.DWORD), ("affinity", ctypes.c_size_t),
                        ("priority", w.DWORD), ("scheduling", w.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("basic", Limits), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            k.CloseHandle(self.handle)
            raise error

    def attach(self, proc):
        if not self.kernel.AssignProcessToJobObject(self.handle, int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        self.kernel.TerminateJobObject(self.handle, 1)
        # 종료 요청은 비동기다. 마지막 자식이 작업 폴더를 놓은 뒤에 지운다.
        accounting = (ctypes.c_uint32 * 12)()
        deadline = time.monotonic() + 2
        while self.kernel.QueryInformationJobObject(self.handle, 1, accounting, ctypes.sizeof(accounting), None):
            if not accounting[10] or time.monotonic() >= deadline:
                break
            time.sleep(.01)
        self.kernel.CloseHandle(self.handle)


@contextmanager
def workspace():
    folder = tempfile.TemporaryDirectory(prefix="sonjari-code-")
    try:
        yield folder.name
    finally:
        for attempt in range(30):
            try:
                folder.cleanup()
                break
            except PermissionError:
                if attempt == 29:
                    raise
                time.sleep(.03)


def _stop_session(leader):
    try:
        os.killpg(leader, signal.SIGKILL)
    except ProcessLookupError:
        pass
    # 디버거는 실행 파일을 다른 프로세스 그룹에 둔다. 같은 세션의 나머지도 회수한다.
    listing = subprocess.run(["/bin/ps", "-A", "-o", "pid="], capture_output=True, timeout=2, check=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for raw in listing.stdout.split():
        pid = int(raw)
        try:
            if os.getsid(pid) == leader:
                os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def exchange(request, *, timeout, cancelled=None):
    try:
        return _exchange(request, timeout, cancelled)
    except (OSError, subprocess.SubprocessError):
        return {"status": "unavailable"}


def _exchange(request, timeout, cancelled):
    deadline = time.monotonic() + timeout
    job = None
    proc = None
    helper = Path(__file__).with_name("code_service_wire.py")
    if getattr(sys, "frozen", False) or not helper.is_file():
        return {"status": "unavailable"}
    with workspace() as tmp:
        try:
            Path(tmp, "request.json").write_text(json.dumps(request), encoding="utf-8")
            if os.name == "nt":
                job = WindowsJob()
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", str(helper)], cwd=tmp,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=os.name != "nt", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if job:
                job.attach(proc)
            payload = b"start\n"
            while True:
                if cancelled and cancelled():
                    return {"status": "cancelled"}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"status": "timeout"}
                try:
                    output, _ = proc.communicate(payload, timeout=min(remaining, .2))
                    return json.loads(output)
                except subprocess.TimeoutExpired:
                    payload = None
        except (ValueError, OSError, subprocess.SubprocessError):
            return {"status": "unavailable"}
        finally:
            if job:
                job.close()
            if proc:
                if os.name != "nt":
                    _stop_session(proc.pid)
                proc.kill()
                proc.communicate()

