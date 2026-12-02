"""sonjari-ext.json v1의 닫힌 스키마. 서버 명세는 호스트 런타임 식별자와 상대 엔트리다."""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Collection
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .brand import (
    LEGACY_MCP_ALIAS,
    LEGACY_MCP_SERVER_NAMES,
    LEGACY_NAMES,
    MCP_ALIAS,
    MCP_SERVER_NAME,
)

MANIFEST = "sonjari-ext.json"
# 정적 카탈로그. 사용자 팩 레지스트리나 사용자 설정을 열지 않는다.
_BUILTINS = {"animator", "game", "gen3d", "genimage", "gensong", "genvideo", "video"}
_RESERVED = _BUILTINS | {
    MCP_SERVER_NAME, *LEGACY_MCP_SERVER_NAMES, *(name.lower() for name in LEGACY_NAMES),
    *(Path(alias).stem.lower() for alias in (MCP_ALIAS, LEGACY_MCP_ALIAS)),
}

_NUMBER = r"(0|[1-9][0-9]*)"
_PRE = r"(0|[1-9][0-9]*|[0-9]*[a-zA-Z-][0-9a-zA-Z-]*)"
_VERSION = rf"^{_NUMBER}\.{_NUMBER}\.{_NUMBER}(-{_PRE}(\.{_PRE})*)?(\+[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)*)?$"
Version = Annotated[str, StringConstraints(pattern=_VERSION, max_length=100)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Runtime = Literal["python", "node"]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LicenseChoice(_Record):
    selected: Text
    notice: Text


class _Licensed(_Record):
    license: Text
    license_choice: LicenseChoice | None = None


class FilePin(_Licensed):
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Dependency(_Licensed):
    name: Identifier
    version: Version
    files: list[Text] = Field(min_length=1)
    dependencies: list[Dependency]


class Server(_Record):
    executable: Runtime
    argv: list[Text] = Field(min_length=1, max_length=1)
    cwd: Text


class Permissions(_Record):
    read: list[Text] = Field(default_factory=list)
    write: list[Text] = Field(default_factory=list)
    network: list[Text] = Field(default_factory=list)
    exec: list[Text] = Field(default_factory=list)


class Limits(_Record):
    seconds: int = Field(default=10, ge=1, le=10)
    memory_mib: int = Field(default=256, ge=1, le=256)
    response_bytes: int = Field(default=1048576, ge=1, le=1048576)


class Check(_Record):
    arguments: dict[str, str | int | bool | None]
    expected: str


class ExtensionManifest(_Licensed):
    schema_version: int = Field(ge=1, le=1)
    id: Identifier
    version: Version
    name: Text
    summary: Text
    runtime: Runtime
    entry: Text
    skill: Text = "SKILL.md"
    server: Server
    permissions: Permissions
    limits: Limits = Field(default_factory=Limits)
    files: dict[Text, FilePin] = Field(min_length=1, max_length=256)
    dependencies: list[Dependency]
    checks: list[Check] = Field(min_length=2)


class ExtensionProblem(ValueError):
    """A fixed validation reason suitable for displaying in the preview."""


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ExtensionProblem("manifest에 중복 JSON 키가 있습니다.")
        result[key] = value
    return result


def relative_path(name: str, *, locked: Collection[str] | None = None) -> str:
    parts = name.split("/")
    if (len(name) > 256 or len(parts) > 24 or
            any(not part or part in (".", "..") or part.endswith((".", " "))
                or not part.isprintable() or part != unicodedata.normalize("NFKC", part)
                or re.search(r'[\\:*?"<>|~]', part) or PureWindowsPath(part).is_reserved()
                for part in parts)):
        raise ExtensionProblem("안전한 패키지 상대경로가 필요합니다.")
    if locked is not None and name not in locked:
        if any(key.casefold() == name.casefold() for key in locked):
            raise ExtensionProblem("경로의 대소문자가 잠금과 다릅니다.")
        raise ExtensionProblem("잠긴 파일 경로가 필요합니다.")
    return name


def decode_manifest(raw: bytes) -> dict:
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ExtensionProblem("manifest 형식 오류입니다.")
    return data


def parse_manifest(raw: bytes, root: Path) -> ExtensionManifest:
    return validate_manifest(decode_manifest(raw), root)


def validate_manifest(data: dict, root: Path) -> ExtensionManifest:
    try:
        m = ExtensionManifest.model_validate(data)
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_url=False)[0]
        if first["loc"] == ("id",):
            raise ExtensionProblem("ID 형식 오류입니다.") from None
        raise ExtensionProblem("manifest 형식 오류입니다.") from None
    if m.id in _RESERVED or m.id.startswith(MCP_SERVER_NAME + "-"):
        raise ExtensionProblem("공식·예약 ID입니다.")
    if (m.id, m.version) != (root.parent.name, root.name):
        raise ExtensionProblem("폴더의 ID와 판이 manifest와 다릅니다.")
    if not all(s.isprintable() and s.strip() for s in (m.name, m.summary)):
        raise ExtensionProblem("표시 문구는 한 줄 평문이어야 합니다.")

    names = set(m.files)
    for name in names:
        relative_path(name)
    if MANIFEST.casefold() in {name.casefold() for name in names}:
        raise ExtensionProblem("manifest 자체는 파일 잠금에서 제외합니다.")
    if m.entry not in names or m.skill not in names or m.skill.split("/")[-1] != "SKILL.md":
        raise ExtensionProblem("엔트리와 SKILL.md를 정확한 이름으로 잠가야 합니다.")
    suffixes = (".py",) if m.runtime == "python" else (".js", ".mjs", ".cjs")
    if not m.entry.endswith(suffixes) or m.server.executable != m.runtime:
        raise ExtensionProblem("선언한 런타임과 엔트리가 다릅니다.")
    arg = relative_path(m.server.argv[0])
    cwd = m.server.cwd
    target = arg if cwd == "." else f"{relative_path(cwd)}/{arg}"
    if arg.startswith("-") or target != m.entry:
        raise ExtensionProblem("서버 argv는 cwd 기준으로 잠긴 엔트리 하나를 가리켜야 합니다.")
    return m
