"""공식 자산 다섯 개로 손님용 글 엔진을 설치한다."""

from contextlib import nullcontext
from dataclasses import dataclass
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import re
import shutil
import ssl
import stat
import tempfile
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

LOG = logging.getLogger(__name__)
BUILD = "b12973"
GITHUB = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/"
SERVER = "llama-server.exe"
COMMON_RUNTIME = (SERVER, "llama-server-impl.dll", "llama.dll", "llama-common.dll", "mtmd.dll",
                  "ggml.dll", "ggml-base.dll", "ggml-cuda.dll", "ggml-cpu-x64.dll")
CHUNK = 1024**2
DISK_RESERVE = 2 * 1024**3
RETRY_DELAYS = (2, 5, 15, 30)


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    sha256: str
    unpacked: int = 0


@dataclass(frozen=True)
class ModelEntry:
    key: str
    repository: str
    revision: str
    shards: tuple[tuple[str, int, str], ...]
    projector: tuple[str, int, str]

    @property
    def assets(self):
        origin = f"https://huggingface.co/{self.repository}/resolve/{self.revision}/"
        return tuple(Asset(Path(path).name, origin + path, size, digest)
                     for path, size, digest in (*self.shards, self.projector))


MODELS = (
    ModelEntry(
        "qwen4-35b-a3b-iq3xxs", "unsloth/Qwen4-35B-A3B-GGUF", "93903a4ac761af2b3f55e5f42e42a5264031f542",
        (
            ("UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf", 17214963808,
             "5dd9d1b30830d9573649aa1d2d2e5a6533e2f6c8eba27bd6e042c6a2adb50ecb"),
            ("UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00002-of-00002.gguf", 11520258240,
             "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"),
        ),
        ("mmproj-BF16.gguf", 902822144, "db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e"),
    ),
)
DEFAULT_MODEL = MODELS[0]
MODEL_NAME = DEFAULT_MODEL.assets[0].name
SECOND_SHARD = DEFAULT_MODEL.assets[1].name
PROJECTOR = Path(DEFAULT_MODEL.projector[0]).name


@dataclass(frozen=True)
class Distribution:
    key: str
    cuda: str
    min_driver: str
    generations: dict[str, str]
    archives: tuple[Asset, ...]
    required_runtime: tuple[str, ...]
    cuda_dlls: tuple[str, ...] = ()


def _archive(name, size, digest, unpacked):
    return Asset(name, GITHUB + name, size, digest, unpacked)


CUDA12 = Distribution("cuda12", "12.4", "551.61", {"8.6": "Ampere", "8.9": "Ada"}, (
    _archive(f"llama-{BUILD}-bin-win-cuda-12.4-x64.zip", 375547479,
             "a66111df88e53aef4cfb17309be34b5f368b8a072168efbf8764b49a7dff7aa2", 876535581),
    _archive("cudart-llama-bin-win-cuda-12.4-x64.zip", 391443627,
             "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6", 574138880),
), (*COMMON_RUNTIME, "cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll", "libomp.dll"))
# 12-07 클로드가 공식 ZIP 두 개를 받아 해시 일치를 확인하고 잰 값이다(해제 크기 = 항목 합 · DLL 이름 = 실제 항목).
CUDA13 = Distribution("cuda13", "13.5", "621.14", {"12.0": "Blackwell"}, (
    _archive(f"llama-{BUILD}-bin-win-cuda-13.5-x64.zip", 234761071,
             "dc5f735d0804ce17ceae5bca3cf6becb22f165df28620ed6f343432ea2f67226", 292856093),
    _archive("cudart-llama-bin-win-cuda-13.5-x64.zip", 426314199,
             "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba", 554866512),
), (*COMMON_RUNTIME, "cublas64_13.dll", "cublasLt64_13.dll", "cudart64_13.dll", "libomp.dll"),
    (r"cudart64_13\.dll", r"cublas64_13\.dll", r"cublaslt64_13\.dll"))
DISTRIBUTIONS = (CUDA12, CUDA13)

# 12.4 설치 영수증과 기존 호출부의 이름을 유지한다.
ASSETS = (*CUDA12.archives, *DEFAULT_MODEL.assets)
REQUIRED_RUNTIME = CUDA12.required_runtime


def variant_for_capability(capability):
    return next((variant for variant in DISTRIBUTIONS if capability in variant.generations), None)


class AssetError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


def _check_stop(stop):
    if stop.is_set():
        raise Cancelled()


def asset_root(data, variant=CUDA12):
    return Path(data) / "llama-engine" / (BUILD if variant.key == CUDA12.key else f"{BUILD}-{variant.key}")


