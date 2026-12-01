"""그림 만들기 도구 `gen_image` — 기본 기능(팩 아님 · 2026-11-24 대표: 「이미지 모델은 확장팩이 아니라 기본으로 · 모델은 우리가 지정」).

설계 `docs/설계_3D3차_전체정리_2026-11-24.ko.md` §1-B · §4. 실행기는 영상 팩과 같은 `sd-cli` · 모델은 FLUX.2 klein 4B.
모델 파일이 없으면 목록에 안 끼고(손님 화면에 못 쓰는 도구가 안 보이게), 불러도 「not_ready」로 거절한다.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import JarvisConfig
from .genimage import commands
from .genimage.runner import GenImageError, ImageRunner
from .models import RiskLevel
from .tool_gateway import ToolGateway, ToolSpec

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

#: 그림 판 폴더 이름(`runner.generate` 의 `img_<시각>_<씨앗>`) — 파일 문은 이 무늬만 받는다(경로 인자를 받지 않는다).
GEN_ID_RE = re.compile(r"^img_\d{8}_\d{6}_\d{1,10}$")
#: 판 폴더 안 파일 이름 — 폴더 구분자 · 점 둘(..) 없음.
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}\.(png|jpg|jpeg|webp)$")
#: 화면이 정한 판 번호(`genimage:<n>`) · 손자리 판 번호 — 사건에 그대로 실어 보낸다.
JOB_ID_RE = re.compile(r"^[A-Za-z0-9_:.\-]{1,80}$")
#: 대기 무대의 크기 셋 → 실행기 인자(`commands.SIZES` · `WIDE_SIZES` 안에서만).
SHAPES: dict[str, dict[str, Any]] = {
    "square": {"size": 1024},
    "wide": {"dims": commands.WIDE_SIZES[0]},
    "tall": {"dims": commands.WIDE_SIZES[1]},
}
#: 대기 무대에서 넣는 참고 사진 — 장 수는 실행기 상한과 같고, 한 장 크기 · 머리 바이트를 본다.
REF_MAX_BYTES = 15 * 1024 * 1024
_REF_MAGIC = ((b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"))

GEN_IMAGE_TOOL = {
    "type": "function",
    "function": {
        "name": "gen_image",
        "description": (
            "이 PC 의 그래픽카드로 그림 한 장을 만든다(FLUX.2 klein 4B · 1024² 한 장 약 15~30초 · 끝나면 바로 영수증). "
            "prompt 는 영어로 옮겨 넣는다. refs 에 이 PC 의 그림(최대 3장)을 주면 그 그림을 바탕으로 고친다(사진 → 깨끗한 제품 사진 등). "
            "**3D 로 구울 그림이면 purpose=for_3d** — 3/4 각도 · 몸 전체 · 매끈한 장난감 재질 · 잔무늬 없음 · 흰 바탕으로 감싼다"
            "(11-24 실측: 잔무늬가 3D 모양으로 새어 지느러미가 생김 · 매끈하게 그리면 깨끗). 그다음 그 그림을 gen_3d 에 넣는다. "
            "남이 만든 유명 캐릭터(만화 · 게임 · 캐릭터 상품)를 그대로 그리거나 닮게 그려 달라는 요청은 하지 않는다 — "
            "대신 그 결(색 · 느낌)을 살린 우리만의 캐릭터를 권한다. 씨앗을 바꿔 두세 장 그려 사람에게 고르게 하면 좋다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "그릴 것(영어). for_3d 면 대상만 짧게(예: 「chubby baby kitten with a cloud-shaped tail」)"},
                "purpose": {"type": "string", "enum": ["plain", "for_3d"], "description": "plain(기본) · for_3d(3D 굽기용 꼴로 감쌈)"},
                "refs": {"type": "array", "items": {"type": "string"}, "description": "참조 그림 경로(이 PC · 최대 3장)"},
                "seed": {"type": "integer", "description": "씨앗(같은 씨앗 · 같은 글 = 같은 그림). 비우면 무작위"},
                "size": {"type": "integer", "enum": list(commands.SIZES), "description": "한 변 화소(기본 1024)"},
                "name": {"type": "string", "description": "파일 이름 앞부분(영문 · 숫자)"},
            },
            "required": ["prompt"],
        },
    },
}


def genimage_dirs(config: JarvisConfig) -> tuple[list[Path], list[Path]]:
    """(실행기 폴더들, 모델 폴더들).

    그림 기능이 스스로 받는 자리(`genimage/fetch.py` · 11-25)를 먼저 보고, 영상 팩이 받아 둔 sd-cli 자리도 함께 본다
    (영상 팩을 켠 PC 는 실행기를 다시 안 받는다).
    """
    from .genvideo_tools import genvideo_dirs

    video_bins, video_models, _ = genvideo_dirs(config)
    data = Path(config.data_dir)
    root = Path(getattr(config, "pack_files_dir", "") or data)
    homes = list(dict.fromkeys([root, data]))
    own_bins = [home / "tools" / "genimage" / name for home in homes for name in ("sdcpp", "sdcpp-cudart", "sdcpp-metal")]
    bins = list(dict.fromkeys([*own_bins, *video_bins]))
    models = [root / "models" / "genimage", data / "models" / "genimage", *video_models]
    if getattr(config, "genimage_models_dir", ""):
        models = [Path(p) for p in str(config.genimage_models_dir).split(";") if p.strip()] + models
    return bins, list(dict.fromkeys(models))


def make_image_runner(config: JarvisConfig, out_root: Path, *, text_models: Any = None) -> ImageRunner:
    """그림 러너 하나 — 자리 · 믿음 판정 · CUDA 런타임 판정이 받기 카드(`genimage.fetch.locate_for`)와 **같다**(11-26 밤).

    그림 도구 · 영상 팩 뮤비 장면 그림이 다 이것으로 만든다(따로 `ImageRunner(...)` 를 짜면 판정이 또 갈린다).
    """
    from .genimage.fetch import needs_cudart, trust_filter

    bins, models = genimage_dirs(config)
    return ImageRunner(out_root, bins, models, text_models=text_models, trusted=trust_filter(config), need_cudart=needs_cudart())


def _ref_ext(data: bytes) -> str | None:
    for magic, ext in _REF_MAGIC:
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _downloads_dir() -> Path:
    return Path.home() / "Downloads"


class GenImageTools:
    def __init__(self, config: JarvisConfig, resolve: Callable[[str], Path]) -> None:
        self.config = config
        self._resolve = resolve
        self._runner: ImageRunner | None = None
        #: 화면 그림 무대 알림(`genimage_stage`) — runtime 이 `events.publish` 를 꽂는다(3D 무대와 같은 길).
        self.publish: Callable[[str, dict[str, Any]], Any] | None = None
        #: 내려받기 자리(시험이 갈아 끼운다).
        self.downloads_dir: Callable[[], Path] = _downloads_dir
        self._ui_lock = threading.Lock()
        self._ui_busy = False
        #: 그림 모델 받기 장치(`genimage.fetch.make_fetcher` · runtime 이 꽂는다) — 없으면 받기 카드를 띄우지 않는다.
        self.models: Any = None

    @property
    def runner(self) -> ImageRunner:
        if self._runner is None:
            out = Path(getattr(self.config, "documents_dir", None) or self.config.output_dir) / "genimage"
            text_models = None
            try:
                from .gen3d.swap import LocalTextModels

                text_models = LocalTextModels()
            except Exception:  # noqa: BLE001
                text_models = None
            self._runner = make_image_runner(self.config, out, text_models=text_models)
        return self._runner

    def enabled(self) -> bool:
        try:
            return bool(self.runner.ready()["ok"])
        except Exception:  # noqa: BLE001
            return False

    def fetchable(self) -> bool:
        """모델이 없어도 이 기계에서 받아 쓸 수 있나 — 받기 장치가 붙어 있고 이 기계용 실행기 칸이 있다."""
        if self.models is None:
            return False
        try:
            from .genimage.fetch import MODELS

            return any(m["kind"] == "binary" and self.models.fits(m) for m in MODELS)
        except Exception:  # noqa: BLE001
            return False

    @property
    def ollama_tools(self) -> list[dict[str, Any]]:
        return [GEN_IMAGE_TOOL]

    @property
    def active_ollama_tools(self) -> list[dict[str, Any]]:
        # 모델이 없어도 받을 수 있는 기계면 목록에 둔다 — 부르면 그리기 **전에** 채팅 안 「받을까요?」 카드(11-26 밤 대표).
        return [GEN_IMAGE_TOOL] if self.enabled() or self.fetchable() else []

    def register(self, gateway: ToolGateway) -> None:
        spec = GEN_IMAGE_TOOL["function"]
        # 그래픽카드를 몇십 초 쓰고 새 그림 파일을 만든다(덮어쓰지 않는다) — 모델이 있으면 L1(묻지 않음).
        # 모델이 없으면 L2 로 올려 승인 카드 = 받기 동의(11-26 밤 대표 「그리기 시작 전에 채팅 본문 안에 받을까요 카드」).
        # 어느 판(대화)에서 불렀는지 알아야 무대 알림을 그 판으로 보낸다(gen_3d 와 같음).
        gateway.register(ToolSpec(name=spec["name"], description=str(spec["description"]), parameters=dict(spec["parameters"]),
                                  risk_level=RiskLevel.L1, handler=self.gen_image, needs_job_context=True,
                                  dynamic_risk=self.risk_for))
        gateway.approval_describers[spec["name"]] = self.describe
        # 「권한 무시」여도 받기(약 9GB · 라이선스 동의)는 사람이 누른다. 모델이 있으면 묻지 않는다.
        gateway.bypass_still_asks[spec["name"]] = lambda _arguments: self.needs_models()

    # ── 모델이 없을 때: 채팅 안 받기 카드(11-26 밤) ───────────────────────────
    def needs_models(self) -> bool:
        """그리기 전에 받아야 하나 — 러너와 받기 카드가 같은 판정(`runner.locate`)을 본다. 판정이 터지면 「받아야 함」 쪽(묻는 쪽)."""
        try:
            return not bool(self.runner.ready()["ok"])
        except Exception:  # noqa: BLE001
            return True

    def risk_for(self, _arguments: dict[str, Any]) -> RiskLevel:
        return RiskLevel.L2 if self.needs_models() else RiskLevel.L1

    def describe(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """승인 카드 칸 — 받을 줄(크기 · 라이선스 원문 링크) · 받는 자리 · 남은 디스크. 모델이 있으면 빈 칸(일반 카드)."""
        if self.models is None or not self.needs_models():
            return {}
        from .genimage.fetch import PACK_ID

        try:
            status = self.models.status(PACK_ID)
        except Exception:  # noqa: BLE001
            return {}
        rows = [{"id": m.get("id"), "size": int(m.get("size") or 0), "license": m.get("license", ""),
                 "license_url": m.get("license_url", ""), "state": m.get("state"), "configured": bool(m.get("configured"))}
                for m in status.get("models") or [] if m.get("state") != "not_for_this_machine"]
        return {
            "kind": "genimage_models",
            "rows": rows,
            "download_bytes": int(status.get("to_download_bytes") or 0),
            "disk_needed_bytes": int(status.get("disk_needed_bytes") or 0),
            "disk_free_bytes": status.get("disk_free_bytes"),
            "disk_ok": status.get("disk_ok"),
            "place": status.get("root", ""),
            "fetching": status.get("state") == "running",
            "why": " ".join(str(arguments.get("prompt") or "").split())[:200],
        }

    def _start_models_fetch(self) -> dict[str, Any]:
        """사람이 카드에서 「받기」를 누른 뒤에만 온다(게이트가 L2 로 막는다) — 받기를 시작하고 바로 돌려준다(그리지 않는다)."""
        from .genimage.fetch import PACK_ID

        if self.models is None:
            return {"ok": False, "error": "not_ready: 그림 모델이 없고 이 PC 에서 받을 수 없다"}
        try:
            outcome = self.models.fetch(PACK_ID)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"models_fetch_failed: {exc}"[:300]}
        if not outcome.get("ok"):
            return {"ok": False, "error": "models_fetch_failed: " + str(outcome.get("error") or "받기를 시작하지 못했다"),
                    "models": {k: outcome.get(k) for k in ("disk_needed_bytes", "disk_free_bytes", "root")}}
        if self.publish is not None:
            try:
                self.publish("genimage_models_fetching", {"started": bool(outcome.get("started")), "root": outcome.get("root", "")})
            except Exception:  # noqa: BLE001
                pass
        size_gb = int(outcome.get("to_download_bytes") or 0) / 1e9
        return {"ok": False, "fetching": True, "image": None,
                "error": (f"models_fetching: 사람이 카드에서 받기를 눌러 그림 모델을 받기 시작했다(약 {size_gb:.1f}GB · "
                          f"받는 자리 {outcome.get('root', '')}). 다 받을 때까지 그리지 않는다 — "
                          "사람에게 받는 중이라고 전하고, 다 받으면 다시 부탁해 달라고 한다.")}

    # ── 무대 알림 ────────────────────────────────────────────────────
    def _stage(self, job_id: str) -> Callable[[dict[str, Any]], None]:
        """`genimage_stage` 를 보내는 함수. 판이 없으면(클로드가 MCP 로 바로 부름) `genimage:<그림 판>` — 3D 의 `gen3d:<번호>` 와 같은 뜻."""
        def send(row: dict[str, Any]) -> None:
            if self.publish is None:
                return
            payload = {"job_id": job_id or f"genimage:{row.get('gen_id')}", **row}
            self.publish("genimage_stage", {k: v for k, v in payload.items() if v is not None})
        return send

    def gen_image(self, arguments: dict[str, Any]) -> dict[str, Any]:
        owner = str(arguments.pop("__job_id", "") or "").strip()
        ready = self.runner.ready()
        if not ready["ok"]:
            # 여기까지 왔으면 게이트가 L2 로 올려 사람이 카드에서 받기를 눌렀다(`risk_for`) — 그리기 대신 받기를 시작한다.
            if self.fetchable():
                return self._start_models_fetch()
            return {"ok": False, "error": "not_ready: " + " · ".join(ready["problems"])}
        refs: list[Path] = []
        for raw in arguments.get("refs") or []:
            path = self._resolve(str(raw))
            if not path.is_file() or path.suffix.lower() not in IMAGE_EXT:
                raise ValueError(f"그림 파일이 아니다 — {path}")
            refs.append(path)
        try:
            seed = arguments.get("seed")
            return self.runner.generate(str(arguments.get("prompt") or ""), purpose=str(arguments.get("purpose") or "plain"),
                                        refs=refs, seed=int(seed) if seed not in (None, "") else None,
                                        size=int(arguments.get("size") or 1024), name=str(arguments.get("name") or ""),
                                        on_progress=self._stage(owner))
        except (GenImageError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    # ── 화면에서 바로(대기 무대 · 다시 그리기 · 11-26) ──────────────────────────
    def _start(self, job_id: str, work: Callable[[Callable[[dict[str, Any]], None]], Any]) -> dict[str, Any]:
        """뒤에서 한 장. 화면에서 누른 그림은 한 번에 하나(누르고 또 누르면 409). 모델 도구 · 3D · 영상과는 `heavy_slot` 이 줄 세운다."""
        if not JOB_ID_RE.match(job_id or ""):
            raise ValueError("job_id 가 이상하다")
        with self._ui_lock:
            if self._ui_busy:
                raise GenImageError("busy: 화면에서 누른 그림이 아직 그려지는 중이다")
            self._ui_busy = True
        send = self._stage(job_id)

        def body() -> None:
            try:
                work(send)
            except Exception as exc:  # noqa: BLE001 — 뒤에서 도는 일이라 화면에 실패로 알린다
                send({"gen_id": None, "state": "failed", "error": str(exc)[:300]})
            finally:
                with self._ui_lock:
                    self._ui_busy = False

        threading.Thread(target=body, name="genimage-ui", daemon=True).start()
        return {"ok": True, "started": True, "job_id": job_id}

    def _save_refs(self, raw_refs: list[Any]) -> list[Path]:
        """대기 무대의 참고 사진(base64) → 그림 출력 뿌리 안 `_refs/<시각>/` 에 쓴다. 경로는 받지 않는다."""
        if len(raw_refs) > commands.MAX_REFS:
            raise ValueError(f"참고 사진은 {commands.MAX_REFS}장까지")
        blobs: list[tuple[bytes, str]] = []
        for item in raw_refs:
            text = str((item or {}).get("data_base64") or "") if isinstance(item, dict) else ""
            if len(text) > REF_MAX_BYTES * 4 // 3 + 8:   # 풀기 전에 크기부터(큰 글을 통째로 풀어 메모리를 쓰지 않게)
                raise ValueError("참고 사진은 한 장 15MB 까지")
            try:
                data = base64.b64decode(text, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError("참고 사진을 읽지 못했다") from exc
            if not data or len(data) > REF_MAX_BYTES:
                raise ValueError("참고 사진은 한 장 15MB 까지")
            ext = _ref_ext(data)
            if ext is None:
                raise ValueError("참고 사진은 PNG · JPEG · WebP 만")
            blobs.append((data, ext))
        if not blobs:
            return []
        folder = self.runner.out_root / "_refs" / f"{time.strftime('%Y%m%d_%H%M%S')}_{os.urandom(3).hex()}"
        folder.mkdir(parents=True, exist_ok=True)
        out = []
        for index, (data, ext) in enumerate(blobs, 1):
            path = folder / f"ref_{index}{ext}"
            path.write_bytes(data)
            out.append(path)
        return out

    def draw(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /v1/genimage/draw` — {prompt, shape: square|wide|tall, refs: [{data_base64}], job_id}."""
        ready = self.runner.ready()
        if not ready["ok"]:
            raise GenImageError("not_ready: " + " · ".join(ready["problems"]))
        prompt = " ".join(str(body.get("prompt") or "").split())
        if not prompt:
            raise ValueError("그릴 것을 적어 주세요")
        if len(prompt) > 2000:
            raise ValueError("설명은 2000자까지")
        shape = SHAPES.get(str(body.get("shape") or "square"))
        if shape is None:
            raise ValueError("shape 는 square · wide · tall")
        job_id = str(body.get("job_id") or "")
        if not JOB_ID_RE.match(job_id):
            raise ValueError("job_id 가 이상하다")
        if self._ui_busy:   # 참고 사진을 쓰기 전에 먼저 거절(아래 `_start` 가 잠금 안에서 다시 본다)
            raise GenImageError("busy: 화면에서 누른 그림이 아직 그려지는 중이다")
        refs = self._save_refs(list(body.get("refs") or []))
        return self._start(job_id, lambda send: self.runner.generate(prompt, refs=refs, on_progress=send, **shape))

    def receipt(self, gen_id: str) -> dict[str, Any] | None:
        folder = self.folder(gen_id)
        if folder is None:
            return None
        try:
            return json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def redo(self, gen_id: str, job_id: str) -> dict[str, Any]:
        """같은 글 · 목적 · 크기 · 참고 그림으로 씨앗만 새로. 참고 그림이 사라졌으면 그것 없이(영수증에 남는다)."""
        found = self.receipt(gen_id)
        if not found or not found.get("prompt_given"):
            raise FileNotFoundError("receipt_not_found")
        size = found.get("size")
        shape: dict[str, Any] = {"dims": (int(size[0]), int(size[1]))} if isinstance(size, list) else {"size": int(size or 1024)}
        refs = [Path(r) for r in found.get("refs") or [] if Path(r).is_file()]
        prompt, purpose = str(found["prompt_given"]), str(found.get("purpose") or "plain")
        return self._start(job_id, lambda send: self.runner.generate(prompt, purpose=purpose, refs=refs, on_progress=send, **shape))

    # ── 파일 문(증거 폴더 안만) ─────────────────────────────────────────
    def folder(self, gen_id: str) -> Path | None:
        if not GEN_ID_RE.match(str(gen_id or "")):
            return None
        root = self.runner.out_root.resolve()
        folder = (root / gen_id).resolve()
        if folder.parent != root or not folder.is_dir():
            return None
        return folder

    def file_for(self, gen_id: str, name: str) -> Path | None:
        """그 판 폴더(또는 그 안 `preview/`)에 실제로 있는 그림 하나. 무늬 · 실제 경로 둘 다 본다."""
        folder = self.folder(gen_id)
        if folder is None or not FILE_NAME_RE.match(str(name or "")):
            return None
        for place in (folder, folder / "preview"):
            target = (place / name).resolve()
            if target.parent == place.resolve() and target.is_file():
                return target
        return None

    def image_of(self, gen_id: str) -> Path | None:
        found = self.receipt(gen_id)
        if not found or not found.get("ok") or not found.get("image"):
            return None
        return self.file_for(gen_id, Path(str(found["image"])).name)

    def download(self, gen_id: str) -> dict[str, Any]:
        """다운로드 폴더에 복사(덮어쓰지 않음 · 겹치면 ` (2)`). 저장 대화상자 부품이 앱에 없어서 — 설계 §4."""
        image = self.image_of(gen_id)
        if image is None:
            raise FileNotFoundError("image_not_found")
        target_dir = Path(self.downloads_dir())
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / image.name
        n = 2
        while target.exists():
            target = target_dir / f"{image.stem} ({n}){image.suffix}"
            n += 1
        shutil.copy2(image, target)
        return {"ok": True, "name": target.name, "folder": str(target_dir)}

    def reveal(self, gen_id: str) -> dict[str, Any]:
        from .file_open import reveal_file

        image = self.image_of(gen_id)
        if image is None:
            raise FileNotFoundError("image_not_found")
        return {"ok": bool(reveal_file(image))}
