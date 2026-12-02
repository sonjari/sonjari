"""정적으로 잠긴 SPDX 선언과 OR 선택의 동봉 고지를 검토한다."""
from __future__ import annotations

import hashlib
import re
from pathlib import PurePosixPath

from .extension_manifest import ExtensionProblem, ExtensionManifest
from .extension_metadata import (
    NOTICE_LIMIT,
    license_texts,
    notice_name,
    package_metadata,
)

_ALLOWED = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "0BSD", "CC0-1.0"}
_LGPL = {f"LGPL-{v}{suffix}" for v in ("2.0", "2.1", "3.0")
         for suffix in ("", "+", "-only", "-or-later")}
_GPL = {f"{family}-{v}{suffix}" for family, versions in
        (("GPL", ("1.0", "2.0", "3.0")), ("AGPL", ("1.0", "3.0")))
        for v in versions for suffix in ("", "+", "-only", "-or-later")}
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*|[()]")
# 채택한 MIT 분기의 저작권 줄 뒤에 오는 표준 허가문 전체 (공백 정규화 후 SHA-256).
_MIT_BODY = "fe2a9817987f862eaced948f0468c7f51d2fedfc48c5c505b246a49a3870e9a5"


def _mit_notice(data: bytes) -> bool:
    text = data.decode("utf-8", errors="replace").strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0] == "MIT License":
        lines.pop(0)
    if not lines or not re.fullmatch(r"Copyright \(c\) [0-9]{4} .+", lines[0]):
        return False
    body = " ".join(" ".join(lines[1:]).split()).encode()
    return hashlib.sha256(body).hexdigest() == _MIT_BODY


def _check_expression(expression, choice, verified):
    """AND가 OR보다 먼저 결합한다. 선택은 모든 필수 항을 만족해야 한다."""
    tokens = _TOKEN.findall(expression)
    if "".join(tokens) != re.sub(r"\s+", "", expression) or not tokens:
        raise ExtensionProblem("해석할 수 없는 SPDX 식")
    has_or = "OR" in tokens
    selected = choice.selected if choice else ""
    if has_or and not (choice and selected == "MIT" and verified):
        raise ExtensionProblem("OR 선택과 지원하는 허용 분기의 고지 증빙 필요")
    if choice and not has_or:
        raise ExtensionProblem("OR가 없는 라이선스 선택")
    pos = 0
    leaves = []

    def atom():
        nonlocal pos
        if pos >= len(tokens):
            raise ExtensionProblem("SPDX 항 누락")
        token = tokens[pos]
        pos += 1
        if token == "(":
            value = alternatives()
            if pos >= len(tokens) or tokens[pos] != ")":
                raise ExtensionProblem("SPDX 괄호 오류")
            pos += 1
            return value
        if token in (")", "AND", "OR"):
            raise ExtensionProblem("SPDX 항 오류")
        if token not in (_ALLOWED | _LGPL | _GPL):
            raise ExtensionProblem("지원하지 않는 SPDX 식별자")
        leaves.append(token)
        return token == selected if has_or else token in _ALLOWED | _LGPL

    def required():
        nonlocal pos
        value = atom()
        while pos < len(tokens) and tokens[pos] == "AND":
            pos += 1
            other = atom()
            value = value and other
        return value

    def alternatives():
        nonlocal pos
        value = required()
        while pos < len(tokens) and tokens[pos] == "OR":
            pos += 1
            other = required()
            value = value or other
        return value

    allowed = alternatives()
    if pos != len(tokens) or not allowed:
        raise ExtensionProblem("금지·불명 라이선스 또는 명시한 선택과 불일치")
    return [selected] if has_or else leaves


