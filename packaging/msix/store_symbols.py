"""Match Store symbols to the packaged image and archive the private PDB locally."""

import argparse
import hashlib
import math
import re
import shutil
import struct
import tempfile
import zipfile
from pathlib import Path, PureWindowsPath

_MSF7 = b"Microsoft C/C++ MSF 7.00\r\n\x1aDS\0\0\0"
# In binary records a drive and separator alone can be an integer ending before a NUL.
_PDB_PATH = re.compile(
    rb"(?i)(?<![a-z0-9])(?:[de]:[\\/]+|[a-z]:[\\/]+(?:users|robometafit)[\\/]+)"
    rb"(?=[^\\/\x00-\x1f])"
)


def image_symbols(image: Path) -> tuple[bytes, int, str]:
    data = image.read_bytes()
    pe, = struct.unpack_from("<I", data, 60)
    if data[:2] != b"MZ" or data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Invalid PE image")
    sections, = struct.unpack_from("<H", data, pe + 6)
    header_size, = struct.unpack_from("<H", data, pe + 20)
    optional = pe + 24
    magic, = struct.unpack_from("<H", data, optional)
    if magic not in (0x10B, 0x20B):
        raise ValueError("Invalid PE optional header")
    directories = optional + (112 if magic == 0x20B else 96)
    debug_rva, debug_size = struct.unpack_from("<II", data, directories + 6 * 8)
    if debug_rva and debug_size >= 28:
        for section in range(optional + header_size, optional + header_size + sections * 40, 40):
            _, rva, file_size, raw = struct.unpack_from("<IIII", data, section + 8)
            if rva <= debug_rva and debug_rva + debug_size <= rva + file_size:
                start = raw + debug_rva - rva
                for entry in range(start, start + debug_size - 27, 28):
                    kind, size, _, offset = struct.unpack_from("<IIII", data, entry + 12)
                    record = data[offset:offset + size]
                    if kind == 2 and record.startswith(b"RSDS") and len(record) > 24:
                        guid, age = struct.unpack_from("<16sI", record, 4)
                        name = record[24:].partition(b"\0")[0].decode("utf-8")
                        if name != PureWindowsPath(name).name or not name.lower().endswith(".pdb"):
                            raise ValueError("PE contains a non-portable PDB path")
                        return guid, age, name
    raise ValueError("PE has no RSDS PDB signature")


def _pdb_streams(data: bytes | bytearray) -> tuple[int, int, list[tuple[int, tuple[int, ...]]]]:
    if not data.startswith(_MSF7):
        raise ValueError("Invalid MSF 7 PDB")
    page_size, fpm, blocks, directory_size, _, block_map = struct.unpack_from("<6I", data, 32)
    if page_size not in (512, 1024, 2048, 4096, 8192, 16384, 32768) or len(data) != blocks * page_size or fpm not in (1, 2):
        raise ValueError("Invalid PDB page information")
    pages = math.ceil(directory_size / page_size)
    if not 0 < pages <= page_size // 4 or block_map >= blocks:
        raise ValueError("Invalid PDB directory page map")
    indices = struct.unpack_from(f"<{pages}I", data, block_map * page_size)
    if any(page >= blocks for page in indices):
        raise ValueError("Invalid PDB directory page")
    directory = b"".join(data[page * page_size:(page + 1) * page_size] for page in indices)[:directory_size]
    count, = struct.unpack_from("<I", directory)
    sizes = struct.unpack_from(f"<{count}I", directory, 4)
    streams = []
    offset = (count + 1) * 4
    for size in sizes:
        size = 0 if size == 0xFFFFFFFF else size
        pages = math.ceil(size / page_size)
        ids = struct.unpack_from(f"<{pages}I", directory, offset)
        if any(page >= blocks for page in ids):
            raise ValueError("Invalid PDB stream page")
        streams.append((size, ids))
        offset += pages * 4
    return page_size, fpm, streams


def _pdb_signature(data: bytes) -> tuple[bytes, int]:
    page_size, _, streams = _pdb_streams(data)
    if len(streams) < 2 or streams[1][0] < 28:
        raise ValueError("PDB info stream missing")
    age, guid = struct.unpack_from("<I16s", data, streams[1][1][0] * page_size + 8)
    return guid, age


def pdb_signature(pdb: Path) -> tuple[bytes, int]:
    return _pdb_signature(pdb.read_bytes())


