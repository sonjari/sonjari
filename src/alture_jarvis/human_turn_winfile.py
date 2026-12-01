"""Handle-relative staging, rename and cleanup on Windows (no pathname reopening)."""
import ctypes as ct
import msvcrt
import os
import struct
from contextlib import contextmanager
from ctypes import wintypes as w

from .winapi import kernel32, ntdll


class UnicodeString(ct.Structure):
    _fields_ = [("length", w.USHORT), ("maximum", w.USHORT), ("data", w.LPWSTR)]


class ObjectAttributes(ct.Structure):
    _fields_ = [("length", w.ULONG), ("root", w.HANDLE), ("name", ct.POINTER(UnicodeString)),
                ("attributes", w.ULONG), ("security", w.LPVOID), ("qos", w.LPVOID)]


class RenameInfo(ct.Structure):
    _fields_ = [("flags", w.DWORD), ("root", w.HANDLE), ("size", w.DWORD), ("name", w.WCHAR * 1)]


def entries(root):
    # FILE_FULL_DIR_INFO ends in a counted UTF-16 name, at offset 68.
    buffer = ct.create_string_buffer(65536)
    while kernel32.GetFileInformationByHandleEx(root, 14, buffer, len(buffer)):
        offset = 0
        while True:
            delta, = struct.unpack_from("<I", buffer, offset)
            length, = struct.unpack_from("<I", buffer, offset + 60)
            start = offset + 68
            if length % 2 or start + length > len(buffer):
                raise OSError("invalid_directory_entry")
            name = buffer[start:start + length].decode("utf-16-le", errors="surrogatepass")
            if name not in {".", ".."}:
                yield name
            if not delta:
                break
            offset += delta
    error = ct.get_last_error()
    if error != 18:  # ERROR_NO_MORE_FILES
        raise ct.WinError(error)


def relative_fd(root, name, *, create=False, attributes_only=False):
    buf = ct.create_unicode_buffer(name)
    size = len(name.encode("utf-16-le"))
    string = UnicodeString(size, size + 2, ct.cast(buf, w.LPWSTR))
    obj = ObjectAttributes(ct.sizeof(ObjectAttributes), root, ct.pointer(string), 0x40, None, None)
    handle = w.HANDLE()
    iosb = (ct.c_size_t * 2)()
    # SYNCHRONIZE + read attributes. Staging additionally needs WRITE + DELETE.
    access = 0x00100080 | (0x40010000 if create else 0x80000000)
    if attributes_only:
        access = 0x00100080
    result = ntdll.NtCreateFile(ct.byref(handle), access, ct.byref(obj), iosb, None, 0x80, 7 if attributes_only else 1,
                                2 if create else 1, 0x00200060, None, 0)
    if result < 0:
        raise ct.WinError(ntdll.RtlNtStatusToDosError(result))
    try:
        return msvcrt.open_osfhandle(handle.value, os.O_BINARY | (os.O_WRONLY if create else os.O_RDONLY))
    except BaseException:
        kernel32.CloseHandle(handle.value)
        raise


def set_info(handle, kind, buffer):
    if not kernel32.SetFileInformationByHandle(handle, kind, ct.byref(buffer), ct.sizeof(buffer)):
        raise ct.WinError(ct.get_last_error())


class Stage:
    def __init__(self, root, fd):
        self.root = root
        self.handle = msvcrt.get_osfhandle(fd)
        self.published = False

    def rename(self, name):
        raw = name.encode("utf-16-le")
        buf = ct.create_string_buffer(RenameInfo.name.offset + len(raw) + 2)
        info = RenameInfo.from_buffer(buf)
        info.root = self.root
        info.size = len(raw)
        ct.memmove(ct.addressof(buf) + RenameInfo.name.offset, raw, len(raw))
        iosb = (ct.c_size_t * 2)()
        result = ntdll.NtSetInformationFile(self.handle, iosb, buf, ct.sizeof(buf), 10)  # FileRenameInformation
        if result < 0:
            raise ct.WinError(ntdll.RtlNtStatusToDosError(result))

    def discard(self):
        set_info(self.handle, 4, ct.c_ubyte(1))


@contextmanager
def staging(root, name):
    fd = relative_fd(root, name, create=True)
    try:
        stage = Stage(root, fd)
        try:
            with os.fdopen(os.dup(fd), "w", encoding="utf-8", newline="\n") as writer:
                yield stage, writer
        finally:
            if not stage.published:
                stage.discard()
    finally:
        os.close(fd)
