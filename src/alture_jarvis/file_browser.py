"""손자리의 컴퓨터 「폴더」 칸이 쓰는 **읽기 전용** 목록 · 미리보기 (12-07 · 설계 `설계_파일칸_실행단추_2026-12-07.ko.md` §3).

## 이 모듈은 사람 화면 전용이다

- 모델 도구가 아니다. `tool_gateway` · `local_computer` 의 도구 목록 어디에도 등록하지 않는다 — 등록하면 모델이 이 문으로
  허락 폴더 전체를 훑을 수 있다. HTTP 문(`/v1/files/*`)은 제어 토큰으로만 열린다(`api.py`). 시험이 「이 모듈을 부르는 곳은
  `api.py` 뿐」임을 소스로 확인한다(`tests/test_file_browser_1207.py`).
- 새 권한을 만들지 않는다. 허락 폴더 · 비밀 자리 판정은 `LocalComputerTools._resolve` 의 것을 그대로 쓴다(두 벌 금지 · 사고 Q).

## 막는 것 (깨 보고 정한 선)

1. 허락 폴더 밖 — `root` 가 읽기 허락 밖이면 거절. `path` 는 `root` 안이어야 한다(`..` · 절대 경로 거절).
2. 링크로 밖 나가기 — 심볼릭 링크 · 윈도우 정션이 `root` 밖을 가리키면 목록에서 「막힘」으로 표시하고 열지 않는다
   (실제 경로를 풀어 `root` 안인지 다시 본다).
3. 비밀 — `.env*` · `*.pem` · `id_*` · 키 파일은 이름만 보이고 **본문은 안 읽는다**. 그 밖의 글에서도 `known_secrets` 가 아는 값은 가린다.
4. 큰 것 — 미리보기는 1MB 까지. 폴더 한 층은 2,000개까지(넘으면 `truncated`).
"""
from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any

#: 한 층에서 돌려주는 항목의 상한. 넘으면 `truncated: true` — 화면이 「찾기로 좁히세요」를 말한다.
LIST_LIMIT = 2_000
#: 미리보기 상한(바이트). 넘으면 본문 없이 「편집기로 열기」만.
PREVIEW_MAX_BYTES = 1_048_576
#: 글 미리보기의 글자 상한(`read_document` 의 최대와 같다).
PREVIEW_MAX_CHARS = 80_000

#: 열기 전에는 흐리게 접어 두는 폴더(열 때만 읽는다).
NOISY_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "target", "build",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".next", ".cache", ".gradle", ".idea",
})

IMAGE_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp",
}
#: 본문 글을 뽑아 보여 주는 문서.
DOCUMENT_SUFFIXES = frozenset({".docx", ".pdf", ".hwpx", ".xlsx", ".pptx"})
MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})

#: 이 판이 파일을 쓴 도구. 로컬 도구 + 클로드 에이전트의 편집 도구.
_WRITE_TOOLS = frozenset({"local_write_file", "local_apply_edit", "Edit", "MultiEdit", "Write", "NotebookEdit"})

_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".ppk", ".jks", ".keystore", ".kdbx")
_SECRET_NAMES = frozenset({
    ".netrc", ".npmrc", ".pypirc", ".git-credentials", "credentials", "credentials.json",
    "secrets.json", "secrets.yaml", "secrets.yml", "service-account.json",
})


class FileBrowserError(Exception):
    """화면이 사람 말로 바꿀 거절. `code` 는 api 가 HTTP 상태로 옮긴다."""

    def __init__(self, code: str, detail: str = "", status: int = 400) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.status = status


def is_secret_name(name: str) -> bool:
    """이름만으로 비밀이 든 파일인가 — `.env*` · `*.pem` · `id_*` · 키 파일."""
    lowered = name.lower()
    return (
        lowered.startswith(".env")
        or lowered.startswith("id_")
        or lowered.endswith(_SECRET_SUFFIXES)
        or lowered in _SECRET_NAMES
    )


