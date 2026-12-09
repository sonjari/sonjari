"""그림 모델(기본 기능) — FLUX.2 klein 4B · sd-cli. 설계 docs/설계_3D3차_전체정리_2026-11-24.ko.md §1-B · §4."""

import re
from collections.abc import Collection

# 라우터와 에이전트가 같은 요청에 같은 그림 도구를 고른다.
IMAGE_REQUEST = re.compile(
    r"(그려\s*(?:줘|주|봐|달라|다오|주세요|줄래)"
    r"|그림\s*(?:을|를|도|좀|하나|한\s*장|\d+\s*장)?\s*(?:만들|그려|생성|뽑아)"
    r"|이미지\s*(?:를|을|좀|하나|한\s*장|\d+\s*장)?\s*(?:만들|생성|그려|뽑아)"
    r"|일러스트\s*(?:를|을|하나)?\s*(?:만들|그려|생성)"
    r"|(?:그림|이미지|사진|일러스트)(?:을|를)?\s*(?:좀\s*)?(?:편집해|수정해|고쳐)"
    r"|\bedit\s+(?:(?:this|that|the|an?|my|attached|reference)\s+)*(?:image|picture|photo|illustration)\b"
    r"|\b(?:draw|generate|create|make)\s+(?:me\s+)?(?:an?\s+)?(?:image|picture|illustration|drawing)\b)",
    re.I,
)


def builtin_image_hint(available: Collection[str]) -> dict[str, str]:
    if "gen_image" in available:
        return {"instruction": "그림 생성·편집은 기본 도구 gen_image를 직접 호출한다. 참조 그림 경로는 refs에 넣는다."}
    return {}
