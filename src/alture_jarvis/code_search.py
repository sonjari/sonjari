"""허용한 파일만 고른 뒤 검색한다. 외부 검색기가 낸 후보는 원래 줄 판정으로 확인한다."""
from __future__ import annotations

import json
from itertools import islice
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from .code_index import CODE_EXTENSIONS


def linked(info):
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def allowed_files(root, excluded_dirs, sensitive, suffixes, max_bytes):
    single = root.is_file()
    walk = [(root.parent, [], [root.name])] if single else os.walk(root)
    for current, dirs, names in walk:
        folder = Path(current)
        keep = []
        for name in dirs:
            item = folder / name
            if name.startswith(".") or name.lower() in excluded_dirs or sensitive(item):
                continue
            try:
                if not linked(item.lstat()):
                    keep.append(name)
            except OSError:
                continue
        dirs[:] = keep
        for name in names:
            item = folder / name
            if (suffixes and item.suffix.lower() not in suffixes) or sensitive(item):
                continue
            try:
                info = item.lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and not linked(info) and info.st_size <= max_bytes:
                yield item


def decode_edit_text(raw):
    # BOM이 없으면 되쓸 때도 붙이지 않는다.
    encodings = ("utf-8-sig", "cp949", "euc-kr") if raw.startswith(b"\xef\xbb\xbf") else ("utf-8", "cp949", "euc-kr")
    for encoding in encodings:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise UnicodeError("text_encoding_not_supported")


