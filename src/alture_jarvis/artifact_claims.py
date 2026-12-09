"""답에 적힌 산출물 경로가 실제로 있나 — 없는 경로를 「만들었다」고 말하지 않게 (2026-11-17 맥 새 계정 시험).

## 무슨 일이 있었나

「방금 정리한 걸 한글(hwp) 파일로도 만들어 줘」 — 길은 맞게 갔다(router=artifact). 4B 가 도구를 0걸음 쓰고 글로 답했고,
되밀기 한 번에도 또 글로 답했다. 계획은 「실제 산출물 파일 만들기 · 못 함 · 열 수 있는 산출물 없음」을 **알았는데**
답 뒤 검사 묶음이 `"" if not steps` 로 통째로 건너뛰어져, 「한글(hwp) 파일로 정리했습니다 · 저장 경로
`/Users/sonjari/Documents/Sonjari/경제_기사_3개.hwp`」가 그대로 나갔다. 그 계정 이름은 `sonjaritest` — 있을 수 없는 경로였다.

## 규칙(결정론 · 말투를 보지 않는다)

답에서 **확장자 있는 절대 경로**(맥 `/Users/…` 등 · `~/…` · 윈도우 `C:\\…`)를 뽑아, 이 판에서 쓴 파일이거나 디스크에 실제로
있으면 통과. 아니면 「없는 경로」다. 없는 경로가 있는 줄은 지우고 맨 위에 한 줄을 붙인다 — 쓰기가 한 번도 성공하지 않았으면
「파일을 만들지 못했습니다」, 아니면 「없는 경로를 지웠습니다」. 웹 주소 · 상대 경로 · 확장자 없는 폴더는 건드리지 않는다.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable

# 산출물로 나올 만한 확장자만 본다 — `.com` · `.kr` 같은 주소 끝, `.app` 같은 앱 묶음은 대상이 아니다.
_OUTPUT_EXTS = {
    "docx", "doc", "hwp", "hwpx", "xlsx", "xls", "csv", "pptx", "ppt", "pdf", "md", "txt", "html", "json",
    "png", "jpg", "jpeg", "gif", "webp", "svg", "mp4", "mov", "mp3", "wav", "zip",
    "py", "js", "ts", "tsx", "rs", "java", "c", "cpp", "go", "sh", "ps1",
    "glb", "stl", "3mf", "obj", "fbx", "blend",
}

_POSIX_ROOTS = r"(?:~|/(?:Users|Volumes|home|tmp|private|var|opt|mnt|srv))"
_PATH_CHARS = r"[^\s`'\"<>|*?()\[\]{}，。、]"
# 확장자는 영문 · 숫자만 — 「…/a.hwp에 저장」처럼 한글 조사가 바로 붙어도 `a.hwp` 까지만 잡는다. 욕심껏 길게(폴더 이름의 점은 건너뜀).
_POSIX = re.compile(rf"(?<![\w:/.]){_POSIX_ROOTS}/{_PATH_CHARS}+\.([A-Za-z0-9]{{1,5}})(?![A-Za-z0-9.])")
_WINDOWS = re.compile(rf"(?<![\w])[A-Za-z]:\\{_PATH_CHARS}+\.([A-Za-z0-9]{{1,5}})(?![A-Za-z0-9.])")
_TICKED = re.compile(r"`([^`\n]+)`")
_WHOLE_TICKED = re.compile(rf"(?:{_POSIX_ROOTS}/|[A-Za-z]:\\)[^`\n<>|*?\"]+\.[A-Za-z0-9]{{1,5}}")

# 파일을 실제로 쓰는 도구(성공한 것만 센다). 셸은 무엇을 썼는지 모르므로 디스크 확인에 맡긴다.
_WRITE_TOOLS = {
    "local_write_file", "local_write_document", "local_apply_edit", "local_write_sheet", "local_write_slides",
    "local_save_image", "local_copy_file", "local_move_file", "sandbox_write_file", "gen_3d", "genvideo_render",
}


def _claims(answer: str) -> list[str]:
    """답에서 산출물 경로처럼 보이는 것들(나온 순서 · 겹침 없이)."""
    found: list[str] = []
    candidates: list[str] = []
    for match in _TICKED.finditer(answer):
        inner = match.group(1).strip()
        # `…/Application Support/…/a.docx` 처럼 띄어쓰기가 든 경로는 따옴표 안 통째로가 경로다.
        if _WHOLE_TICKED.fullmatch(inner) and inner.rsplit(".", 1)[-1].lower() in _OUTPUT_EXTS and inner not in found:
            found.append(inner)
            continue
        candidates.append(inner)
    candidates.append(answer)
    for text in candidates:
        for pattern in (_POSIX, _WINDOWS):
            for match in pattern.finditer(text):
                path = match.group(0).rstrip(".,;:)」』")
                ext = path.rsplit(".", 1)[-1].lower()
                # `C:\Users\...\report.txt` 같은 예시 경로(줄임표)는 주장이 아니다.
                if "..." in path or "…" in path:
                    continue
                if ext in _OUTPUT_EXTS and path not in found:
                    found.append(path)
    return found


# 완료 문장과 경로 표가 서로 다른 줄에 있을 수 있다. 조회·설명·예정만 있는 답은 그대로 둔다.
_CREATED = re.compile(
    r"(?:생성|저장|제작|작성|렌더링|내보내기|편집)\s*(?:이?\s*완료|했|되었|됐|해\s*두었|하였)"
    r"|(?:완료했|모두\s*완료|만들었|만들어\s*(?:뒀|두었|냈|드렸)|그렸|그려\s*드렸|완성했|구웠|저장된 파일|만든 파일|생성된 파일)"
    r"|\b(?:created|generated|saved|rendered|exported|produced|made|done|finished generating)\b", re.I,
)
_NOT_CREATED = re.compile(r"\b(?:not|never|cannot be|couldn't be|could not be|will be|can be)\s+(?:yet\s+|been\s+)?$", re.I)
# ★ 12-08 PC 판 3b3088e5: 「16GB / Qwen3.8」이 경로 `/ Qwen3.8` 로 잡혀 「영수증 없는 파일」 헛경고가 두 번 붙었다.
#   맨 앞 `/` 바로 뒤가 빈칸이면 경로가 아니고, 확장자에는 글자가 하나는 있어야 한다(`mp3` 는 되고 `.8` 은 판 번호다).
_PATH_START = r"(?:[A-Za-z]:[\\/]|\\\\[^\\\s]+\\|~/|\.{1,2}[\\/]|/(?![/\s]))"
_RELATIVE = r"(?:[\w.-]+[\\/])+"
#   확장자는 글자로 시작한다(`~2.3K` · `5.4B` 의 「3K」 「4B」는 숫자 단위다 — 12-08 a820601e). 숫자로 시작하는 진짜 확장자만 따로.
_EXT = r"\.(?:3mf|7z|3gp|[a-zA-Z][a-zA-Z0-9]{0,11})"
_QUOTED_LOCAL = re.compile(rf"""(?P<q>[`"'])(?P<path>(?:{_PATH_START}|{_RELATIVE})[^\n`"']+{_EXT})(?P=q)""")
_BARE_LOCAL = re.compile(
    rf"(?<![\w:/\\])(?P<path>(?:{_PATH_START}|{_RELATIVE})[^\n`\"'<>|*?]*?{_EXT})"
    r"(?=$|[^\w.]|[가-힣]|\.(?=\s|$))"
)
_SOURCE_LABEL = re.compile(r"(?:참조(?:\s*그림)?|입력(?:\s*파일)?|원본|reference(?: image)?|input|source)\s*[:：]\s*$", re.I)


def _creation_paths(answer: str) -> list[str]:
    candidates = []
    for line in answer.splitlines():
        line = re.sub(r"https?://[^\s`<>]+", " ", line)
        def take(match):
            if not _SOURCE_LABEL.search(line[:match.start()]):
                candidates.append(match["path"].strip())
            return " " * len(match[0])
        line = _QUOTED_LOCAL.sub(take, line)
        _BARE_LOCAL.sub(take, line)
    return list(dict.fromkeys(candidates))


def file_exists(path: str) -> bool:
    try:
        return Path(path).expanduser().is_file()
    except (OSError, ValueError, RuntimeError):
        return False


def creation_shortfall(lang: str) -> str:
    return "I could not produce all the requested files." if lang == "en" else "요청하신 파일을 모두 만들지 못했습니다."


_RENAMED = re.compile(r"^(?P<stem>.+) \(\d+\)(?P<ext>\.[A-Za-z0-9]{1,12})$")


def _work_roots(steps: list[dict[str, Any]], produced: set[str]) -> list[str]:
    """상대 경로를 맞춰 볼 이 판의 작업 폴더들 — 만든 파일의 폴더와 성공한 걸음이 넘긴 절대 경로(폴더면 그대로, 파일이면 그 폴더)."""
    roots: list[str] = [os.path.dirname(path) for path in produced]
    for step in steps:
        if not step.get("ok"):
            continue
        arguments = step.get("arguments") or {}
        for key in ("path", "cwd", "root", "workspace", "repo"):
            value = arguments.get(key)
            if not isinstance(value, str) or not value or not os.path.isabs(os.path.expanduser(value)):
                continue
            value = _norm(value)
            roots.append(value if os.path.isdir(value) else os.path.dirname(value))
    return list(dict.fromkeys(root for root in roots if root))


def _backed(path: str, produced: set[str], roots: list[str]) -> bool:
    """이 경로 주장이 이 판의 생산 영수증과 맞나 — 상대 경로는 작업 폴더 기준으로 본다.

    ★ 2026-12-07 빵집 랜딩 판(4687544c): 확인 명령은 통과했는데 답 전체가 「모두 만들지 못했습니다」 한 줄이 됐다.
      완료 답에 적힌 `vendor/three.module.js`(읽기만 한 입력) · `./index.html`(제가 쓴 파일)이 상대 경로라 손자리
      프로세스의 현재 폴더로 풀려 「영수증 없음」이 됐다. 상대 경로는 작업 폴더에서 풀고, 작업 폴더에 원래 있던
      파일(이 판에서 만들지 않은 입력)은 「만들었다」는 주장이 아니라 참조로 본다.
    """
    expanded = os.path.expanduser(path.strip())
    if os.path.isabs(expanded):
        return _norm(expanded) in produced and file_exists(expanded)
    for root in roots:
        candidate = _norm(os.path.join(root, expanded))
        if candidate in produced:
            return file_exists(candidate)
    for root in roots:
        if file_exists(os.path.join(root, expanded)):
            return True  # 작업 폴더에 원래 있던 입력 — 참조다
    return False


_CODE_TOOLS = frozenset({"local_apply_edit", "local_run_project_command", "local_run_shell", "sandbox_write_file", "sandbox_run",
                         "local_write_file", "local_index_codebase", "local_search_files", "code_pack_tools"})
_CODE_EXTS = frozenset({"py", "js", "ts", "tsx", "rs", "java", "c", "cpp", "go", "sh", "ps1"})
_DOC_EXTS = frozenset(_OUTPUT_EXTS - _CODE_EXTS)


def _prose_not_a_file(path: str) -> bool:
    """루트 없는 상대 경로인데 확장자가 문서 · 그림 · 소리 쪽이 아니다 — 글 속 이름(「Node.js」 · 「llama.cpp」)이다."""
    text = path.strip()
    if os.path.isabs(os.path.expanduser(text)) or re.match(r"^\.{1,2}[\\/]", text):
        return False
    return text.rsplit(".", 1)[-1].lower() not in _DOC_EXTS


def check_creation(answer: str, steps: Iterable[dict[str, Any]]) -> tuple[str, list[str]]:
    """완료 주장에는 이 작업의 성공한 생산 도구 영수증과 현재 파일이 모두 필요하다."""
    if not any(not _NOT_CREATED.search(line[:claim.start()])
               for line in (answer or "").splitlines() for claim in _CREATED.finditer(line)):
        return answer, []
    claimed = _creation_paths(answer)
    if not claimed:
        return answer, []
    from .plan import produced_paths
    steps = list(steps or ())
    produced_raw = [str(path) for path in produced_paths(steps)]
    produced = {_norm(path) for path in produced_raw}
    # ★ 같은 이름이 있어 「이름 (7).xlsx」로 새로 저장한 판(12-05 위시켓 3708e320): 모델은 시킨 이름을 적는다.
    #   파일은 만들어졌다 — 답을 지우지 않고 그 경로를 실제로 저장된 경로로 바꿔 적는다(결정론).
    renamed = {}
    for path in produced_raw:
        match = _RENAMED.match(os.path.basename(path))
        if match:
            renamed[_norm(os.path.join(os.path.dirname(path), match["stem"] + match["ext"]))] = path
    for path in list(claimed):
        actual = renamed.get(_norm(os.path.expanduser(path)))
        if actual:
            answer = answer.replace(path, actual)
            claimed[claimed.index(path)] = actual
    roots = _work_roots(steps, produced)
    # ★ 12-09 판 fb3a5aa0: 기술 스택 「JavaScript/React/Node.js」가 상대 경로로 읽혀, 문서를 제대로 만든 답 앞에 「영수증 없는 파일」이
    #   붙고 판이 「일부」가 됐다. 코드를 만지지 않은 판에서 루트 없는 상대 경로는 **문서 · 그림 · 소리 확장자**일 때만 주장으로 본다.
    #   역검증(PC+맥 운영 답): 빠지는 89개가 거의 다 글 속 이름(Next.js/Node.js · ggml-org/llama.cpp · wttr.in …) · 읽은 파일 언급,
    #   남는 38개는 `Documents/…xlsx` · `문서/…docx` 같은 진짜 문서 주장. 코드 판(쓰기 · 코드 읽기 도구)은 옛 그대로.
    if not any(str(step.get("tool") or "") in _CODE_TOOLS for step in steps):
        claimed = [path for path in claimed if not _prose_not_a_file(path)]
    missing = [path for path in claimed if not _backed(path, produced, roots)]
    if not missing:
        return answer, []
    korean = bool(re.search("[가-힣]", answer))
    if len(missing) < len(claimed):
        # 적힌 파일 가운데 실제로 만든 것도 있다 — 답(한 일 · 확인 결과)을 지우지 않고 맨 앞에 한 줄만 붙인다.
        listed = ", ".join(f"`{path}`" for path in missing[:5])
        head = (f"⚠ 답에 적힌 파일 가운데 이 판에서 만든 영수증이 없는 것이 있습니다: {listed}" if korean
                else f"⚠ Some files named in this answer have no receipt from this run: {listed}")
        return f"{head}\n\n{answer}", missing
    return creation_shortfall("ko" if korean else "en"), missing


def _written_paths(steps: Iterable[dict[str, Any]]) -> set[str]:
    written: set[str] = set()
    for step in steps or ():
        if not step.get("ok") or str(step.get("tool") or "") not in _WRITE_TOOLS:
            continue
        evidence = step.get("evidence") or {}
        arguments = step.get("arguments") or {}
        for value in (evidence.get("output_path"), evidence.get("path"), arguments.get("path"), arguments.get("output_path")):
            if value:
                written.add(_norm(str(value)))
    return written


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.expanduser(path.strip())))


