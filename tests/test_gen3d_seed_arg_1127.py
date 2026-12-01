"""씨앗을 실행기에 넘기는 글자(11-27 마스코트: 새벽 씨앗 3060531862 가 실행기 `(uint32_t)atoi` 에서 2147483647 로 잘려
다른 모양 · 번진 눈이 나옴). 2,147,483,647 을 넘는 씨앗은 같은 32비트 값의 음수 표기로 넘긴다 — 실물 실행기에서 확인:
`--seed -1234435434` → 「generating model with seed 3060531862」."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from alture_jarvis.gen3d.runner import seed_arg


def _as_cli_reads(text: str) -> int:
    """실행기가 읽는 방식 흉내: atoi(32비트 int · 넘치면 INT_MAX 에서 멈춤) 뒤 uint32 로."""
    v = max(min(int(text), 2**31 - 1), -(2**31))
    return int(np.uint32(np.int64(v) & 0xFFFFFFFF))


def test_small_seed_unchanged():
    assert seed_arg(42) == "42"
    assert seed_arg(0) == "0"
    assert seed_arg(2**31 - 1) == str(2**31 - 1)


def test_big_seed_survives_atoi():
    for s in (3060531862, 2**31, 2**32 - 1, 2962758202):
        assert _as_cli_reads(seed_arg(s)) == s
        assert _as_cli_reads(str(s)) != s           # 그대로 넘기면 잘린다(고침 전 꼴)


def test_command_uses_seed_arg():
    import alture_jarvis.gen3d.runner as r
    src = Path(r.__file__).read_text(encoding="utf-8")
    assert 'cmd += ["--seed", seed_arg(job.seed)]' in src