def search_text(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # CP949의 뒤 바이트일 수 없는 공백에서 나눈다. 한 줄에 두 인코딩이 섞여도 각 어절을 보존한다.
        pieces = []
        for word in re.split(rb"(\s+)", raw):
            try:
                pieces.append(decode_edit_text(word)[0])
            except UnicodeError:
                # 둘 다 깨지면 덜 깨지는 쪽을 쓴다 — 한글 UTF-8 뒤에 깨진 바이트 하나가 붙은 어절을 CP949 로 통째 풀면
                #   앞의 한글까지 사라졌다(11-30 검토 #7).
                guesses = [word.decode(enc, errors="replace") for enc in ("utf-8", "cp949")]
                pieces.append(min(guesses, key=lambda s: s.count("\ufffd")))
        return "".join(pieces)


def _project_top(folder):
    # 하위 폴더(src)를 검색해도 저장소 안의 실행 파일은 믿지 않는다(11-30 검토 #1). .git 이 있는 가장 가까운 위를 쓴다.
    folder = Path(folder).resolve()
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists():
            return candidate
    return folder


def executable(name, workspace=None):
    # 현재 폴더나 상대 PATH의 동명 파일을 편집 중 자동 실행하지 않는다.
    top = _project_top(workspace) if workspace else None
    for directory in os.get_exec_path():
        if not os.path.isabs(directory):
            continue
        found = shutil.which(str(Path(directory) / (name + ".exe" if os.name == "nt" else name)))
        if not found and os.name == "nt" and name == "ast-grep":
            found = shutil.which(str(Path(directory) / "node_modules" / "@ast-grep" / "cli" / "ast-grep.exe"))
        if found and Path(found).suffix.lower() not in {".cmd", ".bat"}:
            if not top or not Path(found).resolve().is_relative_to(top):
                return found
    return None


def batches(paths):
    batch, length = [], 0
    for path in paths:
        size = 2 * len(str(path)) + 4
        if length + size > 24000 and batch:
            yield batch
            batch, length = [], 0
        batch.append(path)
        length += size
    if batch:
        yield batch


def rg_candidates(paths, pattern, flags, root, broken=None):
    # 정규식의 의미는 파이썬이 정한다. 확실한 리터럴만 바이트로 미리 거른다.
    if broken or len(paths) < 12 or flags or not re.fullmatch(r"[\w -]{1,256}", pattern):
        return paths
    rg = executable("rg", root)
    if not rg:
        return paths
    # 혼합 인코딩 구절은 통째로 어느 한 인코딩에도 없다. 필요한 한 조각만 먼저 찾는다.
    piece = pattern if pattern.isascii() else max(re.findall(r"[a-zA-Z0-9_]+", pattern),
                                                  key=len, default=next(c for c in pattern if not c.isascii()))
    forms = {piece.encode("utf-8")}
    try:
        forms.add(piece.encode("cp949"))
    except UnicodeEncodeError:
        pass
    expr = "|".join("".join(fr"\x{b:02x}" for b in value) for value in forms)
    matches = set()
    try:
        for batch in batches(path.relative_to(root) for path in paths):
            result = subprocess.run([rg, "-l0", "-a", "--max-depth", "0", "--no-config", "--no-ignore", "--encoding", "none",
                                     "--no-unicode", "-e", expr, "--", *("./" + path.as_posix() for path in batch)],
                                    cwd=root, capture_output=True, timeout=5,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode not in (0, 1):
                if broken is not None:
                    broken.append(True)
                return paths
            matches.update(root / os.fsdecode(p) for p in result.stdout.split(b"\0") if p)
    except (OSError, subprocess.TimeoutExpired):
        # 한 번 멈추거나 깨진 rg 를 묶음마다 다시 부르면 기다림만 쌓인다(11-30 검토 #5: 32 × 5초).
        if broken is not None:
            broken.append(True)
        return paths
    return [path for path in paths if path in matches]


def text_hits(allowed, needle, pattern, flags, root, maximum, context, file_limit):
    hits = []
    scanned = visited = 0
    broken = []
    while visited < file_limit:
        # 흔한 무늬는 첫 파일만으로 상한에 닿는다. 이때는 외부 프로세스도 뒷 파일 순회도 필요 없다.
        size = 1 if visited == 0 else 128
        paths = list(islice(allowed, min(size, file_limit - visited)))
        if not paths:
            return hits, scanned, False
        visited += len(paths)
        candidates = rg_candidates(paths, pattern, flags, root, broken)
        scanned += len(paths) - len(candidates)
        for item in candidates:
            try:
                lines = search_text(item.read_bytes()).splitlines()
            except OSError:
                continue
            scanned += 1
            for index, line in enumerate(lines):
                if needle.search(line):
                    low, high = max(0, index - context), index + context + 1
                    hits.append({"path": str(item), "line": index + 1, "text": line[:400],
                                 "context": [s[:400] for s in lines[low:high]] if context else []})
                    if len(hits) >= maximum:
                        return hits, scanned, True
    return hits, scanned, next(allowed, None) is not None


def structural_hits(paths, language, pattern, maximum, context, root):
    from .code_syntax import GRAMMAR_LANGUAGES

    if language not in GRAMMAR_LANGUAGES | {"python"}:
        raise ValueError("ast_language_required")
    binary = executable("ast-grep", root)
    if not binary:
        raise ValueError("ast_grep_unavailable — ast 없이 글자 패턴으로 찾으세요.")
    hits = []
    scanned = 0
    deadline = time.monotonic() + 8
    with tempfile.TemporaryDirectory() as clean:
        # 빈 목록에서도 패턴 오류와 0건을 구별한다. 작업 폴더의 사용자 정의 파서를 로드하지 않는다.
        for path in [None, *(p for p in paths if CODE_EXTENSIONS.get(p.suffix.lower()) == language)]:
            if time.monotonic() >= deadline:
                return hits, scanned, True
            try:
                text = search_text(path.read_bytes()) if path else ""
                scanned += path is not None
                result = subprocess.run([binary, "run", "--stdin", "--json=compact", "--lang", language,
                                         "--pattern", pattern], cwd=clean, input=text.encode(), capture_output=True,
                                        timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if result.returncode == 1 and not result.stderr.strip():
                    continue
                if result.returncode != 0:
                    raise ValueError("ast_search_failed: " + result.stderr.decode("utf-8", "replace")[:300])
                rows = json.loads(result.stdout)
                if path is None:
                    continue
                lines = text.splitlines()
                for row in rows:
                    start = row["range"]["start"]["line"]
                    hits.append({"path": str(path), "line": start + 1, "text": row["text"][:400],
                                 "context": [s[:400] for s in lines[max(0, start-context):start+context+1]] if context else []})
                    if len(hits) == maximum:
                        return hits, scanned, True
            except (OSError, subprocess.TimeoutExpired, KeyError, IndexError, json.JSONDecodeError) as exc:
                raise ValueError("ast_search_unavailable — ast 없이 글자 패턴으로 찾으세요.") from exc
    return hits, scanned, False
