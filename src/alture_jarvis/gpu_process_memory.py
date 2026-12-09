"""한 프로그램이 그래픽카드 **전용** 메모리를 지금 얼마나 쥐고 있나 (윈도우 · 2026-12-07).

## 왜

윈도우(WDDM)는 카드가 모자라면 오류 없이 프로그램 메모리 일부를 시스템 메모리로 민다(`gpu_pressure` 머리말).
`nvidia-smi` 의 카드 전체 사용량은 그대로 「가득」이라 밀린 것을 못 본다. 프로그램별 성능 카운터
`\\GPU Process Memory(pid_N_*)\\Dedicated Usage` 는 밀리면 줄어든다.

12-07 실측(3090 · Qwen4 엔진): 혼자일 때 엔진 전용 23,102MB. 다른 프로그램이 3GB 를 잡자 20,734MB 로 줄었고
(2.4GB 밀림) 2.5만 토큰 읽기가 초당 2,237 → 629 · 942 로 떨어졌다. 놓으니 다시 2,237.
그날 05:37 맥 첫 부르기 68초(초당 372)도 같은 카드에 블렌더가 떠 있던 때다.

윈도우가 아니거나 못 읽으면 None(모른다). 모르는 것을 0 으로 읽지 않는다.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

_PDH_FMT_LARGE = 0x00000400
_PDH_MORE_DATA = 0x800007D2


class _Value(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("largeValue", ctypes.c_longlong)]


class _Item(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _Value)]


def dedicated_mib(pid: int) -> int | None:
    """그 프로그램이 쥔 카드 전용 메모리(MiB, 카드가 여럿이면 합). 못 읽으면 None."""
    # 재기는 곁일이다 — 무엇이 와도(가짜 pid · 카운터 없음) 엔진 기동을 막지 않고 「모른다」로 돌린다.
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if sys.platform != "win32" or pid <= 0:
        return None
    try:
        pdh = ctypes.WinDLL("pdh")
    except OSError:
        return None
    query = wintypes.HANDLE()
    counter = wintypes.HANDLE()
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
        return None
    try:
        path = f"\\GPU Process Memory(pid_{pid}_*)\\Dedicated Usage"
        if pdh.PdhAddEnglishCounterW(query, ctypes.c_wchar_p(path), None, ctypes.byref(counter)):
            return None
        if pdh.PdhCollectQueryData(query):
            return None
        size = wintypes.DWORD(0)
        count = wintypes.DWORD(0)
        # 반환값은 부호 있는 int 로 온다 — 0x800007D2 와 견주려면 32비트로 편다.
        status = pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), None)
        if (status & 0xFFFFFFFF) != _PDH_MORE_DATA or not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), buffer):
            return None
        items = ctypes.cast(buffer, ctypes.POINTER(_Item))
        total = sum(max(0, items[i].FmtValue.largeValue) for i in range(count.value) if items[i].FmtValue.CStatus == 0)
        return int(total // (1024 * 1024))
    except Exception:  # noqa: BLE001 — 재기 실패는 「모른다」
        return None
    finally:
        pdh.PdhCloseQuery(query)


#: 처음 잰 몫보다 이만큼(MiB) 넘게 줄면 「밀렸다」고 본다. 잡음(KV 확보 · 해제)은 몇십 MB 라 넉넉히 둔다.
PUSHED_MIN_MIB = 512


def pushed_mib(baseline: int | None, now: int | None) -> int:
    """기준보다 밀려난 양(MiB). 모르면 0 — 「밀렸다」는 확인된 것만 말한다."""
    if not baseline or now is None:
        return 0
    gap = int(baseline) - int(now)
    return gap if gap >= PUSHED_MIN_MIB else 0