def _inside(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath([os.path.normcase(str(path)), os.path.normcase(str(root))]) == os.path.normcase(str(root))
    except ValueError:  # 드라이브가 다르다
        return False


def _key(path: Path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


class FileBrowser:
    def __init__(self, local_computer: Any, observations: Any, data_dir: Path) -> None:
        self.lc = local_computer
        self.observations = observations
        self.data_dir = Path(data_dir)

    # ── 길 풀기 ────────────────────────────────────────────────────────────

    def resolve_root(self, root: str) -> Path:
        raw = str(root or "").strip()
        if not raw:
            raise FileBrowserError("root_required", "프로젝트 폴더가 정해지지 않았습니다.")
        try:
            resolved = self.lc._resolve(raw)
        except PermissionError as exc:
            raise FileBrowserError("root_not_allowed", str(exc)[:300], 403) from exc
        except FileNotFoundError as exc:
            raise FileBrowserError("root_not_found", str(exc)[:300], 404) from exc
        if not resolved.is_dir():
            raise FileBrowserError("root_not_a_folder", str(resolved), 400)
        return resolved

    def resolve_inside(self, root: Path, relative: str) -> Path:
        """`root` 안의 실제 경로. 밖이면 거절한다(링크 · 정션은 풀어서 본다)."""
        text = str(relative or "").replace("\\", "/").strip("/")
        if not text:
            return root
        if any(part == ".." for part in text.split("/")) or Path(text).is_absolute() or ":" in text.split("/")[0]:
            raise FileBrowserError("path_outside_root", text, 403)
        target = (root / text).resolve(strict=False)
        if not _inside(target, root):
            raise FileBrowserError("path_outside_root", text, 403)
        if not target.exists():
            raise FileBrowserError("path_not_found", text, 404)
        return target

    def _relative(self, root: Path, path: Path) -> str:
        return path.relative_to(root).as_posix() if path != root else ""

    # ── 이번 판에서 손자리가 만진 파일 ────────────────────────────────────────

    def changes_of(self, job_id: str, root: Path) -> dict[str, dict[str, Any]]:
        """관측 보관소의 쓰기 걸음에서 「고침 · 새로」를 뽑는다 → {실제경로 키: {state, backup}}.

        `before` 는 판 시작 사본이 **있을 때만** 쓴다(로컬 도구의 `undo_handle.backup_path`). 클로드 에이전트의
        Edit · Write 는 사본이 없어 「고침」만 말하고 전후는 못 보인다 — 지어내지 않는다.
        """
        out: dict[str, dict[str, Any]] = {}
        if not job_id or self.observations is None:
            return out
        try:
            rows = self.observations.list_steps(job_id)
        except Exception:  # noqa: BLE001 — 표시가 틀어져도 목록은 나온다
            return out
        for row in rows:
            tool = str(row.get("tool") or "")
            if not row.get("ok") or not (
                tool in _WRITE_TOOLS or (tool.startswith("local_") and ("write" in tool or "edit" in tool))
            ):
                continue
            try:
                item = self.observations.get_for_artifact(job_id, int(row.get("step")))
            except Exception:  # noqa: BLE001
                item = None
            if not item:
                continue
            try:
                result = json.loads(item.get("raw_result_json") or "{}")
            except ValueError:
                result = {}
            result = result if isinstance(result, dict) else {}
            args = item.get("arguments") or {}
            raw_path = str(result.get("path") or args.get("path") or args.get("file_path") or "").strip()
            if not raw_path:
                continue
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                candidate = root / candidate
            try:
                resolved = candidate.resolve(strict=False)
            except (OSError, ValueError):
                continue
            if not _inside(resolved, root):
                continue
            handle = result.get("undo_handle") if isinstance(result.get("undo_handle"), dict) else {}
            key = _key(resolved)
            if key in out:
                continue  # 첫 쓰기가 기준 — 새로 만든 파일은 그 뒤에 고쳐도 「새로」, 사본도 처음 것
            out[key] = {
                "state": "new" if result.get("created") is True else "modified",
                "backup": str(handle.get("backup_path") or "") if handle.get("existed") else "",
                "path": resolved,
            }
        return out

    # ── 목록 ───────────────────────────────────────────────────────────────

    def list(self, root: str, path: str = "", job_id: str = "") -> dict[str, Any]:
        base = self.resolve_root(root)
        folder = self.resolve_inside(base, path)
        if not folder.is_dir():
            raise FileBrowserError("path_not_a_folder", path, 400)
        changes = self.changes_of(job_id, base)
        changed_paths = [value["path"] for value in changes.values()]
        entries: list[os.DirEntry] = []
        total = 0
        try:
            with os.scandir(folder) as scan:
                for entry in scan:
                    total += 1
                    entries.append(entry)
        except PermissionError as exc:
            raise FileBrowserError("folder_unreadable", str(exc)[:200], 403) from exc
        # 폴더 먼저 · 이름순. 2,000개 자르기는 정렬 **뒤**에 한다(폴더가 잘려 나가지 않게).
        entries.sort(key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        items: list[dict[str, Any]] = []
        for entry in entries[:LIST_LIMIT]:
            items.append(self._item(entry, base, changes, changed_paths))
        return {
            "root": str(base),
            "path": self._relative(base, folder),
            "items": items,
            "count": len(items),
            "total": total,
            "truncated": total > LIST_LIMIT,
            "limit": LIST_LIMIT,
        }

    def _item(self, entry: os.DirEntry, base: Path, changes: dict, changed_paths: list[Path]) -> dict[str, Any]:
        name = entry.name
        full = Path(entry.path)
        row: dict[str, Any] = {"name": name, "path": "", "type": "file", "size": None, "modified": None,
                               "noisy": False, "secret": False, "change": None, "blocked": None}
        try:
            real = Path(os.path.realpath(entry.path))
        except (OSError, ValueError):
            real = full
        # 링크 · 정션이 root 밖을 가리키면 열지 않는다.
        if not _inside(real, base):
            row["path"] = self._relative(base, full)
            row["type"] = "dir" if entry.is_dir(follow_symlinks=False) else "file"
            row["blocked"] = "link_outside"
            return row
        row["path"] = self._relative(base, real)
        is_dir = real.is_dir()
        row["type"] = "dir" if is_dir else "file"
        try:
            stat = real.stat()
            row["modified"] = int(stat.st_mtime)
            row["size"] = None if is_dir else stat.st_size
        except OSError:
            pass
        if is_dir:
            row["noisy"] = name in NOISY_DIRS
            row["has_change"] = any(_inside(changed, real) for changed in changed_paths)
        else:
            sensitive = is_secret_name(name) or self.lc._is_sensitive(real)
            row["secret"] = bool(sensitive)
            found = changes.get(_key(real))
            if found:
                row["change"] = found["state"]
        return row

    # ── 미리보기 ───────────────────────────────────────────────────────────

    def preview(self, root: str, path: str, job_id: str = "") -> dict[str, Any]:
        base = self.resolve_root(root)
        target = self.resolve_inside(base, path)
        if not target.is_file():
            raise FileBrowserError("path_not_a_file", path, 400)
        stat = target.stat()
        suffix = target.suffix.lower()
        head: dict[str, Any] = {
            "root": str(base), "path": self._relative(base, target), "name": target.name,
            "size": stat.st_size, "modified": int(stat.st_mtime), "kind": "none", "reason": "",
            "language": "", "content": "", "truncated": False, "secrets_hidden": 0,
            "change": None, "before": None, "has_before": False,
        }
        found = self.changes_of(job_id, base).get(_key(target))
        if found:
            head["change"] = found["state"]
        # ★ 비밀은 읽기 전에 멈춘다 — `_resolve` 가 거절하는 것에 기대지 않고 이름 · 위치로 먼저 거른다.
        if is_secret_name(target.name) or self.lc._is_sensitive(target):
            return {**head, "kind": "secret", "reason": "secret_file", "size": stat.st_size}
        try:
            allowed = self.lc._resolve(str(target))
        except PermissionError as exc:
            raise FileBrowserError("path_not_allowed", str(exc)[:300], 403) from exc
        if stat.st_size > PREVIEW_MAX_BYTES:
            return {**head, "reason": "too_large"}
        if suffix in IMAGE_MIME:
            return {**head, "kind": "image", "mime": IMAGE_MIME[suffix],
                    "data_base64": base64.b64encode(allowed.read_bytes()).decode("ascii")}
        if suffix == ".hwp":
            return {**head, "reason": "hwp_unsupported"}
        try:
            result = self.lc.read_document({"path": str(allowed), "max_chars": PREVIEW_MAX_CHARS})
        except ValueError as exc:
            reason = "binary" if "unsupported_document_format" in str(exc) else "unreadable"
            return {**head, "reason": reason}
        except (OSError, RuntimeError):
            return {**head, "reason": "unreadable"}
        content = str(result.get("content") or "")
        content, hidden = self._mask(content)
        kind = "document" if suffix in DOCUMENT_SUFFIXES else "markdown" if suffix in MARKDOWN_SUFFIXES else "text"
        language = ""
        if kind == "text":
            from .observations import _CODE_LANGUAGES  # 같은 표 — 화면의 색칠이 이 이름을 안다

            language = _CODE_LANGUAGES.get(suffix, "")
            if language and language != "markdown":
                kind = "code"
        head.update({
            "kind": kind, "language": language, "content": content, "secrets_hidden": hidden,
            "truncated": bool(result.get("truncated")) or len(content) >= PREVIEW_MAX_CHARS,
        })
        if found and found["state"] == "modified" and found["backup"] and kind in {"code", "text", "markdown"}:
            before = self._read_backup(found["backup"])
            if before is not None:
                head["before"], extra = self._mask(before)
                head["has_before"] = True
                head["secrets_hidden"] += extra
        return head

    def _mask(self, text: str) -> tuple[str, int]:
        known = getattr(self.lc, "known_secrets", None)
        if known is None or not text:
            return text, 0
        try:
            return known.hide(text)
        except Exception:  # noqa: BLE001 — 가리다 틀어지면 본문을 주지 않는다(새는 쪽이 더 나쁘다)
            return "", 0

    def _read_backup(self, backup: str) -> str | None:
        """판 시작 사본. 우리 데이터 폴더 안의 것만 · 1MB 까지."""
        try:
            path = Path(backup).resolve(strict=True)
            if not _inside(path, self.data_dir.resolve(strict=False)) or path.stat().st_size > PREVIEW_MAX_BYTES:
                return None
            raw = path.read_bytes()
        except (OSError, ValueError):
            return None
        if b"\x00" in raw:
            return None
        return raw.decode("utf-8", errors="replace")

    # ── 열기 ───────────────────────────────────────────────────────────────

    def open_on_pc(self, root: str, path: str, reveal: bool = False) -> dict[str, Any]:
        """기본 앱으로 열기 · 탐색기에서 짚기. 목록 · 미리보기와 같은 검사를 지난다(비밀 파일은 열지도 않는다)."""
        base = self.resolve_root(root)
        target = self.resolve_inside(base, path)
        if is_secret_name(target.name) or self.lc._is_sensitive(target):
            raise FileBrowserError("secret_file", target.name, 403)
        if not (target.is_file() or (reveal and target.is_dir())):
            raise FileBrowserError("path_not_a_file", path, 400)
        from .msix import external_path

        real = external_path(target)
        if reveal:
            from .file_open import reveal_file

            reveal_file(real)
        else:
            from .file_open import open_file

            open_file(real)
        return {"ok": True, "path": str(real), "reveal": reveal, "at": int(time.time())}
