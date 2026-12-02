"""스냅샷 안의 라이선스 선언만 읽는다. 패키지 관리자는 호출하지 않는다."""
from __future__ import annotations

import json
import re
import tomllib
from email.parser import BytesHeaderParser
from pathlib import PurePosixPath

from .extension_manifest import ExtensionProblem, _unique

NOTICE_LIMIT = 64 * 1024
_META_LIMIT = 512 * 1024
_HEADERS = re.compile(
    rb"(?im)^[ \t]*(?:(?:#|//|/\*+|\*|;|<!--)[ \t]*)?SPDX-License-Identifier:[ \t]*([^\r\n]*)"
)
_GNU = re.compile(r"(?im)^\s*GNU (AFFERO |LESSER |LIBRARY )?GENERAL PUBLIC LICENSE\s*$")


def notice_name(path):
    name = PurePosixPath(path).name.lower()
    return bool(re.fullmatch(r"(?:licen[sc]e|copying|notice)(?:[._-].+)?", name))


def package_metadata(name, data):
    """반환값은 구성요소의 (이름, 판, 라이선스). 메타 파일이 아니면 None."""
    path = PurePosixPath(name)
    leaf = path.name.casefold()
    if leaf not in ("package.json", "pyproject.toml", "pkg-info") and not (
            leaf == "metadata" and path.parent.name.lower().endswith(".dist-info")):
        return None
    if len(data) > _META_LIMIT:
        raise ExtensionProblem("동봉 패키지 메타데이터가 크기 상한을 넘었습니다.")
    try:
        if leaf == "package.json":
            meta = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
            values = (meta.get("name"), meta.get("version"), meta.get("license"))
        elif leaf == "pyproject.toml":
            meta = tomllib.loads(data.decode("utf-8")).get("project", {})
            values = (meta.get("name"), meta.get("version"), meta.get("license"))
        else:
            meta = BytesHeaderParser().parsebytes(data)
            expressions = meta.get_all("License-Expression") or meta.get_all("License") or []
            if len(expressions) != 1:
                raise ValueError
            values = (meta.get("Name"), meta.get("Version"), expressions[0])
        if not all(isinstance(v, str) and 0 < len(v) <= 256 for v in values):
            raise ValueError
        return values
    except (AttributeError, ValueError, TypeError):
        raise ExtensionProblem("동봉 패키지의 이름·판·라이선스를 확인할 수 없습니다.") from None


def license_texts(name, data):
    """파일 고지와 소스의 SPDX 주석. 하나의 파일에서 다른 라이선스도 함께 찾는다."""
    expressions = set()
    if notice_name(name):
        if len(data) > NOTICE_LIMIT:
            raise ExtensionProblem("라이선스 고지 크기 상한을 넘었습니다.")
        text = data.removeprefix(b"\xef\xbb\xbf").decode("utf-8")
        for match in _GNU.finditer(text):
            family = {None: "GPL", "AFFERO ": "AGPL", "LESSER ": "LGPL", "LIBRARY ": "LGPL"}[
                match.group(1).upper() if match.group(1) else None]
            version = re.search(r"(?im)^\s*version\s+([123](?:\.[01])?)\b", text[match.end():])
            if not version:
                raise ExtensionProblem("GNU 라이선스 고지의 판을 확인할 수 없습니다.")
            number = version[1] if "." in version[1] else version[1] + ".0"
            expressions.add(f"{family}-{number}-only")
        if re.search(r"(?im)^\s*MIT Licen[sc]e\s*$", text) or "Permission is hereby granted, free of charge," in text:
            expressions.add("MIT")
        if re.search(r"(?im)^\s*Apache License\s*$", text) and re.search(r"Version 2\.0", text):
            expressions.add("Apache-2.0")
        for title, license in (("ISC License", "ISC"), ("BSD 3-Clause License", "BSD-3-Clause"),
                               ("BSD 2-Clause License", "BSD-2-Clause")):
            if title.casefold() in text.casefold():
                expressions.add(license)
    for match in _HEADERS.finditer(data):
        if match.end(1) - match.start(1) > 256:
            raise ExtensionProblem("동봉 SPDX 고지가 너무 깁니다.")
        value = match[1].decode("ascii").strip().removesuffix("*/").removesuffix("-->").strip()
        expressions.add(value)
        if len(expressions) > 32:
            raise ExtensionProblem("동봉 SPDX 고지 수가 상한을 넘었습니다.")
    if notice_name(name) and not expressions:
        raise ExtensionProblem("동봉 고지에서 라이선스를 확인할 수 없습니다.")
    return expressions
