"""칸 교대 때 엔진 램 캐시에 맡기는 시험 스위치 (2026-12-10 · 설계_모드대기 12절 · 아스트라 검토 2).

맞대기(bench/engine_spec_1209/cache_ab.py): 되살리기 시작부터 이어짐 끝까지 디스크 1.67~1.71초 · 램 0.59~0.64초.
운영 꼬리 · 실패를 재기 전엔 기본 꺼짐. 켜도 램 캐시가 꺼진 엔진(64K · 자동 배치 `--cache-ram 0`)에선 예전 디스크 길.
"""
from alture_jarvis import engine_runtime as er
from alture_jarvis.engine_bridge import EngineBridge


def _bridge(tmp_path, ram_swap):
    b = EngineBridge("http://127.0.0.1:9", tmp_path, "a" * 16, "b1", "f16", 100000, 1, ram_swap=ram_swap)
    calls = []
    b._save = lambda index, wanted=None, metrics=None: calls.append("save")
    b._restore = lambda index, key, metrics=None: calls.append("restore") or 0.0
    return b, calls


def _swaps(b, keys):
    rows = []
    for key in keys:
        row = {}
        with b.lease(key * 32, False, metrics=row):
            pass
        rows.append(row)
    return rows


def test_switch_off_keeps_the_disk_path(tmp_path):
    b, calls = _bridge(tmp_path, False)
    rows = _swaps(b, "kjk")
    assert calls.count("save") == 3 and calls.count("restore") == 3
    assert [r["swap_path"] for r in rows] == ["disk", "disk", "disk"]


def test_switch_on_uses_ram_only_for_fronts_seen_in_this_engine_run(tmp_path):
    """처음 보는 앞부분(재시작 직후 등)은 램 캐시에 없다 — 디스크 예비에서 되살린다. 본 적 있는 앞부분으로 돌아올 때만 램."""
    b, calls = _bridge(tmp_path, True)
    rows = _swaps(b, "kjk")
    assert [r["swap_path"] for r in rows] == ["disk", "disk", "ram"]
    assert calls.count("restore") == 2


def test_switch_defaults_off(monkeypatch):
    monkeypatch.delenv("JARVIS_ENGINE_RAM_SWAP", raising=False)
    assert er.ram_swap_enabled() is False
    monkeypatch.setenv("JARVIS_ENGINE_RAM_SWAP", "1")
    assert er.ram_swap_enabled() is True


def test_only_profiles_that_keep_the_ram_cache_qualify():
    assert er.ram_prompt_cache_on(er.LARGE_ONE_SLOT) is True          # 24GB 운영 · 램 캐시 기본 8GB
    assert er.ram_prompt_cache_on(er.SMALL) is False                  # 12GB 64K · --cache-ram 0
    assert er.ram_prompt_cache_on(er.MEDIUM_FIT) is False             # 자동 배치 · --cache-ram 0
