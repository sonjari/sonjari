"""램 압박 재현 — 남은 램에서 margin GiB 만 남기고 잡아 hold 초 쥐었다 놓는다(계속 만져 램에 붙잡아 둔다).

쓰는 법:
    python scripts/engine_bench/ram_pressure.py [--margin 3] [--hold 15] [--want 0]
    (--want 을 주면 그만큼만 잡는다 · 예: 64GB PC 에서 32GB 손님 흉내 = --want 31.7 --hold 300)

12-08: mmap 적재에서 압박 뒤 처음 보는 글 읽기 초당 3,047 → 466 재현 · none 적재는 28GB 압박 뒤 2,892 · 3,252.
다른 프로그램이 잠깐 버벅일 수 있다 — 대표가 그 PC 를 쓰는 중이면 먼저 묻는다.
"""
from __future__ import annotations

import argparse
import time

import psutil


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--margin", type=float, default=3.0)
    ap.add_argument("--hold", type=float, default=15.0)
    ap.add_argument("--want", type=float, default=0.0)
    args = ap.parse_args()
    avail = psutil.virtual_memory().available / 2**30
    want = args.want or max(0.0, avail - args.margin)
    blocks: list[bytearray] = []
    got = 0.0
    try:
        while got + 0.5 <= want and psutil.virtual_memory().available / 2**30 > args.margin:
            blocks.append(bytearray(512 * 2**20))
            got += 0.5
    except MemoryError:
        print("MemoryError", flush=True)
    print(f"시작 남은 램 {avail:.1f}GB · 잡은 양 {got:.1f}GB · 지금 남은 램 {psutil.virtual_memory().available / 2**30:.1f}GB", flush=True)
    end = time.time() + args.hold
    while time.time() < end:
        for block in blocks:
            block[0] = (block[0] + 1) % 256
            block[len(block) // 2] = 1
        time.sleep(2)
    del blocks
    print("놓음", flush=True)


if __name__ == "__main__":
    main()