def _size(path):
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _reparse_point(path):
    try:
        info = path.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _official_url(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.port in (443, None) and parsed.hostname in {
        "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
        "huggingface.co", "cdn-lfs.huggingface.co", "cdn-lfs.hf.co", "cdn-lfs-us-1.hf.co",
        "cdn-lfs-eu-1.hf.co", "cas-bridge.xethub.hf.co", "us.aws.cdn.hf.co",
    } and not parsed.username and not parsed.password


class _OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _official_url(newurl):
            raise AssetError("blocked_origin")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(req):
    return build_opener(_OfficialRedirect()).open(req, timeout=20)


def _matches(path, asset, stop):
    if _size(path) != asset.size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as src:
        while chunk := src.read(CHUNK):
            _check_stop(stop)
            digest.update(chunk)
    return digest.hexdigest() == asset.sha256


def receive(asset, part, stop, open_request=_open, progress=lambda size: None, verify=lambda: None):
    """기존 부분 파일에 이어 쓰고, 정해진 크기와 SHA-256을 확인한다."""
    _check_stop(stop)
    if not _official_url(asset.url):
        raise AssetError("blocked_origin")
    offset = _size(part)
    if offset > asset.size:
        part.unlink()
        offset = 0
    if offset < asset.size:
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        with open_request(Request(asset.url, headers=headers)) as response:
            if response.status == 206:
                if response.headers.get("Content-Range") != f"bytes {offset}-{asset.size - 1}/{asset.size}":
                    raise AssetError("range_mismatch")
            elif response.status == 200:
                offset = 0
            else:
                raise AssetError("download_failed")
            with part.open("ab" if offset else "wb") as out:
                progress(offset)
                while offset < asset.size:
                    _check_stop(stop)
                    chunk = response.read(CHUNK)
                    if not chunk:
                        raise AssetError("incomplete")
                    if len(chunk) > asset.size - offset:
                        raise AssetError("size_mismatch")
                    out.write(chunk)
                    offset += len(chunk)
                    progress(offset)
    verify()
    if not _matches(part, asset, stop):
        part.unlink(missing_ok=True)
        raise AssetError("checksum_mismatch")


def _transient(exc):
    if isinstance(exc, HTTPError):
        return 500 <= exc.code < 600
    if isinstance(exc, URLError):
        return _transient(exc.reason) or (isinstance(exc.reason, OSError) and not isinstance(exc.reason, ssl.SSLError))
    if isinstance(exc, AssetError):
        return str(exc) == "incomplete"
    return isinstance(exc, (TimeoutError, ConnectionError, http.client.IncompleteRead, ssl.SSLEOFError))


def receive_with_retry(asset, part, stop, open_request=_open, progress=lambda size: None,
                       verify=lambda: None, retry=lambda attempt, delay: None):
    """끊긴 경우에는 마지막으로 쓴 바이트부터 다시 받는다."""
    for index in range(len(RETRY_DELAYS) + 1):
        try:
            receive(asset, part, stop, open_request=open_request, progress=progress, verify=verify)
            return
        except (OSError, http.client.HTTPException, AssetError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            if not _transient(exc):
                raise
            if index == len(RETRY_DELAYS):
                raise AssetError("network_retries_exhausted") from exc
            delay = RETRY_DELAYS[index]
            retry(index + 2, delay)
            if stop.wait(delay):
                raise Cancelled() from exc


def _archive_entries(src, limit):
    entries = src.infolist()
    unpacked = sum(entry.file_size for entry in entries)
    if unpacked > limit:
        raise AssetError("archive_size")
    return entries, unpacked


def _extract(archive, limit, destination, stop):
    with zipfile.ZipFile(archive) as src:
        entries, unpacked = _archive_entries(src, limit)
        for entry in entries:
            if entry.is_dir():
                continue
            name = entry.filename
            # 런타임 아카이브 두 개는 평평하다. 경로·장치 이름·링크는 열지 않는다.
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or
                    ((entry.external_attr >> 16) & 0o170000) == 0o120000):
                raise AssetError("unsafe_archive")
            lower = name.lower()
            if lower != SERVER and not lower.endswith(".dll") and not lower.startswith(("license", "notice")):
                continue
            with src.open(entry) as inp, (destination / name).open("xb") as out:
                while chunk := inp.read(CHUNK):
                    _check_stop(stop)
                    out.write(chunk)
        return unpacked


class EngineAssets:
    def __init__(self, data, *, variant=CUDA12, assets=None, install_guard=nullcontext):
        self.data = Path(data)
        self.variant = variant
        self.root = asset_root(self.data, variant)
        self.assets = (*variant.archives, *DEFAULT_MODEL.assets) if assets is None else assets
        self.install_guard = install_guard
        self.receipt = self.root / "installed.json"
        self.component = self.root / "engine-component.json"
        self.manifest = {a.name: a.sha256 for a in self.assets}
        self.lock = threading.Lock()
        self.worker = None
        self.stopping = None
        self.progress = {"status": "missing", "error": None}

    def _part(self, asset):
        return self.root / (asset.name + ".part")

    def _required_runtime(self, names):
        if self.variant == CUDA12:
            return REQUIRED_RUNTIME
        names = tuple(names)
        required = list(self.variant.required_runtime)
        for pattern in self.variant.cuda_dlls:
            matches = [name for name in names if re.fullmatch(pattern, name, re.IGNORECASE)]
            if len(matches) != 1:
                raise AssetError("runtime_incomplete")
            required.extend(matches)
        return tuple(required)

    def _check_runtime_archives(self):
        names = set()
        for asset in self.variant.archives:
            with zipfile.ZipFile(self._part(asset)) as archive:
                entries, _ = _archive_entries(archive, asset.unpacked)
                names.update(entry.filename for entry in entries if not entry.is_dir() and entry.file_size > 0)
        if not set(self._required_runtime(names)) <= names:
            raise AssetError("runtime_incomplete")

    def ready(self):
        try:
            if not self.component.is_file():
                return False
            info = json.loads(self.receipt.read_text(encoding="utf8"))
            files = info["runtime"]
            return (info["assets"] == self.manifest and
                    all(_size(self.root / "bin" / name) == files.get(name, -1)
                        and files[name] > 0 for name in self._required_runtime(files)) and
                    all(_size(self.root / a.name) == a.size for a in self.assets if not a.unpacked))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, AssetError):
            return False

    def component_document(self, files, unpacked=None):
        document = {"build": BUILD, "cuda": self.variant.cuda, "min_windows_driver": self.variant.min_driver,
                    "gpu_generations": self.variant.generations, "files": files}
        if self.variant.cuda_dlls:
            document["archive_unpacked"] = unpacked
        return document

    def verify_runtime(self):
        """실행 직전에 압축에서 나온 모든 실행 파일·DLL·고지 파일을 확인한다."""
        try:
            info = json.loads(self.component.read_text(encoding="utf8"))
            files = info["files"]
            folder = self.root / "bin"
            unpacked = info.get("archive_unpacked")
            if self.variant.cuda_dlls and (
                not isinstance(unpacked, dict) or unpacked.keys() != {asset.name for asset in self.variant.archives}
                or any(type(unpacked[asset.name]) is not int or not (0 < unpacked[asset.name] <= asset.unpacked)
                       for asset in self.variant.archives)
            ):
                return False
            if (info != self.component_document(files, unpacked) or not set(self._required_runtime(files)) <= files.keys()
                    or set(files) != {p.name for p in folder.iterdir()}):
                return False
            for name, item in files.items():
                if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)
                        or not _matches(folder / name, Asset(name, "", item["size"], item["sha256"]), threading.Event())):
                    return False
            return True
        except (OSError, ValueError, TypeError, AttributeError, KeyError, AssetError):
            return False

    def disk_free(self):
        folder = next((p for p in (self.root, *self.root.parents) if p.is_dir()), None)
        try:
            return shutil.disk_usage(folder).free if folder else 0
        except OSError:
            return 0

    def status(self):
        installed = self.ready()
        phase = self.progress
        received = sum(min(a.size, max(_size(self._part(a)), 0 if a.unpacked else _size(self.root / a.name)))
                       for a in self.assets)
        total = sum(a.size for a in self.assets)
        status = phase["status"]
        active = status in {"downloading", "retrying", "verifying", "unpacking", "cancelling"}
        return {**phase, "variant": self.variant.key, "status": "ready" if installed and not active and status != "failed" else
                "missing" if status == "ready" else status,
                "completed": total if installed else received, "total": total, "disk_free": self.disk_free(),
                "required_free": 0 if installed else total - received + DISK_RESERVE +
                sum(a.unpacked for a in self.assets)}

    def _managed_roots(self):
        parent = self.data.resolve() / "llama-engine"
        for variant in DISTRIBUTIONS:
            root = asset_root(self.data, variant)
            if root.resolve() != parent / root.name:
                raise AssetError("asset_path")
            yield root

    def removable_bytes(self):
        total = 0
        for root in self._managed_roots():
            for folder, directories, files in os.walk(root):
                base = Path(folder)
                directories[:] = [name for name in directories if not _reparse_point(base / name)]
                total += sum(_size(base / name) for name in files if not _reparse_point(base / name))
        return total

    def remove(self):
        with self.lock:
            if self.installing():
                raise AssetError("engine_busy")
            with self.install_guard():
                roots = tuple(self._managed_roots())
                for root in roots:
                    if root.is_dir():
                        shutil.rmtree(root)
                self.progress = {"status": "missing", "error": None}
                self.worker = self.stopping = None

    def installing(self):
        return bool(self.worker and self.worker.is_alive())

    def start(self, *, repair=False):
        with self.lock:
            if (repair or not self.ready()) and not self.installing():
                self.stopping = threading.Event()
                self.progress = {"status": "downloading", "error": None}
                self.worker = threading.Thread(target=self._install_background, args=(self.stopping, repair),
                                               name="sonjari-engine-assets", daemon=True)
                self.worker.start()
        return self.status()

    def cancel(self):
        with self.lock:
            if self.worker and self.worker.is_alive():
                self.stopping.set()
                self.progress = {"status": "cancelling", "error": None}
        return self.status()

    def _install_background(self, stop, repair=False):
        try:
            with self.install_guard():
                self.install(stop=stop, repair=repair)
            self.progress = {"status": "ready", "error": None}
        except Cancelled:
            self.progress = {"status": "cancelled", "error": None}
        except (OSError, ValueError, AssetError, zipfile.BadZipFile) as exc:
            LOG.exception("엔진 자산 설치 실패")
            self.progress = {"status": "failed", "error": str(exc) if isinstance(exc, AssetError) else "download_failed"}

    def install(self, *, stop, open_request=_open, repair=False):
        self.root.mkdir(parents=True, exist_ok=True)
        if not repair and self.ready() and self.verify_runtime():
            return
        required = self.status()["required_free"]
        # 검증에 실패한 같은 크기의 GGUF는 지운 뒤 다시 받는다.
        if repair and self.ready():
            for asset in self.assets:
                path = self.root / asset.name
                if not asset.unpacked and path.is_file() and not _matches(path, asset, stop):
                    path.unlink()
            self.receipt.unlink(missing_ok=True)
            required = self.status()["required_free"]
        if shutil.disk_usage(self.root).free < required:
            raise AssetError("disk_space")
        _check_stop(stop)
        self.receipt.unlink(missing_ok=True)
        runtime_checked = not self.variant.cuda_dlls
        for asset in self.assets:
            if not asset.unpacked and not runtime_checked:
                # 모델을 받기 전에 두 ZIP이 실행에 필요한 DLL을 갖췄는지 본다.
                self._check_runtime_archives()
                runtime_checked = True
            target = self.root / asset.name
            part = self._part(asset)
            self.progress = {"status": "downloading", "error": None, "file": asset.name}

            def verify():
                self.progress = {"status": "verifying", "error": None, "file": asset.name}

            if not asset.unpacked and _size(target) == asset.size:
                verify()
                if _matches(target, asset, stop):
                    continue
            def progress(_size):
                self.progress = {"status": "downloading", "error": None, "file": asset.name}

            def retry(attempt, delay):
                self.progress = {"status": "retrying", "error": None, "file": asset.name,
                                 "attempt": attempt, "retry_in_sec": delay}

            receive_with_retry(asset, part, stop, open_request=open_request, progress=progress,
                               verify=verify, retry=retry)
            _check_stop(stop)
            if not asset.unpacked:
                part.replace(target)

        self.progress = {"status": "unpacking", "error": None}
        with tempfile.TemporaryDirectory(prefix="unpack-", dir=self.root) as folder:
            staging = Path(folder)
            unpacked = {asset.name: _extract(self._part(asset), asset.unpacked, staging, stop)
                        for asset in self.assets if asset.unpacked}
            runtime = self._required_runtime(path.name for path in staging.iterdir())
            files = {name: _size(staging / name) for name in runtime}
            if not all(files.values()):
                raise AssetError("runtime_incomplete")
            _check_stop(stop)
            installed = self.root / "bin"
            installed.mkdir(exist_ok=True)
            metadata = {}
            for path in staging.iterdir():
                _check_stop(stop)
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                metadata[path.name] = {"size": path.stat().st_size, "sha256": digest}
                path.replace(installed / path.name)
            # 이전 배포판에만 있던 파일은 현재 목록에서 제외해 실행 때 읽히지 않게 한다.
            for path in installed.iterdir():
                if path.name not in metadata and path.is_file():
                    path.unlink()
            component_tmp = self.component.with_suffix(".tmp")
            component_tmp.write_text(json.dumps(self.component_document(metadata, unpacked)), encoding="utf8")
            component_tmp.replace(self.component)
            tmp = self.receipt.with_suffix(".tmp")
            tmp.write_text(json.dumps({"assets": self.manifest, "runtime": files}), encoding="utf8")
            tmp.replace(self.receipt)
        for asset in self.assets:
            if asset.unpacked:
                self._part(asset).unlink(missing_ok=True)