def inspect_licenses(m: ExtensionManifest, contents, report: dict) -> None:
    """귀속은 경로·메타에 대해 매번 확인한다. 같은 고지 바이트의 본문 판독만 공유한다."""
    owners = {}
    components = []
    metadata = {}
    metadata_files = set()
    notice_cache = {}
    text_cache = {}

    def collect(dep, parents):
        scope = set(dep.files)
        if not scope <= m.files.keys() or len(scope) != len(dep.files):
            raise ExtensionProblem("의존성 파일 잠금이 없거나 중복됩니다.")
        for name in scope:
            if name in owners and owners[name] != dep:
                raise ExtensionProblem("동봉 파일의 의존성 소유자가 충돌합니다.")
            owners[name] = dep
        chain = (*parents, f"{dep.name}@{dep.version}")
        components.append((dep, chain))
        for child in dep.dependencies:
            collect(child, chain)

    for dep in m.dependencies:
        collect(dep, (m.id,))

    for name in m.files:
        values = package_metadata(name, contents[name])
        if values:
            directory = PurePosixPath(name).parent
            metadata_files.add(name)
            if directory in metadata and metadata[directory] != values:
                raise ExtensionProblem("같은 구성요소의 동봉 메타데이터가 충돌합니다.")
            metadata[directory] = values

    def nearest_component(file):
        return next((p for p in PurePosixPath(file).parents if p in metadata), None)

    # 파일 목록에 타 구성요소의 자료를 끼워 넣어도 그 고지를 빌릴 수 없다.
    component_dirs = {}
    for dep, _ in components:
        dirs = {nearest_component(name) for name in dep.files}
        if len(dirs) == 1 and metadata_files.intersection(dep.files):
            directory = dirs.pop()
            if metadata.get(directory) == (dep.name, dep.version, dep.license):
                component_dirs[id(dep)] = directory

    def evidence(record, component, file=None):
        choice = record.license_choice
        if not choice or choice.notice not in m.files or choice.selected != "MIT":
            return False
        notice = PurePosixPath(choice.notice)
        if notice.name.casefold() not in {"license", "license.txt", "license.md", "copying", "copying.txt"}:
            return False
        if owners.get(choice.notice) != component:
            return False
        if component is None:
            # id/version/LICENSE는 그 판 전체의 직접 고지다. 하위 저작물로 권리를 전파하지 않는다.
            if notice.parent != PurePosixPath("."):
                return False
            if file is not None and (file not in (m.entry, m.skill) or m.license_choice != choice
                                     or m.license != record.license):
                return False
            if notice.parent in metadata and metadata[notice.parent] != (m.id, m.version, record.license):
                return False
        else:
            if component_dirs.get(id(component)) != notice.parent or component.license != record.license:
                return False
            if file and (not PurePosixPath(file).is_relative_to(notice.parent)
                         or nearest_component(file) != notice.parent):
                return False
        data = contents[choice.notice]
        if len(data) > NOTICE_LIMIT:
            raise ExtensionProblem("라이선스 고지 크기 상한을 넘었습니다.")
        digest = m.files[choice.notice].sha256
        if digest not in notice_cache:
            notice_cache[digest] = _mit_notice(data)
        return notice_cache[digest]

    def review(source, record, component, role, file=None, observed=None):
        expression = record.license if observed is None else observed
        choice = record.license_choice
        quotes = report["author_quotes"]["licenses"]
        index = len(quotes)
        quotes.append({"source": source, "expression": expression, "declared": record.license,
                       "selected": choice.selected if choice else None,
                       "notice": choice.notice if choice else None})
        # 판정 문구에는 파서가 아는 표준 식별자만 표시한다.
        known = sorted(set(_TOKEN.findall(expression)) & (_GPL | _LGPL))
        label = (" (" + ", ".join(known) + ")") if known else ""
        try:
            if observed is not None and observed != record.license:
                raise ExtensionProblem("동봉 라이선스 메타데이터와 잠금 선언이 충돌합니다.")
            active = _check_expression(expression, choice, evidence(record, component, file))
        except ExtensionProblem as exc:
            level = "blocked"
            report["errors"].append(f"{role}{label} — {exc}")
        else:
            level = "warning" if any(token in _LGPL for token in active) else "allowed"
            if level == "warning":
                report["warnings"].append(f"{role}{label} — LGPL 정책 결정 대기")
        report["license_findings"].append({"quote_index": index, "status": level})

    for dep, chain in components:
        role = "의존성(leaf)" if len(chain) == 2 else "전이 의존성(parent → leaf)"
        review(" → ".join(chain), dep, dep, role)
    review(m.id, m, None, "패키지")
    for name, pin in sorted(m.files.items()):
        component = owners.get(name)
        review(name, pin, component, "동봉 파일", name)
        path = PurePosixPath(name)
        package_dir = nearest_component(name)
        values = metadata.get(package_dir)
        key = (pin.sha256, notice_name(name))
        if key not in text_cache:
            text_cache[key] = license_texts(name, contents[name])
        signals = set(text_cache[key])
        if name in metadata_files:
            expression = values[2]
            signals.add(expression)
            if component:
                if (component.name, component.version, component.license) != values:
                    raise ExtensionProblem("동봉 구성요소의 이름·판·라이선스가 의존성 잠금과 다릅니다.")
            elif "node_modules" in path.parts:
                report["errors"].append("동봉 Node 구성요소의 의존성 잠금이 없습니다.")
            elif package_dir == PurePosixPath(".") and (m.id, m.version, m.license) != values:
                raise ExtensionProblem("최상위 패키지 메타데이터가 manifest와 다릅니다.")
        for expression in sorted(signals):
            if expression != pin.license:
                review(name, pin, component, "동봉 고지", name, observed=expression)
            if notice_name(name) and (component is not None or path.parent == PurePosixPath(".")):
                owner = component or m
                choice = owner.license_choice
                if expression != owner.license and not (
                        choice and choice.notice == name and choice.selected == expression):
                    review(name, owner, component, "구성요소 고지", name, observed=expression)
