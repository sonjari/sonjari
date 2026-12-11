"""받아 둔 Ollama 모델 정리 — 설정 › 모델 › 「받아 둔 모델」 (2026-12-07 대표: 「모델을 지울 수 있는 설정이 아예 없더라」).

## 왜 이름 하나씩이 아니라 「묶음」인가 (12-07 개발 PC 실측)

Ollama 는 같은 가중치 파일을 여러 이름이 같이 쓴다. 우리도 「글만 읽기」(`sonjari-text-*`) · 재기용 이름을 만들 때
원본 파일을 그대로 가리키는 이름을 더 만든다. 34.3GB 실측 자료(이름 10개)에서 이름 하나씩
지운다고 셈하면 **10개 중 5개가 0GB** 였다 — 같은 파일을 다른 이름이 아직 쥐고 있어서다. 사람은 「지웠는데 안 비었다」를
본다. 그래서 **가장 큰 가중치 층(digest)이 같은 이름들을 한 묶음**으로 보이고, 「지우면 실제로 비는 크기」는
**이 묶음만 쓰는 파일**의 합으로 센다.

## 두 길

- Ollama 가 이 기기(127.0.0.1)에서 답하면 공식 문(`DELETE /api/delete`)으로 지운다. 지운 뒤 아무 이름도 안 쓰는 파일이
  남아 있으면(`OLLAMA_NOPRUNE`) 그 파일만 치운다.
- 답하지 않으면(llama.cpp 엔진이 켜져 Ollama 를 내려 둔 때 — `engine_runtime.CardLease`) 파일로 지운다. 지울 파일을
  **먼저 옆 이름으로 바꿔 보고**, 하나라도 잠겨 있으면 바꾼 것을 되돌리고 그만둔다(반쯤 지운 모델을 남기지 않는다).

★ 지우기는 늘 **이 기기** 주소로만 보낸다. 위성(맥)의 `ollama_base_url` 은 집 PC 일 수 있다 — 거기로 보내면 남의
  모델을 지운다.

## 막는 것 (`protected`)

쓰는 중 · 엔진을 끄면 돌아갈 모델 · 코드 색인의 임베딩 · 지금 올라가 있는 모델. 받는 중이면 아무것도 안 지운다.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from . import engine_http

from .config import setting

LOCAL_OLLAMA = "http://127.0.0.1:11434"
_LOCK = threading.Lock()
_MODEL_TYPES = ("application/vnd.ollama.image.model",)
_PROJECTOR_TYPES = ("application/vnd.ollama.image.projector",)


def models_dir() -> Path:
    """Ollama 모델 폴더 — `OLLAMA_MODELS`(이 프로세스 → 윈도우 사용자 · 시스템 환경) · 없으면 `~/.ollama/models`."""
    raw = os.environ.get("OLLAMA_MODELS", "").strip()
    if not raw and os.name == "nt":
        try:
            import winreg

            for hive, key in ((winreg.HKEY_CURRENT_USER, r"Environment"),
                              (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
                try:
                    with winreg.OpenKey(hive, key) as handle:
                        raw = str(winreg.QueryValueEx(handle, "OLLAMA_MODELS")[0] or "").strip()
                except OSError:
                    raw = ""
                if raw:
                    raw = os.path.expandvars(raw)
                    break
        except ImportError:
            raw = ""
    return Path(raw) if raw else Path.home() / ".ollama" / "models"


def display_name(parts: tuple[str, ...]) -> str:
    """`manifests/` 아래 경로 → Ollama 가 말하는 이름. `registry.ollama.ai/library/qwen3.5/9b` → `qwen3.5:9b`."""
    if len(parts) < 2:
        return ":".join(parts)
    *path, tag = parts
    if len(path) >= 3 and path[0] == "registry.ollama.ai":
        path = path[2:] if path[1] == "library" else path[1:]
    return f"{'/'.join(path)}:{tag}"


def short_label(name: str) -> str:
    """화면용 짧은 이름. `hf.co/u/Repo-GGUF:File-IQ3.gguf` → `File-IQ3` · `hf.co/u/Repo-GGUF:Q3_K_M` → `Repo-GGUF:Q3_K_M`."""
    name = str(name).removesuffix(":latest")
    if not name.startswith("hf.co/"):
        return name
    repo, _, tag = name.rpartition(":")
    if tag.lower().endswith(".gguf"):
        return tag[:-5]
    return f"{repo.rsplit('/', 1)[-1]}:{tag}"


def _bare(name: str) -> str:
    return str(name or "").strip().lower().removesuffix(":latest")


def _blob(root: Path, digest: str) -> Path:
    return root / "blobs" / digest.replace(":", "-")


def read_manifests(root: Path) -> list[dict[str, Any]]:
    """모델 폴더의 이름표(manifest)를 전부 읽는다. 못 읽는 이름표는 건너뛴다(남의 반쯤 받은 것일 수 있다)."""
    base = root / "manifests"
    rows: list[dict[str, Any]] = []
    if not base.is_dir():
        return rows
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        layers = [layer for layer in data.get("layers") or [] if isinstance(layer, dict) and layer.get("digest")]
        config = data.get("config") if isinstance(data.get("config"), dict) else {}
        digests = {str(layer["digest"]): int(layer.get("size") or 0) for layer in layers}
        if config.get("digest"):
            digests[str(config["digest"])] = int(config.get("size") or 0)
        weights = [layer for layer in layers if layer.get("mediaType") in _MODEL_TYPES] \
            or [layer for layer in layers if layer.get("mediaType") in _PROJECTOR_TYPES] or layers
        anchor = str(max(weights, key=lambda layer: int(layer.get("size") or 0))["digest"]) if weights else str(path)
        rows.append({"name": display_name(path.relative_to(base).parts), "path": path,
                     "digests": digests, "anchor": anchor})
    return rows


def group_models(root: Path, manifests: list[dict[str, Any]] | None = None,
                 size_of: Callable[[Path], int] | None = None) -> list[dict[str, Any]]:
    """같은 가중치를 쓰는 이름 → 한 묶음. `frees_bytes` 는 이 묶음만 쓰는 파일의 합(지우면 실제로 비는 크기)."""
    manifests = read_manifests(root) if manifests is None else manifests
    size_of = size_of or (lambda path: path.stat().st_size)
    users: dict[str, set[str]] = {}
    for row in manifests:
        for digest in row["digests"]:
            users.setdefault(digest, set()).add(row["anchor"])

    def size(digest: str, declared: int) -> int:
        # 디스크에 있는 크기를 센다 — 없는 파일(반쯤 받다 끊긴 것)은 0. 「비는 크기」를 부풀리지 않는다.
        try:
            return int(size_of(_blob(root, digest)))
        except OSError:
            return 0

    groups: dict[str, dict[str, Any]] = {}
    for row in manifests:
        group = groups.setdefault(row["anchor"], {"key": row["anchor"], "names": [], "digests": {}})
        group["names"].append(row["name"])
        group["digests"].update(row["digests"])
    out = []
    for group in groups.values():
        sizes = {digest: size(digest, declared) for digest, declared in group["digests"].items()}
        own = sorted(digest for digest in sizes if users.get(digest) == {group["key"]})
        names = sorted(group["names"], key=lambda name: (name.startswith("sonjari-"), len(name), name))
        out.append({
            "key": group["key"], "label": short_label(names[0]), "names": names,
            "size_bytes": sum(sizes.values()), "frees_bytes": sum(sizes[digest] for digest in own),
            "own_digests": own,
        })
    return sorted(out, key=lambda group: -group["frees_bytes"])


class OllamaStorage:
    """설정 화면의 「받아 둔 모델」 — 목록(`view`)과 지우기(`remove`)."""

    def __init__(self, config: Any, *, setup: Any = None, root: Path | None = None,
                 get: Callable[[str], dict[str, Any] | None] | None = None,
                 delete: Callable[[str, str], int] | None = None) -> None:
        self.config = config
        self.setup = setup
        self._root = root
        self._get = get or self._http_get
        self._delete = delete or self._http_delete

    # ── 주소 · 폴더 ─────────────────────────────────────────────────────────
    @property
    def root(self) -> Path:
        return self._root if self._root is not None else models_dir()

    @property
    def url(self) -> str:
        """이 기기 Ollama. 설정 주소가 이 기기(루프백)이고 엔진 다리가 아니면 그 주소, 아니면 기본 11434."""
        from .engine_bridge import BRIDGE_URL

        base = str(getattr(self.config, "ollama_base_url", "") or "").rstrip("/")
        host = (urlsplit(base).hostname or "").lower()
        if base and base != BRIDGE_URL and host in {"127.0.0.1", "localhost", "::1"}:
            return base
        return LOCAL_OLLAMA

    @staticmethod
    def _http_get(url: str) -> dict[str, Any] | None:
        try:
            response = engine_http.request("GET", url, timeout=3.0)
            response.raise_for_status()
            value = response.json()
            return value if isinstance(value, dict) else None
        except (httpx.HTTPError, ValueError):
            return None

    @staticmethod
    def _http_delete(url: str, name: str) -> int:
        response = engine_http.request("DELETE", url, json={"model": name, "name": name}, timeout=60.0)
        return response.status_code

    def _alive(self) -> bool:
        return bool((self._get(f"{self.url}/api/version") or {}).get("version"))

    # ── 막는 것 ─────────────────────────────────────────────────────────────
    def _protected_names(self, alive: bool) -> dict[str, str]:
        from .engine_bridge import private_engine
        from .model_setup import read_selection

        engine_on = private_engine(self.config)
        found: dict[str, str] = {}

        def mark(name: Any, reason: str) -> None:
            bare = _bare(str(name or ""))
            if bare and bare not in found:
                found[bare] = reason

        role_reason = "fallback" if engine_on else "in_use"
        if not engine_on:
            for role in ("chat", "code", "vision"):
                mark(self.config.model_for(role), "in_use")
        # 엔진이 메모리 속 역할을 덮어써도 설정 파일의 Ollama 역할은 남는다 — 엔진을 끄면 그 모델로 돌아간다.
        for key in ("JARVIS_OLLAMA_CHAT_MODEL", "JARVIS_OLLAMA_CODE_MODEL", "JARVIS_OLLAMA_VISION_MODEL"):
            mark(setting(key, ""), role_reason)
        selection = read_selection(Path(self.config.data_dir)) or {}
        mark(selection.get("chat_model"), role_reason)
        mark(setting("JARVIS_CODE_EMBED_MODEL", "bge-m3"), "embedding")
        if alive:
            for row in (self._get(f"{self.url}/api/ps") or {}).get("models") or []:
                mark(row.get("name") or row.get("model"), "loaded")
        return found

    def _busy(self) -> bool:
        pulls = getattr(self.setup, "pulls", None)
        try:
            rows = pulls() if callable(pulls) else {}
        except Exception:  # noqa: BLE001 — 못 읽으면 받는 중이 아니라고 보지 않는다
            return True
        return any(str((row or {}).get("status")) == "pulling" for row in (rows or {}).values())

    # ── 목록 ────────────────────────────────────────────────────────────────
    def view(self) -> dict[str, Any]:
        root = self.root
        alive = self._alive()
        protected = self._protected_names(alive)
        groups = []
        for group in group_models(root):
            reason = next((protected[_bare(name)] for name in group["names"] if _bare(name) in protected), "")
            groups.append({**{k: v for k, v in group.items() if k != "own_digests"},
                           "protected": reason, "shared_only": group["frees_bytes"] == 0})
        free = None
        probe = root
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            pass
        return {"dir": str(root), "via": "ollama" if alive else "files", "busy": self._busy(),
                "disk_free_bytes": free, "total_bytes": sum(group["frees_bytes"] for group in groups),
                "groups": groups}

    # ── 지우기 ──────────────────────────────────────────────────────────────
    def remove(self, key: str, names: list[str]) -> dict[str, Any]:
        """묶음 하나를 지운다. `names` 는 화면이 본 이름들 — 그사이 묶음이 바뀌었으면 지우지 않는다(`changed`)."""
        if not _LOCK.acquire(blocking=False):
            return {"ok": False, "error": "busy"}
        try:
            if self._busy():
                return {"ok": False, "error": "pulling"}
            root = self.root
            manifests = read_manifests(root)
            groups = {group["key"]: group for group in group_models(root, manifests)}
            group = groups.get(str(key))
            if group is None:
                return {"ok": False, "error": "not_found"}
            if sorted(group["names"]) != sorted(str(name) for name in names or []):
                return {"ok": False, "error": "changed"}
            alive = self._alive()
            protected = self._protected_names(alive)
            reason = next((protected[_bare(name)] for name in group["names"] if _bare(name) in protected), "")
            if reason:
                return {"ok": False, "error": "protected", "reason": reason}
            own = [_blob(root, digest) for digest in group["own_digests"]]
            before = {path: path.stat().st_size for path in own if path.exists()}
            if alive:
                failed = []
                for name in group["names"]:
                    try:
                        status = self._delete(f"{self.url}/api/delete", name)
                    except httpx.HTTPError:
                        status = 0
                    if status not in (200, 404):
                        failed.append(name)
                if failed:
                    return {"ok": False, "error": "ollama_refused", "names": failed,
                            "freed_bytes": self._freed(before)}
                self._prune(root, before)
            else:
                outcome = self._remove_files(root, group, manifests, list(before))
                if not outcome["ok"]:
                    return outcome
            return {"ok": True, "removed": group["names"], "freed_bytes": self._freed(before)}
        finally:
            _LOCK.release()

    @staticmethod
    def _freed(before: dict[Path, int]) -> int:
        return sum(size for path, size in before.items() if not path.exists())

    @staticmethod
    def _prune(root: Path, before: dict[Path, int]) -> None:
        """공식 문으로 지운 뒤에도 남은 파일 — 이제 아무 이름도 안 쓰면 치운다(`OLLAMA_NOPRUNE` 이어도 비게)."""
        still = {digest for row in read_manifests(root) for digest in row["digests"]}
        for path in before:
            if path.exists() and path.name.replace("-", ":", 1) not in still:
                try:
                    path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _remove_files(root: Path, group: dict[str, Any], manifests: list[dict[str, Any]],
                      blobs: list[Path]) -> dict[str, Any]:
        """Ollama 가 꺼져 있을 때. 파일을 먼저 옆 이름으로 옮겨 보고, 하나라도 못 옮기면 되돌리고 그만둔다."""
        names = set(group["names"])
        moved: list[tuple[Path, Path]] = []
        suffix = f".sonjari-removing-{uuid.uuid4().hex[:8]}"
        for path in blobs:
            target = path.with_name(path.name + suffix)
            try:
                path.rename(target)
            except OSError:
                for original, temp in reversed(moved):
                    try:
                        temp.rename(original)
                    except OSError:
                        pass
                return {"ok": False, "error": "in_use", "freed_bytes": 0}
            moved.append((path, target))
        base = root / "manifests"
        for row in manifests:
            if row["name"] in names:
                try:
                    row["path"].unlink()
                except FileNotFoundError:
                    pass
                parent = row["path"].parent
                while parent != base and parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
        for _original, temp in moved:
            try:
                temp.unlink()
            except OSError:
                pass
        return {"ok": True}
