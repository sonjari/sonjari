# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Versioned character workspace. Publish a run only after its files are complete."""
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import count
from pathlib import Path


def inside(root, name):
    root = Path(root).resolve(strict=True)
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError("캐릭터 폴더 밖 경로")
    return path


@contextmanager
def _locked(root):
    # Kernel-owned lock releases on process exit. Keep the inode stable across writers.
    with inside(root, ".char.lock").open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def write_json(path, data):
    path = Path(path)
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        with tmp.open("w", encoding="utf8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(root):
    return json.loads(inside(root, "char.json").read_text("utf8"))


def from_folder(root, images, *, chain=None):
    labels = {}
    for label, name in images.items():
        image = inside(root, name)
        if not image.is_file():
            raise FileNotFoundError(image)
        labels[label] = image.relative_to(Path(root).resolve()).as_posix()
    data = {"images": labels, "chain": dict(chain or {}), "runs": {}, "touches": []}
    with _locked(root):
        path = inside(root, "char.json")
        if path.exists():
            raise FileExistsError(path)
        write_json(path, data)
    return data


def new_slot(root, name):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError("판 이름 오류")
    for version in count(1):
        slot = Path(root) / f"{name}_v{version}"
        try:
            slot.mkdir()
        except FileExistsError:
            continue
        return slot


def record(root, slot, values, *, who=None, why=None, chain=None, images=None, drop_images=()):
    with _locked(root):
        data = read(root)
        if slot in data["runs"]:
            raise FileExistsError(slot)
        data["runs"][slot] = values
        data["chain"].update(chain or {})
        for key in drop_images:
            data["images"].pop(key, None)
        for key,name in (images or {}).items():
            if not inside(root,name).is_file():
                raise FileNotFoundError(name)
            data["images"][key]=name
        if who or why:
            if not (who and why):
                raise ValueError("선택 기록에 who와 why가 필요하다")
            data["touches"].append({"who": who, "what": slot, "why": why,
                                    "at": datetime.now(timezone.utc).isoformat()})
        write_json(inside(root, "char.json"), data)
