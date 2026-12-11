import runpy
import struct
import zipfile
from pathlib import Path

import pytest


SYMBOLS = Path(__file__).resolve().parents[1] / "packaging/msix/store_symbols.py"
GUID = bytes(range(16))


def sample_binary(path, guid=GUID):
    data = bytearray(1024)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 64)
    data[64:68] = b"PE\0\0"
    struct.pack_into("<HH", data, 68, 0x8664, 1)
    struct.pack_into("<H", data, 84, 240)
    struct.pack_into("<H", data, 88, 0x20B)
    struct.pack_into("<II", data, 88 + 112 + 6 * 8, 4096, 28)
    struct.pack_into("<IIII", data, 88 + 240 + 8, 512, 4096, 512, 512)
    record = b"RSDS" + guid + struct.pack("<I", 1) + b"product.pdb\0"
    struct.pack_into("<IIIII", data, 512 + 8, 0, 2, len(record), 4096 + 32, 544)
    data[544:544 + len(record)] = record
    path.write_bytes(data)


def sample_pdb(path, guid=GUID, *, module_path=b""):
    data = bytearray(9 * 512)
    magic = b"Microsoft C/C++ MSF 7.00\r\n\x1aDS\0\0\0"
    data[:len(magic)] = magic
    struct.pack_into("<IIIIII", data, 32, 512, 1, 9, 28, 0, 3)
    data[512] = 0x80  # A linker scratch page marked free.
    struct.pack_into("<I", data, 1536, 4)
    module = bytes(64) + module_path + b"\0module.obj\0"
    module = module.ljust((len(module) + 3) & ~3, b"\0")
    struct.pack_into("<7I", data, 2048, 4, 0xFFFFFFFF, 28, 0xFFFFFFFF, 64 + len(module), 5, 6)
    struct.pack_into("<III16s", data, 2560, 20000404, 0, 1, guid)
    struct.pack_into("<iII", data, 3072, -1, 19990903, 1)
    struct.pack_into("<I", data, 3072 + 24, len(module))
    struct.pack_into("<H", data, 3072 + 56, 2)
    data[3136:3136 + len(module)] = module
    if module_path:
        data[3584:3584 + len(module_path)] = module_path
    path.write_bytes(data)


def test_upload_has_public_pdb_and_archives_matching_private_pdb(tmp_path):
    make = runpy.run_path(str(SYMBOLS))["make_store_upload"]
    exe, private, public = (tmp_path / n for n in ("product.exe", "product.pdb", "public.pdb"))
    sample_binary(exe)
    sample_pdb(private)
    local_path = rb"C:\Users\example\build\module.obj"
    sample_pdb(public, module_path=local_path)
    package = tmp_path / "product.msix"
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.write(exe, exe.name)
    archive = tmp_path / "archive"
    upload = make(package, exe, private, public, archive, "0.4.76.0")
    with zipfile.ZipFile(upload) as bundle:
        assert bundle.namelist() == ["product.msix", "product.appxsym"]
        assert bundle.read("product.msix") == package.read_bytes()
    with zipfile.ZipFile(upload.with_suffix(".appxsym")) as symbols:
        assert symbols.namelist() == ["product.pdb"]
        uploaded = symbols.read("product.pdb")
        assert local_path not in uploaded
        assert b"module.obj" in uploaded
        extracted = tmp_path / "extracted.pdb"
        extracted.write_bytes(uploaded)
        assert runpy.run_path(str(SYMBOLS))["pdb_signature"](extracted) == (GUID, 1)
    assert [p.read_bytes() for p in archive.rglob("product.pdb")] == [private.read_bytes()]


def test_upload_rejects_symbols_from_another_link(tmp_path):
    make = runpy.run_path(str(SYMBOLS))["make_store_upload"]
    exe, private, public = (tmp_path / n for n in ("product.exe", "product.pdb", "public.pdb"))
    sample_binary(exe)
    sample_pdb(private)
    sample_pdb(public, b"\xaa" * 16)
    package = tmp_path / "product.msix"
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.write(exe, exe.name)
    with pytest.raises(ValueError, match="PDB"):
        make(package, exe, private, public, tmp_path / "archive", "0.4.76.0")
    assert not list(tmp_path.glob("*.msixupload"))
