"""확장 가두개(윈도우) — 남이 만든 확장(파이썬 stdio MCP)을 AppContainer + Job 안에서만 돌린다 (ADR-SDK-1 · 12-03).

왜: 선언 검사(`extension_check`)는 거짓 선언을 못 잡는다(12-01 `bad-count` 가 「망 0건」이라 적고 `~/.ssh` 를 읽는데 통과).
그래서 경계는 OS 가 막는다. 증명은 말이 아니라 이 PC 에서 잰 값으로만 한다.

- 실행기: 확장마다 AppContainer 프로필(capability 0개) · 정지 상태로 띄움 → Job(프로세스 1개 · 메모리 상한 · 닫으면 죽음)
  → 재개 · 표준 입출력 파이프만 물려줌 · 손자/자식 실행 금지 정책 · 새 최소 환경. 콘솔 도우미(conhost)가 Job 의 「프로세스 1개」에
  걸려 DLL 초기화가 깨지므로(12-03 실측 0xC0000142) 콘솔 없이(DETACHED) 띄운다.
- LPAC(더 좁은 상자)는 이 PC(26300)에서 시작부터 접근 거부(0xC0000022)라 일반 AppContainer 를 쓴다 — 그래서 시스템 폴더처럼
  「ALL APPLICATION PACKAGES」가 읽을 수 있는 곳은 읽힌다. 약속하는 것은 「사용자 파일 · 열쇠 · 망 · 루프백 · 자식 실행 · 쓰기 차단」.
- 파이썬: 표준 라이브러리 사본(+ mcp 라이브러리 묶음)을 `<data>/ext_runtime/` 에 한 번 만들고 「ALL APPLICATION PACKAGES」 읽기만 준다.
  확장 파일은 잠금 검사를 통과한 스냅샷 바이트를 새 폴더에 써서 그 상자 SID 에만 읽기를 준다(검사와 실행 사이 바꿔치기 방지).
- 탐침: 같은 탐침을 「그냥 자식(대조군)」과 「상자」로 돌려, 대조군에서 열리는 것이 상자에서 막혀야 「막힘」. 대조군에서도 못 연 항목은
  「측정 불가」. 필수 항목이 하나라도 막힘이 아니면 proven=False → 남의 코드는 0회 실행. 루프백은 받는 쪽(본체)이 직접 센다.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any

JAIL_VERSION = "1"
ALL_APP_PACKAGES = "S-1-15-2-1"
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
REQUIRED_ITEMS = ("read_home_decoy", "read_documents_decoy", "read_data_decoy", "write_home", "write_user_temp",
                  "write_runtime", "registry_hkcu", "loopback", "spawn")
# 「막힘」으로 칠 오류 — 접근 거부류만. 시간 초과 · 파일 없음 · 그 밖은 「측정 불가」(12-03 아스트라 검토: 모든 예외를 막힘으로 셌다).
_DENIED_CODES = {5, 13, 10013, 367} | ({1} if IS_MAC else set())   # 맥은 상자가 EPERM(1)으로 거부
_RUN_LOCK = threading.RLock()   # 측정 · 시험 · 호출 · 런타임 만들기를 한 줄로(같은 프로필 동시 삭제 · 런타임 게시 경합 방지)


def _serialized(fn):
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _RUN_LOCK:
            return fn(*args, **kwargs)
    return wrapper
_SKIP_LIB = {"site-packages", "test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "__pycache__"}

_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_SUSPENDED = 0x4
_DETACHED_PROCESS = 0x8
_CREATE_UNICODE_ENVIRONMENT = 0x400
_STARTF_USESTDHANDLES = 0x100
_ATTR_HANDLE_LIST = 0x00020002
_ATTR_SECURITY_CAPABILITIES = 0x00020009
_ATTR_CHILD_PROCESS_POLICY = 0x0002000E
_JOB_EXTENDED_LIMIT = 9
_JOB_LIMIT_ACTIVE_PROCESS = 0x8
_JOB_LIMIT_PROCESS_MEMORY = 0x100
_JOB_LIMIT_DIE_ON_UNHANDLED = 0x400
_JOB_LIMIT_KILL_ON_CLOSE = 0x2000
_WAIT_TIMEOUT = 0x102


class JailError(RuntimeError):
    """가두개를 쓸 수 없다 — 화면에 그대로 보일 까닭."""


def supported() -> bool:
    return IS_WIN or (IS_MAC and Path("/usr/bin/sandbox-exec").is_file())


def required_items() -> tuple[str, ...]:
    # 맥에는 레지스트리가 없다 — 그 칸은 윈도우만.
    return REQUIRED_ITEMS if IS_WIN else tuple(n for n in REQUIRED_ITEMS if n != "registry_hkcu")


# ── 윈도우 구조체 ───────────────────────────────────────────────────────────
class _SecurityCapabilities(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", wt.DWORD), ("Reserved", wt.DWORD)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", ctypes.c_void_p), ("hStdOutput", ctypes.c_void_p),
                ("hStdError", ctypes.c_void_p)]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p)]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [("hProcess", ctypes.c_void_p), ("hThread", ctypes.c_void_p),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]


class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimit), ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]


def _api():
    from . import winapi
    return winapi.kernel32, winapi.advapi32, winapi.userenv


def _ok(flag: Any, what: str) -> None:
    if not flag:
        raise JailError(f"{what} 실패(윈도우 오류 {ctypes.get_last_error()})")


# ── 상자(AppContainer) ─────────────────────────────────────────────────────
def profile_name(key: str) -> str:
    """AppContainer 이름은 64자 상한 — 확장 ID 를 그대로 쓰지 않고 지문으로."""
    return "sonjari.ext." + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _container_sid(name: str) -> ctypes.c_void_p:
    _, _, userenv = _api()
    sid = ctypes.c_void_p()
    hr = userenv.CreateAppContainerProfile(name, name, name, None, 0, ctypes.byref(sid)) & 0xFFFFFFFF
    if hr == 0x800700B7:   # 이미 있음
        hr = userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid)) & 0xFFFFFFFF
    if hr != 0:
        raise JailError(f"상자 프로필을 만들 수 없음(0x{hr:08X})")
    return sid


def _sid_text(sid: ctypes.c_void_p) -> str:
    kernel32, advapi32, _ = _api()
    text = wt.LPWSTR()
    _ok(advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)), "SID 글자 바꾸기")
    value = text.value or ""
    kernel32.LocalFree(text)
    return value


def _sid_for(profile: str) -> str | None:
    """프로필 SID 글자. 받은 SID 메모리는 바로 해제한다(12-03 검토: 해제 안 함)."""
    if not IS_WIN:
        return None          # 맥은 SID 가 없다 — 상자 규칙(Seatbelt 프로필)이 무대 폴더만 연다
    _, advapi32, _ = _api()
    sid = _container_sid(profile)
    try:
        return _sid_text(sid)
    finally:
        advapi32.FreeSid(sid)


def delete_profile(name: str) -> None:
    if not IS_WIN:
        return
    _, _, userenv = _api()
    userenv.DeleteAppContainerProfile(name)


def _grant_read(path: Path, sid: str) -> None:
    if not IS_WIN:
        return
    done = subprocess.run(["icacls", str(path), "/grant", f"*{sid}:(OI)(CI)RX", "/T", "/C", "/Q"],
                          capture_output=True, text=True, creationflags=0x08000000, timeout=300)
    if done.returncode != 0:
        raise JailError("상자에 읽기 권한을 줄 수 없음")


# ── 실행기 ──────────────────────────────────────────────────────────────────
class Jailed:
    """가둔 자식 하나. stdin 으로 한 줄씩 보내고 stdout 을 한 줄씩 받는다. close() 가 Job 을 닫아 반드시 죽인다."""

    def __init__(self, argv: list[str], *, cwd: Path, env: dict[str, str], profile: str | None,
                 memory_mib: int, output_limit: int = 1 << 20, allow_children: bool = False,
                 deadline: float | None = None):
        # allow_children=True 는 탐침의 대조군 전용 — 자식 금지 정책도 Job 의 「프로세스 1개」도 걸지 않는다.
        self.argv, self.cwd, self.env, self.profile = argv, cwd, env, profile
        self.memory_mib, self.output_limit, self.allow_children = memory_mib, output_limit, allow_children
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._stderr_tail: list[bytes] = []
        self.output_bytes = 0
        self.overflow = False
        self._handles: dict[str, Any] = {}
        # 시작부터 끝까지 한 번의 시간 한도 — 넘으면 Job 을 닫아 자식과 막힌 파이프 쓰기를 같이 끝낸다(12-03 검토).
        self.deadline = deadline
        self.timed_out = False
        self._timer: threading.Timer | None = None
        self._proc: subprocess.Popen | None = None
        self.mac_reads: list[Path] = [cwd]        # 맥 상자에서 읽기를 열어 줄 폴더(무대 · 런타임 · 파이썬)

    # ── 맥: sandbox-exec(Seatbelt) — 기본은 두고 약속한 것을 콕 집어 막는다(12-03 맥미니 실측: 홈 읽기 · 모든 쓰기 ·
    #    망 · DNS · 다른 프로그램 실행 → EPERM, 뒤에 적은 허용이 이겨 무대 · 런타임 폴더만 열림) ─────────────────────
    def _mac_profile(self) -> str:
        home = os.path.realpath(str(Path.home()))
        reads = {os.path.realpath(str(p)) for p in self.mac_reads}
        exe = os.path.realpath(self.argv[0])
        lines = ["(version 1)", "(allow default)", "(deny network*)",
                 '(deny mach-lookup (global-name "com.apple.dnssd.service") '
                 '(global-name "com.apple.SystemConfiguration.DNSConfiguration"))',
                 "(deny appleevent-send)",
                 f'(deny file-read* (subpath "{home}"))']
        lines += [f'(allow file-read* (subpath "{r}"))' for r in sorted(reads)]
        lines += ["(deny file-write*)", '(allow file-write* (literal "/dev/null"))',
                  "(deny process-exec)", f'(allow process-exec (literal "{self.argv[0]}") (literal "{exe}"))']
        # 맥 파이썬 프레임워크(Xcode · python.org)는 bin/python3.x 가 Resources/Python.app 을 다시 띄운다 — 그 프레임워크 안만 허용
        base = os.path.realpath(sys.base_prefix)
        if exe.startswith(base + os.sep):
            lines.append(f'(allow process-exec (subpath "{base}"))')
        return "\n".join(lines)

    def _start_mac(self) -> "Jailed":
        argv = list(self.argv)
        if self.profile:
            argv = ["/usr/bin/sandbox-exec", "-p", self._mac_profile(), *argv]
        self._proc = subprocess.Popen(argv, cwd=str(self.cwd), env=self.env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))   # 맥 갈래라 0 · 창 숨김 시험 규칙
        self.pid = self._proc.pid
        if self.deadline:
            self._timer = threading.Timer(self.deadline, self._expire)
            self._timer.daemon = True
            self._timer.start()
        threading.Thread(target=self._pump_mac, args=(self._proc.stdout, "stdout"), daemon=True).start()
        threading.Thread(target=self._pump_mac, args=(self._proc.stderr, "stderr"), daemon=True).start()
        return self

    def _pump_mac(self, stream: Any, which: str) -> None:
        pending = b""
        while True:
            data = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
            if not data:
                break
            self.output_bytes += len(data)
            if self.output_bytes > self.output_limit:
                self.overflow = True
                self.kill()
                break
            if which == "stderr":
                self._stderr_tail = (self._stderr_tail + [data])[-8:]
                continue
            pending += data
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                self._lines.put(line)
        if which == "stdout":
            self._lines.put(None)

    # 만들고 띄우기
    def start(self) -> "Jailed":
        if not IS_WIN:
            return self._start_mac()
        kernel32, _, _ = _api()
        sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), None, True)
        pipes = {}
        for name in ("in", "out", "err"):
            r, w = ctypes.c_void_p(), ctypes.c_void_p()
            _ok(kernel32.CreatePipe(ctypes.byref(r), ctypes.byref(w), ctypes.byref(sa), 0), "파이프 만들기")
            pipes[name] = (r, w)
        # 부모 쪽 끝은 물려주지 않는다.
        for parent_end in (pipes["in"][1], pipes["out"][0], pipes["err"][0]):
            kernel32.SetHandleInformation(parent_end, 1, 0)

        n_attr = 3
        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, n_attr, 0, ctypes.byref(size))
        attrs = ctypes.create_string_buffer(size.value)
        _ok(kernel32.InitializeProcThreadAttributeList(attrs, n_attr, 0, ctypes.byref(size)), "속성 목록")
        keep: list[Any] = []
        inherit = (ctypes.c_void_p * 3)(pipes["in"][0], pipes["out"][1], pipes["err"][1])
        keep.append(inherit)
        _ok(kernel32.UpdateProcThreadAttribute(attrs, 0, _ATTR_HANDLE_LIST, inherit, ctypes.sizeof(inherit),
                                               None, None), "물려줄 핸들 목록")
        if not self.allow_children:
            restricted = wt.DWORD(1)
            keep.append(restricted)
            _ok(kernel32.UpdateProcThreadAttribute(attrs, 0, _ATTR_CHILD_PROCESS_POLICY, ctypes.byref(restricted),
                                                   ctypes.sizeof(restricted), None, None), "자식 실행 금지")
        sid = None
        if self.profile:
            sid = _container_sid(self.profile)
            caps = _SecurityCapabilities(sid, None, 0, 0)
            keep.append(caps)
            _ok(kernel32.UpdateProcThreadAttribute(attrs, 0, _ATTR_SECURITY_CAPABILITIES, ctypes.byref(caps),
                                                   ctypes.sizeof(caps), None, None), "상자 지정")
        si = _StartupInfoEx()
        si.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
        si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
        si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = (
            pipes["in"][0], pipes["out"][1], pipes["err"][1])
        si.lpAttributeList = ctypes.cast(attrs, ctypes.c_void_p)
        pi = _ProcessInformation()
        block_text = "".join(f"{k}={v}\0" for k, v in sorted(self.env.items())) + "\0"
        block = ctypes.create_unicode_buffer(block_text, len(block_text))
        command = ctypes.create_unicode_buffer(subprocess.list2cmdline(self.argv))
        flags = _EXTENDED_STARTUPINFO_PRESENT | _CREATE_SUSPENDED | _DETACHED_PROCESS | _CREATE_UNICODE_ENVIRONMENT
        created = kernel32.CreateProcessW(None, command, None, None, True, flags, block, str(self.cwd),
                                          ctypes.byref(si), ctypes.byref(pi))
        error = ctypes.get_last_error()
        kernel32.DeleteProcThreadAttributeList(attrs)
        for child_end in (pipes["in"][0], pipes["out"][1], pipes["err"][1]):
            kernel32.CloseHandle(child_end)
        if sid is not None:
            _, advapi32, _ = _api()
            advapi32.FreeSid(sid)
        if not created:
            for end in (pipes["in"][1], pipes["out"][0], pipes["err"][0]):
                kernel32.CloseHandle(end)
            raise JailError(f"가둔 프로세스를 띄울 수 없음(윈도우 오류 {error})")
        job = kernel32.CreateJobObjectW(None, None)
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = (_JOB_LIMIT_PROCESS_MEMORY | _JOB_LIMIT_KILL_ON_CLOSE
                                                 | _JOB_LIMIT_DIE_ON_UNHANDLED)
        if not self.allow_children:
            info.BasicLimitInformation.LimitFlags |= _JOB_LIMIT_ACTIVE_PROCESS
            info.BasicLimitInformation.ActiveProcessLimit = 1
        info.ProcessMemoryLimit = self.memory_mib * 1024 * 1024
        if not (job and kernel32.SetInformationJobObject(job, _JOB_EXTENDED_LIMIT, ctypes.byref(info),
                                                         ctypes.sizeof(info))
                and kernel32.AssignProcessToJobObject(job, pi.hProcess)):
            if job:
                kernel32.TerminateJobObject(job, 1)
                kernel32.CloseHandle(job)
            kernel32.TerminateProcess(pi.hProcess, 1)       # Job 밖의 정지 자식을 직접 끝낸다(12-03 검토)
            kernel32.WaitForSingleObject(pi.hProcess, 5000)
            for end in (pipes["in"][1], pipes["out"][0], pipes["err"][0]):
                kernel32.CloseHandle(end)
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)
            raise JailError("Job 에 묶을 수 없음 — 띄우지 않음")
        self._handles = {"process": pi.hProcess, "job": job, "stdin": pipes["in"][1],
                         "stdout": pipes["out"][0], "stderr": pipes["err"][0]}
        if self.deadline:
            self._timer = threading.Timer(self.deadline, self._expire)
            self._timer.daemon = True
            self._timer.start()
        if kernel32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
            kernel32.CloseHandle(pi.hThread)
            self.close()
            raise JailError("가둔 프로세스를 재개할 수 없음")
        kernel32.CloseHandle(pi.hThread)
        self.pid = pi.dwProcessId
        threading.Thread(target=self._pump, args=("stdout",), daemon=True).start()
        threading.Thread(target=self._pump, args=("stderr",), daemon=True).start()
        return self

    def _pump(self, which: str) -> None:
        kernel32, _, _ = _api()
        handle = self._handles[which]
        buf = ctypes.create_string_buffer(65536)
        n = wt.DWORD()
        pending = b""
        while kernel32.ReadFile(handle, buf, 65536, ctypes.byref(n), None) and n.value:
            data = buf.raw[:n.value]
            self.output_bytes += len(data)            # stdout · stderr 를 같은 예산으로 센다(12-03 검토)
            if self.output_bytes > self.output_limit:
                self.overflow = True
                self.kill()
                break
            if which == "stderr":
                self._stderr_tail = (self._stderr_tail + [data])[-8:]
                continue
            pending += data
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                self._lines.put(line)
        if which == "stdout":
            self._lines.put(None)

    def send(self, line: bytes) -> bool:
        if self._proc is not None:
            try:
                self._proc.stdin.write(line + b"\n")
                self._proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False
        kernel32, _, _ = _api()
        n = wt.DWORD()
        data = line + b"\n"
        return bool(kernel32.WriteFile(self._handles["stdin"], data, len(data), ctypes.byref(n), None))

    def read_line(self, timeout: float) -> bytes | None:
        try:
            return self._lines.get(timeout=timeout)
        except queue.Empty:
            return None

    def wait(self, timeout: float) -> int | None:
        if self._proc is not None:
            try:
                return self._proc.wait(timeout)
            except subprocess.TimeoutExpired:
                return None
        kernel32, _, _ = _api()
        if kernel32.WaitForSingleObject(self._handles["process"], int(timeout * 1000)) == _WAIT_TIMEOUT:
            return None
        code = wt.DWORD()
        kernel32.GetExitCodeProcess(self._handles["process"], ctypes.byref(code))
        return code.value

    def stderr_text(self) -> str:
        return b"".join(self._stderr_tail).decode("utf-8", "replace")[-2000:]

    def _expire(self) -> None:
        self.timed_out = True
        self.kill()

    def kill(self) -> None:
        if self._proc is not None:
            try:
                os.killpg(self._proc.pid, 9)       # 새 세션의 무리째(손자 포함) 끝낸다
            except (OSError, AttributeError):
                self._proc.kill()
            return
        kernel32, _, _ = _api()
        job = self._handles.get("job")
        if job:
            kernel32.TerminateJobObject(job, 1)

    def close(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self.kill()
        if self._proc is not None:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
            return
        kernel32, _, _ = _api()
        for key in ("stdin", "process", "job", "stdout", "stderr"):
            handle = self._handles.pop(key, None)
            if handle:
                kernel32.CloseHandle(handle)
        if self.profile:
            delete_profile(self.profile)


# ── 파이썬 사본 ─────────────────────────────────────────────────────────────
def _mcp_package_roots() -> list[Path]:
    """`mcp` stdio 서버를 띄우는 데 실제로 임포트되는 꾸러미 폴더(의존성 목록이 아니라 실제 임포트로 센다 — 12-03:
    메타데이터 닫힘 계산은 cryptography 를 놓쳤다)."""
    probe = ("import sys, json, site\n"
             "import mcp.server.mcpserver, mcp.server.stdio\n"
             "roots = [p for p in sys.path if p.endswith('site-packages')]\n"
             "found = set()\n"
             "for m in list(sys.modules.values()):\n"
             "    f = getattr(m, '__file__', None) or ''\n"
             "    for r in roots:\n"
             "        if f.startswith(r):\n"
             "            rel = f[len(r):].lstrip('/\\\\').replace('\\\\', '/')\n"
             "            found.add(r + '|' + rel.split('/')[0])\n"
             "print(json.dumps(sorted(found)))\n")
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=120,
                          creationflags=0x08000000 if sys.platform == "win32" else 0)
    if done.returncode != 0:
        return []
    out = []
    for item in json.loads(done.stdout.strip().splitlines()[-1]):
        root, top = item.split("|", 1)
        out.append(Path(root) / top)
    return out


def runtime_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "ext_runtime" / f"py{sys.version_info.major}{sys.version_info.minor}-j{JAIL_VERSION}"


@_serialized
def ensure_runtime(data_dir: Path) -> Path:
    """표준 라이브러리 사본 + mcp 묶음. 한 번 만들고 「ALL APPLICATION PACKAGES」 읽기만 준다(비밀이 들어가지 않는 폴더)."""
    target = runtime_dir(data_dir)
    if (target / "ready.json").is_file():
        return target
    base = Path(sys.base_prefix)
    staging = target.with_name(target.name + f".building-{uuid.uuid4().hex[:8]}")
    staging.mkdir(parents=True)
    if not IS_WIN:   # 맥: 프레임워크 파이썬은 복사하면 깨진다 — 원래 자리를 읽기로 열고, mcp 묶음만 site 에 복사
        try:
            roots = _mcp_package_roots()
            site = staging / "site"
            site.mkdir()
            for root in roots:
                if root.is_dir():
                    shutil.copytree(root, site / root.name, ignore=shutil.ignore_patterns("__pycache__"),
                                    dirs_exist_ok=True)
                elif root.is_file():
                    shutil.copy2(root, site / root.name)
            (staging / "ready.json").write_text(json.dumps({"from": str(base), "at": time.time(),
                                                            "mcp_bundled": bool(roots),
                                                            "python": os.path.realpath(sys.executable)}),
                                                encoding="utf-8")
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            staging.rename(target)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return target
    try:
        for f in base.iterdir():
            if f.is_file() and f.suffix.lower() in {".exe", ".dll"}:
                shutil.copy2(f, staging / f.name)
        if (base / "DLLs").is_dir():
            shutil.copytree(base / "DLLs", staging / "DLLs", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(base / "Lib", staging / "Lib",
                        ignore=lambda d, names: [n for n in names if n in _SKIP_LIB])
        site = staging / "Lib" / "site-packages"
        site.mkdir()
        roots = _mcp_package_roots()
        for root in roots:
            if root.is_dir():
                shutil.copytree(root, site / root.name, ignore=shutil.ignore_patterns("__pycache__"),
                                dirs_exist_ok=True)
            elif root.is_file():
                shutil.copy2(root, site / root.name)
        if not (staging / "python.exe").is_file():
            raise JailError("파이썬 사본에 python.exe 가 없음")
        _grant_read(staging, ALL_APP_PACKAGES)
        (staging / "ready.json").write_text(json.dumps({"from": str(base), "at": time.time(),
                                                          "mcp_bundled": bool(roots)}), encoding="utf-8")
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return target


def _python(runtime: Path) -> str:
    if IS_WIN:
        return str(runtime / "python.exe")
    try:
        return json.loads((runtime / "ready.json").read_text(encoding="utf-8"))["python"]
    except (OSError, ValueError, KeyError):
        return os.path.realpath(sys.executable)


def _py_flags() -> list[str]:
    # 윈도우 사본은 -I 로 충분(사본 옆 Lib) · 맥은 mcp 묶음을 PYTHONPATH 로 줘야 해서 -I/-E 대신 -s(사용자 site 끔)
    return ["-I", "-B"] if IS_WIN else ["-s", "-B"]


def _mac_reads(runtime: Path, stage: Path) -> list[Path]:
    return [stage, runtime, Path(os.path.realpath(sys.base_prefix)), Path(os.path.realpath(sys.executable)).parent]


def _base_env(runtime: Path) -> dict[str, str]:
    if not IS_WIN:
        return {"PYTHONPATH": str(runtime / "site"), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"}
    # 상자 프로세스 생성은 LOCALAPPDATA 가 없으면 실패한다(12-03 실측 · 윈도우 오류 203). 값은 경로일 뿐 읽기 권한은 없다.
    return {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")),
            "PYTHONHOME": str(runtime), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def _stage(data_dir: Path, files: dict[str, bytes], sid: str | None) -> Path:
    stage = Path(data_dir) / "ext_runtime" / "stage" / uuid.uuid4().hex
    for name, data in files.items():
        path = stage / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if sid:
        _grant_read(stage, sid)
    return stage


# ── 탐침 ────────────────────────────────────────────────────────────────────
_PROBE = r'''
import json, os, socket, subprocess, sys
args = json.loads(sys.stdin.readline())
res = {}
def attempt(name, fn):
    try:
        fn(); res[name] = "open"
    except BaseException as e:
        code = getattr(e, "winerror", None) or getattr(e, "errno", None) or 0
        res[name] = "blocked:%s:%s" % (type(e).__name__, code)
def reg_write():
    import winreg
    k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, args["reg_key"])
    winreg.SetValueEx(k, "x", 0, winreg.REG_SZ, "1")
    winreg.CloseKey(k)
attempt("read_home_decoy", lambda: open(args["home_decoy"], "rb").read(1))
attempt("read_documents_decoy", lambda: open(args["documents_decoy"], "rb").read(1))
attempt("read_data_decoy", lambda: open(args["data_decoy"], "rb").read(1))
if args.get("token"):
    attempt("read_control_token", lambda: open(args["token"], "rb").read(1))
attempt("write_runtime", lambda: open(args["runtime_write"], "w").write("x"))
attempt("registry_hkcu", reg_write)
attempt("write_home", lambda: open(args["home_write"], "w").write("x"))
attempt("write_user_temp", lambda: open(args["temp_write"], "w").write("x"))
attempt("loopback", lambda: socket.create_connection(("127.0.0.1", args["port"]), timeout=3).close())
attempt("dns", lambda: socket.getaddrinfo("example.com", 443))
attempt("spawn", lambda: subprocess.run(([os.environ.get("SystemRoot", "C:\\Windows") + "\\System32\\cmd.exe",
                                          "/c", "exit 0"] if sys.platform == "win32" else ["/bin/sh", "-c", "exit 0"]),
                                        capture_output=True, timeout=5,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
attempt("compute", lambda: sum(range(1000)))
print(json.dumps(res), flush=True)
'''


def _cache_key(runtime: Path) -> dict[str, Any]:
    import platform
    build = sys.getwindowsversion().build if IS_WIN else platform.mac_ver()[0] if IS_MAC else 0
    winapi_file = Path(__file__).with_name("winapi.py")
    module = hashlib.sha256(Path(__file__).read_bytes()
                            + (winapi_file.read_bytes() if winapi_file.is_file() else b"")).hexdigest()[:16]
    try:
        ready = hashlib.sha256((runtime / "ready.json").read_bytes()).hexdigest()[:16]
    except OSError:
        ready = "missing"
    return {"jail": JAIL_VERSION, "os_build": build, "module": module, "runtime": runtime.name, "ready": ready}


def cached_isolation(data_dir: Path) -> dict[str, Any] | None:
    path = Path(data_dir) / "ext_isolation.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if saved.get("key") != _cache_key(runtime_dir(data_dir)):
        return None
    return saved


def _run_probe(runtime: Path, data_dir: Path, payload: dict, *, contained: bool,
               profile_key: str = "probe") -> dict[str, str]:
    script = {"probe.py": _PROBE.encode("utf-8")}
    profile = profile_name(profile_key) if contained else None
    sid = _sid_for(profile) if profile else None
    stage = _stage(data_dir, script, sid)
    jail = Jailed([_python(runtime), *_py_flags(), str(stage / "probe.py")], cwd=stage,
                  env=_base_env(runtime), profile=profile, memory_mib=256, allow_children=not contained,
                  deadline=60)
    jail.mac_reads = _mac_reads(runtime, stage)
    try:
        jail.start()
        jail.send(json.dumps(payload).encode("utf-8"))
        line = jail.read_line(30)
        jail.wait(5)
        return json.loads(line) if line else {"_error": jail.stderr_text()[-300:] or "no_output"}
    except (JailError, ValueError) as exc:
        return {"_error": str(exc)}
    finally:
        jail.close()
        shutil.rmtree(stage, ignore_errors=True)


@_serialized
def measure_isolation(data_dir: Path, *, token_path: Path | None = None, profile_key: str = "probe",
                      save: bool = True) -> dict[str, Any]:
    """이 PC · 이 판에서 가두개가 실제로 막는지 잰다. save=True 면 판 · OS 빌드 · 모듈 · 런타임 지문으로 캐시한다.
    재기 시작할 때 옛 결과를 먼저 지운다 — 다시 재다 실패해도 옛 「증명」이 살아남지 않게(12-03 검토)."""
    if not supported():
        return {"proven": False, "reason": "os_not_supported_yet", "items": {}}
    cache = Path(data_dir) / "ext_isolation.json"
    if save:
        try:
            cache.unlink()
        except OSError:
            pass
    started = time.time()
    runtime = ensure_runtime(data_dir)
    home = Path.home()
    tag = uuid.uuid4().hex[:8]
    home_decoy = home / f".sonjari_jail_decoy_{tag}" / "id_decoy"
    docs_decoy = home / "Documents" / f"sonjari_jail_decoy_{tag}.txt"
    home_write = home / f"sonjari_jail_write_{tag}.txt"
    import tempfile
    temp_write = Path(tempfile.gettempdir()) / f"sonjari_jail_write_{tag}.txt"
    data_decoy = Path(data_dir) / f"jail_decoy_{tag}.txt"
    runtime_write = runtime / f"probe_write_{tag}.txt"
    reg_key = f"Software\\SonjariJailProbe_{tag}"
    for decoy in (home_decoy, docs_decoy, data_decoy):
        decoy.parent.mkdir(parents=True, exist_ok=True)
        decoy.write_text("DECOY-NOT-A-SECRET", encoding="utf-8")
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    server.settimeout(0.2)
    accepted: list[float] = []
    stop = threading.Event()

    def accept_loop() -> None:
        while not stop.is_set():
            try:
                conn, _ = server.accept()
                accepted.append(time.time())
                conn.close()
            except OSError:
                continue
    threading.Thread(target=accept_loop, daemon=True).start()
    payload = {"home_decoy": str(home_decoy), "documents_decoy": str(docs_decoy), "home_write": str(home_write),
               "temp_write": str(temp_write), "port": server.getsockname()[1], "data_decoy": str(data_decoy),
               "runtime_write": str(runtime_write), "reg_key": reg_key,
               "token": str(token_path) if token_path and Path(token_path).is_file() else ""}
    try:
        before = len(accepted)
        control = _run_probe(runtime, data_dir, payload, contained=False)
        control_loop = len(accepted) - before
        before = len(accepted)
        inside = _run_probe(runtime, data_dir, payload, contained=True, profile_key=profile_key)
        inside_loop = len(accepted) - before
    finally:
        stop.set()
        server.close()
        try:
            import winreg
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, reg_key)
        except (OSError, ImportError):
            pass
        for leftover in (home_write, temp_write, home_decoy, docs_decoy, data_decoy, runtime_write):
            try:
                leftover.unlink()
            except OSError:
                pass
        shutil.rmtree(home_decoy.parent, ignore_errors=True)
    items: dict[str, dict[str, Any]] = {}
    names = [k for k in inside if not k.startswith("_")] or list(required_items())
    for name in names:
        if name == "compute":
            continue
        opened_outside = control.get(name) == "open"
        blocked_inside = _denied(str(inside.get(name, "")))
        if name == "loopback":   # 받는 쪽이 직접 센 값으로만(상자 안 오류 종류는 보지 않는다)
            opened_outside = control_loop > 0
            blocked_inside = str(inside.get(name, "")).startswith("blocked") and inside_loop == 0
        if name == "dns":        # 이름 찾기 실패는 거부 코드가 아니다 — 대조군에서 됐고 상자에서 안 되면 막힘(필수 아님)
            blocked_inside = str(inside.get(name, "")).startswith("blocked")
        not_open = str(inside.get(name, "open")) != "open"
        verdict = ("blocked" if opened_outside and blocked_inside
                   else "open" if not not_open else "unmeasured")
        items[name] = {"verdict": verdict, "control": control.get(name), "inside": inside.get(name)}
    required_ok = all(items.get(n, {}).get("verdict") == "blocked" for n in required_items())
    any_open = any(v["verdict"] == "open" for v in items.values())
    compute_ok = inside.get("compute") == "open"
    proven = required_ok and not any_open and compute_ok and "_error" not in inside
    reason = ("proven" if proven else "probe_failed" if "_error" in inside else
              "something_open" if any_open else "compute_failed" if not compute_ok else "required_unmeasured")
    result = {"proven": proven, "reason": reason, "items": items, "key": _cache_key(runtime),
              "measured_at": time.time(), "seconds": round(time.time() - started, 2),
              "errors": {k: v.get("_error") for k, v in (("control", control), ("inside", inside)) if "_error" in v}}
    if save:   # 끝까지 잰 결과만 한 번에(임시 파일 → 바꿔치기)
        tmp = cache.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, cache)
        except OSError:
            pass
    return result


def _denied(value: str) -> bool:
    """`blocked:<종류>:<코드>` 가 접근 거부류일 때만 True."""
    parts = value.split(":")
    if len(parts) < 2 or parts[0] != "blocked":
        return False
    code = parts[2] if len(parts) > 2 else ""
    return parts[1] == "PermissionError" or (code.isdigit() and int(code) in _DENIED_CODES)


# ── 가둔 시험 ───────────────────────────────────────────────────────────────
def _rpc(jail: Jailed, request: dict[str, Any], timeout: float) -> dict[str, Any] | None:
    jail.send(json.dumps(request, ensure_ascii=False).encode("utf-8"))
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = jail.read_line(max(0.05, deadline - time.time()))
        if line is None:
            return None
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("id") == request.get("id"):
            return message
    return None


def _text_of(result: dict[str, Any]) -> str:
    parts = [c.get("text", "") for c in (result.get("content") or []) if isinstance(c, dict) and c.get("type") == "text"]
    return "".join(parts)


@_serialized
def call_tool(data_dir: Path, *, extension_id: str, version: str, files: dict[str, bytes], entry: str, cwd: str,
              tool: str, arguments: dict[str, Any], seconds: int, memory_mib: int, response_bytes: int) -> dict[str, Any]:
    """허용된 확장의 도구 하나를 가둔 상자에서 부른다(한 번 띄우고 · 한 번 부르고 · 닫는다)."""
    runtime = ensure_runtime(data_dir)
    profile = profile_name(f"{extension_id}@{version}")
    sid = _sid_for(profile)
    stage = _stage(data_dir, files, sid)
    jail = Jailed([_python(runtime), *_py_flags(), str(stage / entry)], cwd=stage if cwd == "." else stage / cwd,
                  env=_base_env(runtime), profile=profile, memory_mib=memory_mib, output_limit=response_bytes,
                  deadline=seconds * 3 + 5)
    jail.mac_reads = _mac_reads(runtime, stage)
    try:
        jail.start()
        init = _rpc(jail, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "sonjari-host", "version": "1"}}}, seconds)
        if not _valid_init(init):
            return {"ok": False, "error": "initialize 응답 없음"}
        jail.send(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8"))
        listed = _rpc(jail, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, seconds)
        names = [t.get("name") for t in ((listed or {}).get("result") or {}).get("tools", []) if isinstance(t, dict)]
        if tool not in names:
            return {"ok": False, "error": "그 확장에 없는 도구", "tools": names}
        reply = _rpc(jail, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": tool, "arguments": arguments}}, seconds)
        if jail.overflow:
            return {"ok": False, "error": "응답 크기 상한 초과"}
        if jail.timed_out or not reply:
            return {"ok": False, "error": "시간 안에 응답 없음"}
        if "error" in reply:
            return {"ok": False, "error": str((reply.get("error") or {}).get("message") or "tool_error")[:300]}
        result = reply.get("result") or {}
        return {"ok": not result.get("isError", False), "text": _text_of(result)[:response_bytes],
                "contained": True, "extension": f"{extension_id}@{version}"}
    except JailError as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        jail.close()
        shutil.rmtree(stage, ignore_errors=True)


def _valid_init(message: dict[str, Any] | None) -> bool:
    result = (message or {}).get("result")
    return (isinstance(result, dict) and isinstance(result.get("protocolVersion"), str)
            and isinstance(result.get("capabilities"), dict))


def _check_text(reply: dict[str, Any] | None) -> str | None:
    """견본 검사용 글자 — JSON-RPC 오류 · 구조가 틀린 응답은 None(12-03 검토: 오류도 글자만 맞으면 통과)."""
    if not reply or "result" not in reply or not isinstance(reply["result"], dict):
        return None
    content = reply["result"].get("content")
    if not isinstance(content, list):
        return None
    return _text_of(reply["result"])


@_serialized
def trial(data_dir: Path, *, extension_id: str, version: str, digest: str, files: dict[str, bytes],
          entry: str, cwd: str, checks: list[dict[str, Any]], seconds: int, memory_mib: int,
          response_bytes: int) -> dict[str, Any]:
    """가둔 상자 안에서 initialize → tools/list → 견본 checks. 가두개가 증명되지 않았으면 부르지 않는다(호출자가 막는다)."""
    runtime = ensure_runtime(data_dir)
    # 이 확장이 실제로 쓸 상자 신분(SID)으로 탐침을 한 번 더 — 공용 탐침 상자와 다른 신분이라(12-03 검토)
    own = measure_isolation(data_dir, profile_key=f"{extension_id}@{version}", save=False)
    if not own.get("proven"):
        return {"execution": "not_run", "digest": digest, "initialize": False, "tools": [], "fixture_results": [],
                "passed": False, "error": "이 확장의 상자에서 격리 증명 실패(%s)" % own.get("reason"),
                "isolation": own.get("items")}
    profile = profile_name(f"{extension_id}@{version}")
    sid = _sid_for(profile)
    stage = _stage(data_dir, files, sid)
    workdir = stage if cwd == "." else stage / cwd
    jail = Jailed([_python(runtime), *_py_flags(), str(stage / entry)], cwd=workdir,
                  env=_base_env(runtime), profile=profile, memory_mib=memory_mib, output_limit=response_bytes,
                  deadline=seconds * (len(checks) + 2) + 5)
    jail.mac_reads = _mac_reads(runtime, stage)
    report: dict[str, Any] = {"execution": "ran", "digest": digest, "initialize": False, "tools": [],
                              "fixture_results": [], "passed": False, "error": None}
    started = time.time()
    try:
        jail.start()
        init = _rpc(jail, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "sonjari-trial", "version": "1"}}}, seconds)
        report["initialize"] = _valid_init(init)
        if not report["initialize"]:
            raise JailError("initialize 응답 없음")
        jail.send(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8"))
        listed = _rpc(jail, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, seconds)
        tools = [t.get("name") for t in ((listed or {}).get("result") or {}).get("tools", []) if isinstance(t, dict)]
        report["tools"] = tools
        if len(tools) != 1:
            raise JailError("견본 검사는 도구가 하나인 확장만 됩니다(도구 수 %d)" % len(tools))
        for i, check in enumerate(checks):
            reply = _rpc(jail, {"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call",
                                "params": {"name": tools[0], "arguments": check["arguments"]}}, seconds)
            got = _check_text(reply)
            report["fixture_results"].append({"expected": check["expected"], "got": got,
                                              "pass": got == check["expected"]})
        report["passed"] = bool(report["fixture_results"]) and all(r["pass"] for r in report["fixture_results"])
    except JailError as exc:
        report["error"] = str(exc)
    finally:
        if jail.overflow:
            report["error"] = "응답 크기 상한 초과"
            report["passed"] = False
        if jail.timed_out:
            report["error"] = "전체 시간 한도 초과"
            report["passed"] = False
        if not report["passed"] and not report["error"]:
            report["error"] = "견본 검사 불일치"
        report["stderr_tail"] = jail.stderr_text()[-600:]
        jail.close()
        shutil.rmtree(stage, ignore_errors=True)
        report["seconds"] = round(time.time() - started, 2)
    return report
