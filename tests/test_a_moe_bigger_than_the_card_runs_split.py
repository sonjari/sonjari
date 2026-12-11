"""카드보다 큰 MoE 모델은 램과 나눠 돌린다 — 속도가 쓸 만할 때만 (2026-12-05 대표).

## 무슨 일이 있었나

개발 PC(3090 24GB) 모델 고르개에 직접 받은 「Qwen 4 35B-A3B 26.8GB」가 「이 PC 에 쓸 수 있는 23.5GB 를 넘습니다」로
**눌리지도 않았다.** 대표: 「CPU 로 돌아도 초당 토큰이 좀 괜찮으면 그냥 하는 방식이 맞다 · 지금은 VRAM 기준으로만 막는다」.

고르개만 풀면 끝이 아니었다 — 적용(`apply_tag`)이 「GPU 에 다 안 올라감」이면 창을 128K → 64K → 32K 로 줄여 가며
재다 끝내 거절한다. 카드보다 큰 모델은 창을 줄여도 안 들어간다.

## 규칙

- 고르개: MoE(파일 머리의 전문가 수 > 1)이고 넘치는 몫 + 4GB 가 전체 램 안이면 **누를 수 있게** + 한 줄 안내(`note`).
- 밀집 모델은 그대로 막는다 — 램으로 가면 초당 6토큰 안팎(`ram_boost` 머리말 실측).
- 적용: 램과 나눠 한 번 올려 재고, 초당 `SPLIT_MIN_TOKENS_PER_SEC` 이상이면 받는다 · 못 미치면 `split_too_slow` 로 거절.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from alture_jarvis import ram_boost
from alture_jarvis.config import JarvisConfig
from alture_jarvis.model_setup import SetupService, read_selection

PROFILE = {
    "gpus": [{"name": "NVIDIA GeForce RTX 3090", "vram_total_gb": 24.0, "integrated": False,
              "display_active": False, "vendor": "NVIDIA", "backend": "cuda"}],
    "ollama": {"reachable": True, "version": "0.35", "installed": [], "vulkan_enabled": False},
}
GB = 2**30
BIG_MOE, BIG_DENSE = "qwen4:35b-a3b", "dense-big:32b"
SIZES = {BIG_MOE: 26.8, BIG_DENSE: 26.0}
INFO = {BIG_MOE: {"qwen4moe.expert_count": 128, "qwen4moe.block_count": 48},
        BIG_DENSE: {"llama.block_count": 64}}


class Rig:
    """카드보다 큰 모델 둘(MoE · 밀집)을 받아 둔 PC. 올리면 GPU 에 `share` 만큼, 초당 `tps` 토큰."""

    def __init__(self, share: float = 0.8, tps: float = 25.0) -> None:
        self.share, self.tps = share, tps
        self.calls: list[dict[str, Any]] = []
        self.current = ""

    def post(self, url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        if url.endswith("/api/show"):
            return {"capabilities": ["completion", "tools"], "model_info": INFO[body["model"]]}
        self.calls.append(dict(body))
        if body.get("keep_alive") == 0:
            self.current = ""
            return {}
        self.current = str(body.get("model") or "")
        return {"response": "1, 2, 3", "eval_count": int(self.tps * 4), "eval_duration": 4_000_000_000}

    def get(self, url: str) -> dict[str, Any]:
        if url.endswith("/api/ps"):
            if not self.current:
                return {"models": []}
            size = int(SIZES[self.current] * GB)
            return {"models": [{"name": self.current, "size": size, "size_vram": int(size * self.share)}]}
        return {"models": [{"name": n, "size": int(gb * GB), "digest": n} for n, gb in SIZES.items()]}

    def stream(self, url: str, body: dict[str, Any]):
        yield {"status": "success"}


@pytest.fixture()
def ram(monkeypatch: pytest.MonkeyPatch):
    def set_total(gb: float | None) -> None:
        monkeypatch.setattr(ram_boost, "ram_total_gb", lambda: gb)
    set_total(64.0)
    return set_total


def _service(tmp_path: Path, rig: Rig, monkeypatch: pytest.MonkeyPatch) -> SetupService:
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    config.model_roles = {"chat": "qwen3.5:9b", "vision": "qwen3.5:9b"}
    service = SetupService(config, post=rig.post, get=rig.get, stream=rig.stream)
    service._reread_sec = 0  # type: ignore[attr-defined]
    monkeypatch.setattr(service, "profile", lambda **_: PROFILE)
    return service


def _rows(service: SetupService) -> dict[str, dict[str, Any]]:
    return {row["tag"]: row for row in service.picker("chat")["models"]}


# ── 고르개 ───────────────────────────────────────────────────────────────────
def test_a_moe_bigger_than_the_card_can_be_picked(tmp_path, monkeypatch, ram) -> None:
    row = _rows(_service(tmp_path, Rig(), monkeypatch))[BIG_MOE]
    assert row["blocked"] == "" and row["fits"] is True, row
    assert row["spill_possible"]


def test_a_dense_model_bigger_than_the_card_can_be_picked(tmp_path, monkeypatch, ram) -> None:
    row = _rows(_service(tmp_path, Rig(), monkeypatch))[BIG_DENSE]
    assert row["spill_possible"] and not row["blocked"], row


def test_a_ram_estimate_is_advisory_until_an_actual_load(tmp_path, monkeypatch, ram) -> None:
    ram(4.0)  # 넘치는 몫 + 여유 4GB 가 4GB 램에 안 들어간다
    row = _rows(_service(tmp_path, Rig(), monkeypatch))[BIG_MOE]
    assert row["spill_possible"] and not row["blocked"], row


def test_unknown_ram_allows_an_actual_load(tmp_path, monkeypatch, ram) -> None:
    """Loading the model resolves an unknown memory estimate."""
    ram(None)
    assert not _rows(_service(tmp_path, Rig(), monkeypatch))[BIG_MOE]["blocked"]


# ── 적용 ────────────────────────────────────────────────────────────────────
def test_a_split_moe_that_runs_fast_enough_is_applied_without_shrinking(tmp_path, monkeypatch, ram) -> None:
    rig = Rig(share=0.8, tps=25.0)
    service = _service(tmp_path, rig, monkeypatch)
    result = service.apply_tag(BIG_MOE, 65536)
    assert result["ok"], result
    saved = read_selection(service.config.data_dir)
    assert (saved["chat_model"], saved["num_ctx"]) == (BIG_MOE, 65536)
    tried = [c for c in rig.calls if c.get("prompt") and c.get("keep_alive") != 0]
    assert len(tried) == 1, "카드보다 큰 모델인데 창을 줄여 가며 다시 쟀다"
    assert result["spill"]["gpu_share"] == pytest.approx(0.8)


def test_slow_but_successful_split_model_is_kept(tmp_path, monkeypatch, ram) -> None:
    rig = Rig(share=0.8, tps=ram_boost.SPLIT_MIN_TOKENS_PER_SEC - 3)
    service = _service(tmp_path, rig, monkeypatch)
    result = service.apply_tag(BIG_MOE, 65536)
    assert result["ok"] and result["spill"]["gpu_share"] == pytest.approx(0.8), result
    assert read_selection(service.config.data_dir)["chat_model"] == BIG_MOE


def test_a_big_dense_model_runs_with_cpu_spill(tmp_path, monkeypatch, ram) -> None:
    result = _service(tmp_path, Rig(share=0.8, tps=40.0), monkeypatch).apply_tag(BIG_DENSE, 32768)
    assert result["ok"] and result["spill"]["gpu_share"] == pytest.approx(0.8), result
