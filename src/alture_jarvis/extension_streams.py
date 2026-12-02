"""Windows 파일 핸들에서 기본 데이터 스트림 이외의 스트림을 거절한다."""
import ctypes
import msvcrt
import struct
from ctypes import wintypes

from .extension_manifest import ExtensionProblem
from .winapi import kernel32

_DEFAULT_STREAM = "::$DATA".encode("utf-16le")


def _check_streams(handle):
    size = 4096
    while size <= 1024 * 1024:
        buffer = ctypes.create_string_buffer(size)
        if kernel32.GetFileInformationByHandleEx(handle, 7, buffer, size):  # FileStreamInfo
            break
        error = ctypes.get_last_error()
        if error == 38:  # ERROR_HANDLE_EOF: 디렉터리에 데이터 스트림이 없음
            return
        if error not in (122, 234):  # 크기 부족 이외의 오류는 닫힌 쪽으로 처리한다.
            # exFAT 등에서 FileStreamInfo 자체가 없다. 같은 핸들의 볼륨 능력으로 확인한다.
            flags = wintypes.DWORD()
            if (error in (1, 50, 87)
                    and kernel32.GetVolumeInformationByHandleW(handle, None, 0, None, None, ctypes.byref(flags), None, 0)
                    and not flags.value & 0x40000):  # FILE_NAMED_STREAMS
                return
            raise ExtensionProblem("파일 스트림 목록을 확인할 수 없습니다.")
        size *= 2
    else:
        raise ExtensionProblem("파일 스트림 목록이 너무 큽니다.")

    offset = 0
    while offset + 24 <= size:
        step, length = struct.unpack_from("<II", buffer, offset)
        start = offset + 24  # FILE_STREAM_INFO.StreamName
        if length != len(_DEFAULT_STREAM) or buffer[start:start + length] != _DEFAULT_STREAM:
            raise ExtensionProblem("이름 있는 파일 스트림은 허용하지 않습니다.")
        if step == 0:
            return
        if step < 24 + length:
            break
        offset += step
    raise ExtensionProblem("파일 스트림 목록이 손상되었습니다.")


def check_file(file):
    _check_streams(msvcrt.get_osfhandle(file.fileno()))


def check_directory(path):
    # FILE_READ_ATTRIBUTES, 공유 R/W/D, OPEN_EXISTING, BACKUP_SEMANTICS | OPEN_REPARSE_POINT
    handle = kernel32.CreateFileW(str(path), 0x80, 7, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ExtensionProblem("폴더 스트림을 확인할 수 없습니다.")
    try:
        _check_streams(handle)
    finally:
        kernel32.CloseHandle(handle)
