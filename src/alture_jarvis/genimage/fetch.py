"""그림 모델 받기 — 기본 기능이라 팩이 아니어도 받는다(2026-11-25 · 설계 `docs/설계_그림모델받기_2026-11-25.ko.md`).

- 받는 장치는 팩과 같은 `pack_models.ModelFetcher` 를 한 벌 더 띄운다(이어받기 · 거울 · 해시 · 디스크 셈 · 긴 경로 회피를 다시 안 짠다).
  「팩 id」 자리에는 `genimage` 를 쓴다 — 실제 팩 목록에는 없는 내장 목록이다.
- 받는 자리: `<팩 파일 자리>/tools/genimage/<dir>` (실행기) · `<팩 파일 자리>/models/genimage/<dir>` (무게).
  `genimage_tools.genimage_dirs` 가 이 자리를 본다.
- **이미 있으면 안 받는다:** 영상 팩이 받은 sd-cli · 설정한 모델 폴더(`JARVIS_GENIMAGE_MODELS_DIR`)에 그 역할 파일이 있으면 「설정한 자리에 있음」.
- 허깅페이스는 커밋(revision 40자리)으로 못 박고, 파일 sha256 을 적는다(받은 뒤 대조 · 틀리면 지우고 멈춤).
  11-25 개발 PC 의 실측 파일 셋이 이 커밋의 LFS 해시와 같음을 대조했다(받은 기록 `.cache/huggingface/download/*.metadata`).
- 라이선스(11-25 원문 확인): klein 4B · 풀기(small decoder) — Apache-2.0(BFL 모델 카드 · 비공개 동의 없음),
  글 읽기 Qwen3-4B — Apache-2.0, sd-cli — MIT, CUDA 런타임 — CUDA EULA 부록 A 재배포 파일.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from ..pack_models import ModelFetcher, parse_models

PACK_ID = "genimage"

#: 영상 팩과 같은 실행기 릴리스(같은 파일 · 같은 해시) — 둘 다 받아도 같은 판이다.
_SDCPP_TAG = "master-1104-5dcfa79"

MODELS_RAW: list[dict[str, Any]] = [
    {"id": "sdcpp-cuda-win", "kind": "binary", "platform": "win-x64-cuda", "dir": "sdcpp",
     "source": {"github_release": "leejet/stable-diffusion.cpp", "tag": _SDCPP_TAG, "asset": "sd-master-5dcfa79-bin-win-cuda12-x64.zip"},
     "sha256": "c7132d6f7e36dee6c39d3d51e8970470c615e5c9c8db498d6f73d5c14b4b1f5d", "size": 412309812,
     "license": "MIT", "license_url": "https://github.com/leejet/stable-diffusion.cpp/blob/master/LICENSE", "unpack": True, "required": True},
    {"id": "sdcpp-cudart-win", "kind": "binary", "platform": "win-x64-cuda", "dir": "sdcpp-cudart",
     "source": {"github_release": "leejet/stable-diffusion.cpp", "tag": _SDCPP_TAG, "asset": "cudart-sd-bin-win-cu12-x64.zip"},
     "sha256": "fe20366827d357c00797eebb58244dddab7fd9a348d70090c3871004c320f38d", "size": 563452046,
     "license": "NVIDIA CUDA 런타임 재배포 파일(CUDA EULA 부록 A)", "license_url": "https://docs.nvidia.com/cuda/eula/index.html",
     "unpack": True, "required": True},
    {"id": "klein-4b-q8", "kind": "weights", "dir": "klein",
     "source": {"hf": "leejet/FLUX.2-klein-4B-GGUF", "include": ["flux-2-klein-4b-Q8_0.gguf"],
                "revision": "3b1f5a9dc3abb32238b053aeb3d823c30afdacbd"},
     "sha256": "0bba6951258ec8f92d51114a8fa13e66828297bfff58a738f52729b3ef66fa28", "size": 4300629440,
     "license": "Apache-2.0(원본 black-forest-labs/FLUX.2-klein-4B)", "license_url": "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B",
     "required": True},
    {"id": "klein-text-q8", "kind": "weights", "dir": "klein-text",
     "source": {"hf": "unsloth/Qwen3-4B-GGUF", "include": ["Qwen3-4B-Q8_0.gguf"],
                "revision": "22c9fc8a8c7700b76a1789366280a6a5a1ad1120"},
     "sha256": "eed555233267a33c7e8ee31682762cc7751b3f6d224039086e0e846f05fffa5d", "size": 4280405792,
     "license": "Apache-2.0(원본 Qwen/Qwen3-4B)", "license_url": "https://huggingface.co/Qwen/Qwen3-4B", "required": True},
    {"id": "klein-vae", "kind": "weights", "dir": "klein-vae",
     "source": {"hf": "black-forest-labs/FLUX.2-small-decoder", "include": ["full_encoder_small_decoder.safetensors"],
                "revision": "a3efc24f613ef42d9428af62fdbd6f5fd8856c4a"},
     "sha256": "ea4273f02d1fafbf8e1d1c2cf6018ed8748652eb0bf34f2dd91171f16f15ab62", "size": 249519092,
     "license": "Apache-2.0", "license_url": "https://huggingface.co/black-forest-labs/FLUX.2-small-decoder", "required": True},
    # 맥 메탈 실행기(11-25 맥미니 빌드 · 같은 커밋 5dcfa79 · `-DSD_METAL=ON -DGGML_METAL_EMBED_LIBRARY=ON -DCMAKE_OSX_DEPLOYMENT_TARGET=13.0`
    # · 시스템 프레임워크만 씀). 3D 팩 trellis 메탈과 같이 우리 공개 저장소 릴리스에서 받는다 — **릴리스를 올리기 전에는 맥에서 http_404**.
    # 무게 파일을 먼저 받게 맨 뒤에 둔다(실행기 404 로 9GB 받기가 처음부터 막히지 않게).
    {"id": "sdcpp-metal-mac", "kind": "binary", "platform": "macos-arm64-metal", "dir": "sdcpp-metal",
     "source": {"github_release": "sonjari/sonjari", "tag": "sdcpp-metal-5dcfa79", "asset": "sd-cli-metal-macos-arm64.zip"},
     "sha256": "9769b8097ec533cb5b1562955c7808d942a99b33f18c8957cb9505e11464fe33", "size": 17798370,
     "license": "MIT", "license_url": "https://github.com/leejet/stable-diffusion.cpp/blob/master/LICENSE", "unpack": True, "required": True},
]

MODELS = parse_models(PACK_ID, MODELS_RAW)

#: 무게 칸 id → `genimage.commands.FILE_PATTERNS` 의 역할.
ROLES = {"klein-4b-q8": "klein", "klein-text-q8": "klein_text", "klein-vae": "klein_vae"}


class BuiltinModels:
    """`ModelFetcher` 가 읽는 팩 목록의 꼴(`.packs[id].models`) — 그림 기능 하나만 든다."""

    def __init__(self) -> None:
        self.packs = {PACK_ID: type("GenImageModels", (), {"models": MODELS})()}


def _target_dirs(config: Any) -> list[tuple[Path, dict[str, Any]]]:
    """받기 장치가 실제로 쓰는 칸 자리들(`ModelFetcher.target_dir` 과 같은 규칙) — 새 자리(팩 파일 자리)와 옛 자리(데이터 폴더)."""
    data = Path(config.data_dir)
    root = Path(getattr(config, "pack_files_dir", "") or data)
    out = []
    for model in MODELS:
        base = "tools" if model["kind"] == "binary" else "models"
        for home in dict.fromkeys([root, data]):
            out.append(((home / base / PACK_ID / model["dir"]), model))
    return out


def _resolved(path: Path) -> Path:
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path).absolute()


def trust_filter(config: Any) -> Callable[[Path], bool]:
    """파일 하나를 「있음」으로 믿어도 되나 — 러너 · 받기 카드가 **같은 것**을 쓴다(11-26 밤 · `runner.locate`).

    받기 장치의 칸 자리(`<자리>/tools|models/genimage/<dir>`) 안 파일은 `.ready.json`(해시 대조 끝 · 지문 맞음)이 있을 때만 믿는다 —
    받는 중 · 대조 전 파일로 굽지 않게. 그 밖의 자리(사람이 둔 자리 · 영상 팩 실행기 · 설정한 모델 폴더)는 파일이 있으면 믿는다.
    """
    from ..pack_models import READY_FILE, _fingerprint

    targets = [(_resolved(folder), model) for folder, model in _target_dirs(config)]

    def ok(path: Path) -> bool:
        here = _resolved(path)
        for folder, model in targets:
            if here == folder or folder in here.parents:
                try:
                    data = json.loads((folder / READY_FILE).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return False
                return isinstance(data, dict) and data.get("fingerprint") == _fingerprint(model)
        return True

    return ok


def _inside_targets(config: Any, path: Path) -> bool:
    here = _resolved(path)
    return any(here == folder or folder in here.parents for folder in (_resolved(f) for f, _m in _target_dirs(config)))


def locate_for(config: Any, *, platform: str | None = None) -> dict[str, Any]:
    """이 설정에서 그림 기능이 쓸 실행기 · 모델 — `runner.locate` 를 같은 자리 목록 · 같은 믿음 판정으로 부른다."""
    from ..genimage_tools import genimage_dirs
    from .runner import locate

    here = platform or sys.platform
    bins, roots = genimage_dirs(config)
    return locate(bins, roots, trusted=trust_filter(config), exe_name=exe_name(here), need_cudart=needs_cudart(here))


def needs_cudart(platform: str | None = None) -> bool:
    """윈도우 CUDA 실행기만 CUDA 런타임이 따로 있어야 뜬다(맥 메탈은 시스템 프레임워크만)."""
    return (platform or sys.platform).startswith("win")


def configured_finder(config: Any, *, platform: str | None = None) -> Callable[[str, dict[str, Any]], Path | None]:
    """받기 카드의 「이미 있음」 — 러너와 **같은 판정**(`locate_for`)이 찾은 자리.

    찾은 자리가 받기 장치 자신의 칸이면 None(그 칸은 `.ready.json` 으로 「받음」이 된다 · 같은 답 「있음」).
    11-26 밤 대표 PC: 손으로 둔 `data/models/genimage`(정션 → D:/models/genimage)를 「자기 자리」로 보고 통째로 빼서
    러너는 찾고 카드는 「없다 · 받을까요」였다 — 이제 자기 자리 판정은 칸 폴더(`<dir>`) 단위다.
    """
    here = platform or sys.platform

    def find(pack_id: str, model: dict[str, Any]) -> Path | None:
        if pack_id != PACK_ID:
            return None
        found = locate_for(config, platform=here)
        model_id = str(model.get("id") or "")
        if model.get("kind") == "binary":
            if model_id.startswith("sdcpp-cudart"):
                place = found["cudart"] if needs_cudart(here) else None
            else:
                place = found["exe"].parent if found["exe"] is not None else None
        else:
            role = ROLES.get(model_id)
            hit = found["files"].get(role) if role else None
            place = hit.parent if hit is not None else None
        if place is None or _inside_targets(config, place):
            return None
        return place

    return find


def exe_name(platform: str | None = None) -> str:
    """sd-cli 실행기 이름 — 윈도우만 `.exe`(맥 메탈 빌드는 확장자 없음)."""
    return "sd-cli.exe" if (platform or sys.platform).startswith("win") else "sd-cli"


def make_fetcher(config: Any, **kwargs: Any) -> ModelFetcher:
    return ModelFetcher(BuiltinModels(), Path(config.data_dir), mirror_dir=getattr(config, "model_mirror", "") or None,
                        root=getattr(config, "pack_files_dir", "") or None,
                        configured=kwargs.pop("configured", None) or configured_finder(config), **kwargs)


__all__ = ["MODELS", "MODELS_RAW", "PACK_ID", "ROLES", "BuiltinModels", "configured_finder", "exe_name", "locate_for",
           "make_fetcher", "needs_cudart", "trust_filter"]