def _public_pdb_without_paths(public: Path) -> bytes:
    data = bytearray(public.read_bytes())
    page_size, fpm, streams = _pdb_streams(data)
    if len(streams) < 4:
        raise ValueError("PDB debug information stream missing")
    size, pages = streams[3]
    dbi = bytearray().join(data[page * page_size:(page + 1) * page_size] for page in pages)[:size]
    signature, version = struct.unpack_from("<iI", dbi)
    flags, = struct.unpack_from("<H", dbi, 56)
    module_size, = struct.unpack_from("<I", dbi, 24)
    end = 64 + module_size
    if signature != -1 or version != 19990903 or not flags & 2 or end > len(dbi):
        raise ValueError("PDB is not a supported stripped PDB")
    offset = 64
    # DBI module entries end in two NUL-terminated strings. Keep their lengths
    # and the symbol records intact so module indices and addresses still match.
    while offset < end:
        offset += 64
        for _ in range(2):
            stop = dbi.index(0, offset, end)
            name = dbi[offset:stop]
            hit = _PDB_PATH.search(name)
            if hit:
                last_separator = max(name.rfind(b"\\"), name.rfind(b"/")) + 1
                start = offset + hit.start()
                dbi[start:offset + last_separator] = b"_" * (last_separator - hit.start())
            offset = stop + 1
        offset = (offset + 3) & ~3
    if offset != end:
        raise ValueError("Invalid PDB module records")
    for offset, page in enumerate(pages):
        chunk = dbi[offset * page_size:(offset + 1) * page_size]
        data[page * page_size:page * page_size + len(chunk)] = chunk

    # The linker leaves stale data in free pages and at the ends of streams.
    for page in range(len(data) // page_size):
        fpm_page, bit_byte = divmod(page // 8, page_size)
        if data[(fpm + fpm_page * page_size) * page_size + bit_byte] & (1 << (page % 8)):
            data[page * page_size:(page + 1) * page_size] = bytes(page_size)
    for size, pages in streams:
        if pages and (used := size % page_size):
            start = pages[-1] * page_size + used
            data[start:start + page_size - used] = bytes(page_size - used)
    if _PDB_PATH.search(data):
        raise ValueError("Public PDB still contains a build path")
    return bytes(data)


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def _zip_files(target: Path, files: dict[str, Path | bytes], *, compression: int) -> None:
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".partial", delete=False) as stream:
        partial = Path(stream.name)
    try:
        with zipfile.ZipFile(partial, "w", compression=compression) as bundle:
            for name, path in files.items():
                if isinstance(path, bytes):
                    bundle.writestr(name, path)
                else:
                    bundle.write(path, arcname=name)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def make_store_upload(package: Path, exe: Path, private: Path, public: Path, archive: Path, version: str) -> Path:
    guid, age, symbol_name = image_symbols(exe)
    if pdb_signature(private) != (guid, age) or pdb_signature(public) != (guid, age):
        raise ValueError("Private or public PDB signature does not match the PE image")
    public_symbols = _public_pdb_without_paths(public)
    if _pdb_signature(public_symbols) != (guid, age):
        raise ValueError("Sanitized public PDB signature changed")
    with zipfile.ZipFile(package) as bundle, bundle.open(exe.name) as packaged_image:
        if hashlib.file_digest(packaged_image, "sha256").digest() != _digest(exe):
            raise ValueError("Packaged PE image does not match the verified build")

    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", version):
        raise ValueError("Invalid Store package version")
    saved = archive / version / f"{guid.hex()}-{age}"
    saved.mkdir(parents=True, exist_ok=True)
    for name, path in {exe.name: exe, symbol_name: private}.items():
        destination = saved / name
        if destination.exists():
            if _digest(destination) != _digest(path):
                raise ValueError("Local symbol archive has different bytes for this build")
        else:
            with tempfile.NamedTemporaryFile(dir=saved, suffix=".partial", delete=False) as stream:
                partial = Path(stream.name)
            try:
                shutil.copyfile(path, partial)
                if _digest(partial) != _digest(path):
                    raise ValueError("Local symbol archive copy did not verify")
                partial.replace(destination)
            finally:
                partial.unlink(missing_ok=True)

    symbols = package.with_suffix(".appxsym")
    upload = package.with_suffix(".msixupload")
    _zip_files(symbols, {symbol_name: public_symbols}, compression=zipfile.ZIP_DEFLATED)
    _zip_files(upload, {package.name: package, symbols.name: symbols}, compression=zipfile.ZIP_STORED)
    return upload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("exe", type=Path)
    parser.add_argument("public_pdb", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("version")
    args = parser.parse_args()
    try:
        private_pdb = args.exe.with_name(image_symbols(args.exe)[2])
        upload = make_store_upload(args.package, args.exe, private_pdb, args.public_pdb, args.archive, args.version)
    except (OSError, ValueError, KeyError, struct.error, zipfile.BadZipFile) as error:
        parser.exit(1, f"Store symbols: {error}\n")
    print(f"Store upload ready: {upload}")
