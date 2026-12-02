"""로컬 확장 폴더의 정적 미리보기와 파일 잠금 초안."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from .extension_license import inspect_licenses
from .extension_manifest import ExtensionProblem, MANIFEST, decode_manifest, parse_manifest, relative_path, validate_manifest

if os.name == "nt":
    import ctypes
    import msvcrt

    from . import extension_streams
    from .winapi import kernel32

_MANIFEST_LIMIT = 256 * 1024
_FILE_LIMIT = 8 * 1024 * 1024
_TOTAL_LIMIT = 32 * 1024 * 1024
_MAX_ENTRIES = 512


@dataclass(frozen=True, slots=True)
class _Snapshot:
    files: Mapping[str, bytes]
    digest: str

    @classmethod
    def capture(cls, raw, contents, pins):
        files = {MANIFEST: raw, **contents}
        hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
        if any(hashes[name] != pin.sha256 for name, pin in pins.items()):
            raise ExtensionProblem("파일 지문이 잠금과 다릅니다.")
        inventory = json.dumps(sorted(hashes.items()), ensure_ascii=True, separators=(",", ":"))
        return cls(MappingProxyType(files), hashlib.sha256(inventory.encode("ascii")).hexdigest())


class _Preview(dict):
    # JSON에는 공개 보고서만 들어간다. 후속 로컬 소비자는 이 객체의 같은 바이트만 받는다.
    snapshot: _Snapshot | None = None


def _metadata(path: Path, *, directory=False):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ExtensionProblem("심볼릭 링크·정션·재분석 지점은 검사할 수 없습니다.")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ExtensionProblem("폴더를 선택해야 합니다.")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ExtensionProblem("공유 하드링크·특수 파일은 검사할 수 없습니다.")
    return info


def _local_root(folder) -> Path:
    root = Path(folder)
    if (not root.is_absolute() or root.anchor.startswith(("\\\\", "//"))
            or ".." in root.parts or any("~" in part for part in root.parts)):
        raise ExtensionProblem("로컬 폴더의 원래 절대경로가 필요합니다.")
    if os.name == "nt" and kernel32.GetDriveTypeW(root.anchor) not in (2, 3, 6):
        raise ExtensionProblem("로컬 드라이브의 폴더가 필요합니다.")
    for parent in reversed((root, *root.parents)):
        _metadata(parent, directory=True)
    if os.name == "nt":
        physical = root.resolve(strict=True)
        if physical.parts[1:] != root.parts[1:]:
            raise ExtensionProblem("폴더 이름의 대소문자 또는 짧은 별칭이 다릅니다.")
        return physical
    return root


@contextmanager
def _open_checked(path):
    # 최종 파일을 열기 직전 부모 폴더가 링크로 바뀌어도 외부 바이트를 읽지 않는다.
    if os.name == "nt":
        with path.open("rb") as handle:
            final = ctypes.create_unicode_buffer(32768)
            length = kernel32.GetFinalPathNameByHandleW(msvcrt.get_osfhandle(handle.fileno()), final, len(final), 0)
            if not 0 < length < len(final) or final.value.removeprefix("\\\\?\\") != str(path):
                raise ExtensionProblem("열린 파일의 실제 경로가 다릅니다.")
            yield handle
    else:
        with ExitStack() as stack:
            parent = None
            for part in path.parts[:-1]:
                parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                stack.callback(os.close, parent)
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as handle:
                yield handle


def _read(path, info, limit):
    if info.st_size > limit:
        raise ExtensionProblem("정적 검사 바이트 상한을 넘었습니다.")
    with _open_checked(path) as handle:
        opened = os.fstat(handle.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise ExtensionProblem("검사 중 파일이 바뀌었습니다.")
        if os.name == "nt":
            extension_streams.check_file(handle)
        data = handle.read(limit + 1)
        after = os.fstat(handle.fileno())
    if (len(data) != info.st_size or after.st_mtime_ns != info.st_mtime_ns
            or not os.path.samestat(after, _metadata(path))):
        raise ExtensionProblem("검사 중 파일이 바뀌었습니다.")
    return data


def _locked_contents(root, m):
    declared = set(m.files) | {MANIFEST}
    allowed_dirs = {parent.as_posix() for name in declared for parent in Path(name).parents}
    contents = {}
    total = 0
    entries = 0

    def walk(folder, prefix):
        nonlocal total, entries
        if os.name == "nt":
            extension_streams.check_directory(folder)
        seen = set()
        with os.scandir(folder) as children:
            for child in children:
                entries += 1
                if entries > _MAX_ENTRIES:
                    raise ExtensionProblem("정적 검사 파일 수 상한을 넘었습니다.")
                name = relative_path(prefix + child.name)
                key = child.name.casefold()
                if key in seen:
                    raise ExtensionProblem("대소문자가 충돌하는 파일입니다.")
                seen.add(key)
                path = folder / child.name
                if name in allowed_dirs:
                    before = _metadata(path, directory=True)
                    walk(path, name + "/")
                    if not os.path.samestat(before, _metadata(path, directory=True)):
                        raise ExtensionProblem("검사 중 폴더가 바뀌었습니다.")
                elif name in declared:
                    info = _metadata(path)
                    if name != MANIFEST:
                        data = _read(path, info, min(_FILE_LIMIT, _TOTAL_LIMIT - total))
                        contents[name] = data
                        total += len(data)
                else:
                    raise ExtensionProblem("잠금에 없는 파일·폴더가 있습니다.")
    walk(root, "")
    if contents.keys() != m.files.keys():
        raise ExtensionProblem("잠긴 파일이 없거나 이름의 대소문자가 다릅니다.")
    return contents


def _manifest_bytes(root: Path) -> bytes:
    path = root / MANIFEST
    return _read(path, _metadata(path), _MANIFEST_LIMIT)


def draft_manifest(folder: Path) -> dict:
    """작성자가 선언한 파일별 라이선스는 보존하고 현재 바이트의 지문만 채워 반환한다."""
    root = _local_root(folder)
    draft = decode_manifest(_manifest_bytes(root))
    pins = draft.get("files")
    if not isinstance(pins, dict) or not pins:
        raise ExtensionProblem("files에 파일별 상대경로와 라이선스를 먼저 선언하세요.")
    for pin in pins.values():
        if not isinstance(pin, dict) or not pin.get("license"):
            raise ExtensionProblem("files에 각 파일의 라이선스를 선언하세요.")
        pin["sha256"] = "0" * 64
    manifest = validate_manifest(draft, root)
    for name, data in _locked_contents(root, manifest).items():
        pins[name]["sha256"] = hashlib.sha256(data).hexdigest()
    return draft


def inspect_extension(folder: Path) -> _Preview:
    """JSON 호환 보고서를 반환한다. 성공 시 report.snapshot.files가 검사한 원본 바이트다."""
    report = _Preview({
        "status": "blocked", "execution": "not_run", "fixture_results": "not_run",
        "model_result": "not_run", "isolation": "unverified", "effective_permissions": [],
        "permission_lines": [], "package_digest": None, "file_hashes": {}, "license_findings": [],
        "warnings": [], "errors": [], "author_quotes": {},
    })
    try:
        root = _local_root(folder)
        raw = _manifest_bytes(root)
        m = parse_manifest(raw, root)
        report["author_quotes"] = {"name": m.name, "summary": m.summary,
                                   "permissions": m.permissions.model_dump(), "licenses": []}
        report.update(id=m.id, version=m.version, server=m.server.model_dump(),
                      skill=m.skill, limits=m.limits.model_dump())
        p = m.permissions
        for label, values in (("읽기", p.read), ("쓰기", p.write), ("망 목적지", p.network),
                              ("추가 실행", p.exec)):
            if any(not v.isprintable() for v in values):
                raise ExtensionProblem("요청 권한은 한 줄 평문이어야 합니다.")
            report["permission_lines"].append(f"{label} 요청 · {len(values)}건 / 실제 부여 없음")
        report["permission_lines"].append(f"요청 시간 상한 · {m.limits.seconds}초 / 실행 전")
        if p.write or p.network or p.exec:
            raise ExtensionProblem("이 판은 쓰기·망·추가 실행 권한 요청을 차단합니다.")
        for name in p.read:
            relative_path(name, locked=m.files)

        contents = _locked_contents(root, m)
        snapshot = _Snapshot.capture(raw, contents, m.files)
        report["file_hashes"] = {name: m.files[name].sha256 for name in sorted(contents)}
        report["package_digest"] = snapshot.digest
        inspect_licenses(m, snapshot.files, report)
        if not report["errors"]:
            report.snapshot = snapshot
            report["status"] = "preview"
    except OSError:
        report["errors"].append("선택한 폴더 또는 잠긴 파일을 읽을 수 없습니다.")
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        report["errors"].append("선언 문서의 인코딩이나 구문을 읽을 수 없습니다.")
    except ExtensionProblem as exc:
        report["errors"].append(str(exc))
    except ValueError:
        report["errors"].append("manifest_validation_failed")
    return report
