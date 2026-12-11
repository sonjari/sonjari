"""Find explicit first-read candidates without waiting for the persistent index."""
from __future__ import annotations

import ast
import os
import re
import stat
import time
from pathlib import Path, PureWindowsPath

from .code_index import CODE_EXTENSIONS, SKIP_DIRS, SENSITIVE_NAMES, CodeIndex

TARGET_CARD_HEAD = "[먼저 읽을 코드 후보]"
_EXT = "|".join(re.escape(ext[1:]) for ext in CODE_EXTENSIONS)
_PATH = re.compile(
    rf"""`([^`\n]+?\.(?:{_EXT}))`|(?<![\w.:/@\\-])((?:[\w./:@\\-]+)\.(?:{_EXT}))(?=$|[^A-Za-z0-9_./\\-]|\.(?:\s|$))""",
    re.IGNORECASE,
)
_SYMBOL = re.compile(r"`([A-Za-z_]\w*)`|\b([A-Za-z_]\w*)\s*(?:\(\)|\s+(?:함수|메서드|클래스))")
_BROAD = re.compile(r"(?:저장소|프로젝트|코드베이스|모든\s*파일)\s*(?:의\s*)?(?:전체|전반|구조)|"
                    r"전체\s*(?:저장소|프로젝트|구조|호출)|모든\s*(?:사용처|호출부)|영향\s*범위|"
                    r"\b(?:repo(?:sitory)?[- ]wide|all (?:callers|references|usages)|entire (?:project|repository))\b", re.I)
_SKIP = {name.casefold() for name in SKIP_DIRS}


def _visible(parts: tuple[str, ...], patterns: list[str]) -> bool:
    for i, part in enumerate(parts):
        if (not part.isprintable() or part.startswith(".") or part.casefold() in _SKIP or SENSITIVE_NAMES.search(part)
                or CodeIndex._ignored("/".join(parts[:i + 1]), patterns)):
            return False
    return True


def _redirected(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _regular(path: Path) -> bool:
    info = path.lstat()
    return not _redirected(info) and stat.S_ISREG(info.st_mode) and info.st_size <= 2 * 1024 * 1024


def first_read_card(root: Path, query: str, *, budget: float = 0.4) -> str:
    """Exact paths use stat. Basenames and Python definitions require an unambiguous bounded scan."""
    if not query or len(query) > 12_000 or _BROAD.search(query):
        return ""
    names = list(dict.fromkeys(a or b for a, b in _PATH.findall(query)))
    symbols = list(dict.fromkeys(a or b for a, b in _SYMBOL.findall(query)))
    if len(names) > 4 or (not names and len(symbols) != 1):
        return ""
    until = time.monotonic() + budget
    try:
        ignore = root / ".gitignore"
        if ignore.is_symlink():
            return ""
        patterns = CodeIndex._gitignore_patterns(root)
        checked: dict[str, str] = {}
        bare: set[str] = set()
        for name in names:
            raw = name.replace("\\", "/")
            rel = PureWindowsPath(raw)
            if rel.anchor or ":" in raw or ".." in rel.parts or not _visible(rel.parts, patterns):
                return ""
            if "/" in raw:
                path = root.joinpath(*rel.parts)
                if path.resolve(strict=True) != path or not _regular(path):
                    return ""
                checked[name] = path.relative_to(root).as_posix()
            else:
                bare.add(raw)
        if bare or not names:
            symbol = symbols[0] if not names else ""
            needle = re.compile(rb"(?m)^\s*(?:async\s+def|def|class)\s+" + re.escape(symbol.encode()) + rb"\b")
            def fail(error: OSError) -> None:
                raise error
            for directory, dirs, files in os.walk(root, onerror=fail):
                folder = Path(directory)
                prefix = folder.relative_to(root).parts
                if time.monotonic() >= until:
                    return ""
                allowed = []
                for n in dirs:
                    if time.monotonic() >= until:
                        return ""
                    if _visible((*prefix, n), patterns) and not _redirected((folder / n).lstat()):
                        allowed.append(n)
                dirs[:] = allowed
                for name in files:
                    if time.monotonic() >= until:
                        return ""
                    if name not in bare and not (symbol and name.lower().endswith(".py")):
                        continue
                    path = folder / name
                    if not _visible((*prefix, name), patterns) or not _regular(path):
                        continue
                    location = path.relative_to(root).as_posix()
                    if symbol:
                        data = path.read_bytes()
                        if not needle.search(data):
                            continue
                        try:
                            tree = ast.parse(data)
                        except (SyntaxError, ValueError):
                            continue
                        lines = [node.lineno for node in ast.walk(tree)
                                 if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                                 and node.name == symbol]
                        if not lines:
                            continue
                        if len(lines) != 1:
                            return ""
                        location += f":{lines[0]}"
                    key = symbol or name
                    if key in checked:
                        return ""
                    checked[key] = location
            if bare - checked.keys() or time.monotonic() >= until:
                return ""
        if checked:
            return "\n".join([TARGET_CARD_HEAD, *(f"  {value}" for value in checked.values()),
                              "이 후보를 먼저 열어 확인하고, 관련 파일은 필요할 때 검색하라."])
    except (OSError, RuntimeError, ValueError):
        pass
    return ""
