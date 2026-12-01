"""Bounded local ZIP input. Members are never extracted to the filesystem."""
from __future__ import annotations

import json
import os
import stat
import struct
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

BLOCK = 64 * 1024
MAX_ARCHIVE = 128 << 20
MAX_UNPACKED = 256 << 20
MAX_MEMBERS = 4096
MAX_DIRECTORY = 1 << 20
MAX_RATIO = 200
MAX_JSON_DEPTH = 64
MAX_RECORD = 4 << 20
ARCHIVE_SUFFIXES = {".zip", ".7z", ".rar", ".gz", ".tgz", ".tar", ".xz", ".bz2", ".zst", ".jar",
                    ".docx", ".xlsx", ".pptx", ".hwpx", ".odt", ".epub", ".npz"}
ARCHIVE_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"7z\xbc\xaf\x27\x1c",
                 b"Rar!\x1a\x07", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd")


def unsafe():
    return ValueError("unsafe_archive")


@contextmanager
def directory(stream):
    """Limit the allocation made by ZipFile before it parses the central directory."""
    try:
        stream.seek(0, os.SEEK_END)
        if stream.tell() > MAX_ARCHIVE:
            raise unsafe()
        # ZipFile uses this same EOCD reader, including its ZIP64 interpretation.
        end = zipfile._EndRecData(stream)
        if not end:
            raise ValueError("unsupported_format")
        if (end[zipfile._ECD_DISK_NUMBER] or end[zipfile._ECD_DISK_START] or
                end[zipfile._ECD_ENTRIES_TOTAL] > MAX_MEMBERS or end[zipfile._ECD_SIZE] > MAX_DIRECTORY):
            raise unsafe()
        with zipfile.ZipFile(stream) as archive:
            if len(archive.infolist()) > MAX_MEMBERS:
                raise unsafe()
            yield archive
    except (zipfile.BadZipFile, NotImplementedError, EOFError, struct.error, zlib.error, UnicodeError) as exc:
        raise unsafe() from exc


def validated_members(archive):
    seen = set()
    total = 0
    for info in archive.infolist():
        if not info.filename:
            raise unsafe()
        name = info.orig_filename.removesuffix("/") if info.is_dir() else info.orig_filename
        parts = name.split("/")
        normalized = unicodedata.normalize("NFC", name).casefold()
        mode = stat.S_IFMT(info.external_attr >> 16)
        if (len(parts) > 32 or "\\" in name or ":" in name or "\x00" in name or
                any(p in {"", ".", ".."} or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
                    for p in parts) or normalized in seen or
                mode not in {0, stat.S_IFDIR, stat.S_IFREG} or (info.external_attr & 0x400) or
                info.flag_bits & 1 or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED} or
                Path(name).suffix.lower() in ARCHIVE_SUFFIXES or
                info.file_size > MAX_RATIO * max(1, info.compress_size)):
            raise unsafe()
        seen.add(normalized)
        total += info.file_size
        if total > MAX_UNPACKED:
            raise unsafe()
    return archive.infolist()


def chunks(member):
    """Bound streamed bytes and inspect content signatures, including renamed members."""
    data = member.read(BLOCK)
    if data.startswith(ARCHIVE_MAGIC) or data[257:262] == b"ustar":
        raise unsafe()
    count = 0
    while data:
        count += len(data)
        if count > MAX_UNPACKED:
            raise unsafe()
        yield data
        data = member.read(BLOCK)


def objects(blocks):
    """Frame one object at a time from a UTF-8 JSON array, even across chunk boundaries."""
    phase = "array"
    depth = 0
    string = escaped = False
    record = bytearray()
    for block in blocks:
        for byte in block:
            if depth:
                record.append(byte)
                if len(record) > MAX_RECORD:
                    raise unsafe()
                if escaped:
                    escaped = False
                elif string and byte == 92:
                    escaped = True
                elif byte == 34:
                    string = not string
                elif not string:
                    if byte in b"{[":
                        depth += 1
                        if depth > MAX_JSON_DEPTH:
                            raise unsafe()
                    elif byte in b"}]":
                        depth -= 1
                        if not depth:
                            try:
                                item = json.loads(record.decode("utf-8"))
                            except (UnicodeError, ValueError, RecursionError) as exc:
                                raise ValueError("unsupported_format") from exc
                            record.clear()
                            phase = "separator"
                            yield item
            elif byte in b" \t\r\n":
                continue
            elif phase == "array" and byte == 91:
                phase = "first"
            elif phase in {"first", "item"} and byte == 123:
                record.append(byte)
                depth = 1
            elif phase in {"first", "separator"} and byte == 93:
                phase = "done"
            elif phase == "separator" and byte == 44:
                phase = "item"
            else:
                raise ValueError("unsupported_format")
    if phase != "done" or depth:
        raise ValueError("unsupported_format")