def wrote_any(steps: Iterable[dict[str, Any]]) -> bool:
    return any(step.get("ok") and str(step.get("tool") or "") in _WRITE_TOOLS for step in steps or ())


def false_paths(answer: str, steps: Iterable[dict[str, Any]], exists: Callable[[str], bool] | None = None) -> list[str]:
    """답에 적힌 산출물 경로 중 이 판에서 쓰지도 않았고 디스크에도 없는 것."""
    exists = exists or (lambda path: Path(os.path.expanduser(path)).exists())
    written = _written_paths(steps)
    missing: list[str] = []
    for path in _claims(answer or ""):
        if _norm(path) in written or exists(path):
            continue
        missing.append(path)
    return missing


def drop_false_paths(
    answer: str,
    steps: Iterable[dict[str, Any]],
    say: Callable[[str, str], str],
    exists: Callable[[str], bool] | None = None,
) -> tuple[str, list[str]]:
    """없는 경로가 있는 줄을 지우고 맨 위에 한 줄을 붙인다. (바뀐 답, 없는 경로들). 없으면 답 그대로."""
    steps = list(steps or ())
    missing = false_paths(answer, steps, exists)
    if not missing:
        return answer, []
    kept = [line for line in answer.splitlines() if not any(path in line for path in missing)]
    body = "\n".join(kept).strip()
    if not wrote_any(steps):
        head = say(
            f"⚠ 요청하신 파일을 만들지 못했습니다 — 파일을 쓰는 도구를 쓰지 않았고, 답에 적혀 있던 경로({len(missing)}곳)에는 파일이 없습니다. "
            "아래 내용은 파일이 아니라 글로만 드리는 것입니다. 「다시 해 줘」라고 하시면 실제로 만들어 봅니다.",
            f"⚠ The file you asked for was not created — no file-writing tool ran, and the path{'s' if len(missing) > 1 else ''} in the answer "
            f"({len(missing)}) do not exist. What follows is text only. Say \"try again\" and I'll actually make it.",
        )
    else:
        head = say(
            f"⚠ 답에 적혀 있던 경로 중 실제로 없는 {len(missing)}곳을 지웠습니다 — 만든 파일은 아래 「만든 것」에서 확인해 주세요.",
            f"⚠ Removed {len(missing)} path(s) from the answer that do not exist — check the files actually made below.",
        )
    return f"{head}\n\n{body}" if body else head, missing
