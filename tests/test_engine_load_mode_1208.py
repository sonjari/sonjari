"""12-08: 낱말 표가 파일 캐시에만 있으면 램 압박에 밀려나 처음 보는 글 읽기가 초당 3,047 → 466.

엔진 명령줄이 표를 엔진 램으로 읽고(load-mode none) 저장점을 묶는지(ctx-checkpoints) 지킨다.
"""
from __future__ import annotations

from pathlib import Path

from alture_jarvis import engine_runtime as er


def _argv(profile):
    return er.engine_argv(Path("llama-server.exe"), Path("m.gguf"), profile, Path("slots"))


def _value(argv, flag):
    return argv[argv.index(flag) + 1]


def _argv_ram(profile, ram_gib):
    return er.engine_argv(Path("llama-server.exe"), Path("m.gguf"), profile, Path("slots"), ram_gib=ram_gib)


def test_model_is_read_into_engine_memory_not_mapped():
    argv = _argv_ram(er.LARGE, 63.7)
    assert _value(argv, "--load-mode") == "none"
    assert _value(argv, "--lazy-mode") == "off"


def test_32gb_pc_reads_into_ram_but_small_ram_stays_mapped():
    # 32GB PC 는 윈도우에서 31.x GiB 로 보인다.
    assert _value(_argv_ram(er.SMALL, 31.8), "--load-mode") == "none"
    # 램 16GB: 표 10.7GB + CPU 전문가를 통째로 쥐면 위험 — 작은 램 설정 하한은 mmap 기준 실측이다.
    assert _value(_argv_ram(er.SMALL, 15.9), "--load-mode") == "mmap"
    assert _value(_argv_ram(er.MEDIUM, 23.9), "--load-mode") == "mmap"


def test_context_checkpoints_are_capped():
    argv = _argv(er.LARGE)
    assert int(_value(argv, "--ctx-checkpoints")) == er.CTX_CHECKPOINTS <= 8
