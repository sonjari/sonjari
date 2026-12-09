"""그림 모델(기본 기능 · 팩 아님 · 2026-11-24 대표) — FLUX.2 klein 4B 를 `sd-cli` 로.

실측 줄(시험 `test_genimage_1124.py` 가 인자를 하나씩 대조한다): `D:\\takhi_3d\\run_edit.ps1` · `D:\\takhi_3d\\mat\\run_char.ps1`
(11-24 · 3060 · 4단계 · 1024² · 한 장 14~28초 · `--offload-to-cpu`).

- 글 → 그림: 참조 그림 없이 `-p` 만.
- 편집(참조 그림): `-r 그림` 을 여러 번(사람 사진을 깨끗한 제품 사진으로 · 같은 개체 유지).
- 「3D 용 그림」(for_3d): 3D 생성기가 깨끗하게 굽는 꼴로 감싼다 — 3/4 각도 · 몸 전체 · 매끈한 장난감 재질 · 잔무늬 없음 · 흰 바탕.
  근거: 11-24 실험기록 §12 · §13(줄무늬가 모양으로 샌다 · 구름 고양이는 깨끗).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

#: 역할 → 파일 이름 무늬(대소문자 무시 · 모델 폴더 아래 두 칸까지).
FILE_PATTERNS: dict[str, tuple[str, ...]] = {
    "klein": ("flux-2-klein-4b*.gguf",),
    "klein_text": ("Qwen3-4B*.gguf",),
    "klein_vae": ("full_encoder_small_decoder*.safetensors", "flux2*vae*.safetensors", "flux-2*vae*.safetensors"),
}
NEEDS = ("klein", "klein_text", "klein_vae")
SIZES = (512, 768, 1024)
#: 정사각형이 아닌 크기(뮤비 장면 첫 그림 · 11-25) — 영상 화면비의 약 두 배 · 16 배수. 1664×960 은 3060 에서 33초(n=1).
WIDE_SIZES = ((1664, 960), (960, 1664))
STEPS = 4
MAX_REFS = 3
#: 화면 계기판에 적는 모델 이름(파일 이름 대신).
MODEL_LABEL = "FLUX.2 klein 4B"
#: 걸음마다 중간 그림(11-26 무대 「현상」). `proj` = 잠재 공간을 색으로 바로 비춤 — 3060 1024² 실측 값 0초(13.6 대 13.5초) ·
#: `vae` 는 걸음마다 다시 풀어 약 30% 느려짐(17.6초). 설계 `docs/설계_그림무대_현상_2026-11-26.ko.md` §0.
PREVIEW_METHOD = "proj"

#: 3D 용 그림 틀 — {subject} 에 사람의 말(영어로 옮긴 것)이 들어간다. 바꾸면 실험기록에 근거를 남긴다.
FOR_3D_TEMPLATE = (
    "A single {subject}, shown as a collectible figurine. Whole object in frame and centered, seen from a three-quarter view "
    "(turned about 35 degrees) so the front and one side are both visible. Smooth matte vinyl toy material, simple clean shapes, "
    "no fur texture, no fine surface patterns, no text. Plain pure white background, soft even studio lighting, sharp focus."
)


def missing(files: dict[str, Path]) -> list[str]:
    return [role for role in NEEDS if role not in files]


def prompt_for(prompt: str, purpose: str) -> str:
    text = " ".join(str(prompt or "").split())
    if not text:
        raise ValueError("prompt 가 비었다")
    if purpose == "for_3d":
        return FOR_3D_TEMPLATE.format(subject=text)
    if purpose != "plain":
        raise ValueError("purpose 는 plain · for_3d")
    return text


def build(exe: Path, files: dict[str, Path], *, prompt: str, out: Path, size: int = 1024, seed: int = 1,
          refs: list[Path] | None = None, dims: tuple[int, int] | None = None, preview: Path | None = None) -> list[str]:
    """한 장의 명령줄. 인자 순서는 실측 줄과 같다(참조 그림 `-r` 은 `-p` 앞). dims = (폭, 높이) 면 size 대신.

    preview = 걸음마다 중간 그림을 쓸 자리(`%03d` 번호 무늬) — 주면 `--preview proj` 를 실측 줄 뒤(참조 그림 앞)에 붙인다."""
    lack = missing(files)
    if lack:
        raise ValueError(f"모델 파일이 없다 — {', '.join(lack)}")
    if dims is not None:
        square = dims[0] == dims[1] and dims[0] in SIZES
        if tuple(dims) not in (*WIDE_SIZES,(2048,1024)) and not square:
            raise ValueError(f"dims 는 {list(WIDE_SIZES)} 또는 정사각형 {list(SIZES)} 가운데")
        width, height = dims
    elif size not in SIZES:
        raise ValueError(f"size 는 {list(SIZES)} 가운데")
    else:
        width = height = size
    refs = list(refs or [])
    if len(refs) > MAX_REFS:
        raise ValueError(f"참조 그림은 {MAX_REFS}장까지")
    cmd = [str(exe), "--diffusion-model", str(files["klein"]), "--vae", str(files["klein_vae"]),
           "--llm", str(files["klein_text"]), "--cfg-scale", "1.0", "--steps", str(16 if files["klein"].name.lower().startswith("flux3-") else STEPS),
           "-W", str(width), "-H", str(height), "--seed", str(int(seed)), "--offload-to-cpu"]
    if preview is not None:
        cmd += ["--preview", PREVIEW_METHOD, "--preview-path", str(preview), "--preview-interval", "1"]
    for ref in refs:
        cmd += ["-r", str(ref)]
    cmd += ["-p", prompt, "-o", str(out)]
    return cmd


def model_block(files: dict[str, Path]) -> dict[str, Any]:
    third = files.get("klein",Path("?")).name.lower().startswith("flux3-")
    return {"name": files.get("klein", Path("?")).name, "text_encoder": files.get("klein_text", Path("?")).name,
            "license": "설치된 FLUX 3 Klein 모델 카드 참조" if third else "FLUX.2 klein 4B — Apache-2.0(11-24 실험기록 §2) · 글 읽기 Qwen3-4B — Apache-2.0",
            "vae": files.get("klein_vae", Path("?")).name, "vae_license": "확인 전(출처 · 라이선스 원문 대조 필요 — 제품에 넣기 전)",
            "runner": "stable-diffusion.cpp sd-cli", "steps": 16 if third else STEPS}
