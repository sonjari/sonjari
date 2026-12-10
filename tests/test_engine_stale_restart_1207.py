"""느린 상태로 굳은 엔진을 쉴 때 다시 띄운다 (2026-12-07).

같은 엔진이 09:05 뒤 앞부분 읽기 초당 2,700→650 으로 굳었다(다른 일 없이 재도 650 · 다시 띄우자 3,500).
판정은 **혼자 돈** 차가운 큰 읽기 마지막 둘이 이 엔진 최고 속도의 1/3 아래일 때만. 겹친 읽기 · 한 번만 느림 · 최고 속도 모름은 걸리지 않는다.
"""
from unittest.mock import Mock

from alture_jarvis import engine_runtime as er
from alture_jarvis.config import JarvisConfig
from alture_jarvis.engine_bridge import EngineBridge


def bridge(tmp_path):
    return EngineBridge("http://127.0.0.1:9", tmp_path, "a" * 16, "b1", "f16", 262144, 3)


def read(b, start, seconds, tokens=24000):
    b._busy_span(start, start + seconds, (tokens, seconds))


def test_two_alone_slow_reads_after_a_fast_one_are_stale(tmp_path):
    b = bridge(tmp_path)
    read(b, 0, 8)        # 3,000
    read(b, 100, 37)     # 650
    read(b, 200, 37)     # 650
    assert b.stale_reads() is True


def test_one_slow_read_is_not_enough(tmp_path):
    # 쉬다가 처음 읽기만 느리고 다음은 빠른 꼴(12-07 아침 05:52 → 05:54)은 굳은 것이 아니다.
    b = bridge(tmp_path)
    read(b, 0, 8)
    read(b, 100, 37)
    read(b, 200, 8)
    assert b.stale_reads() is False
    read(b, 300, 37)
    assert b.stale_reads() is False


def test_overlapped_slow_reads_do_not_count(tmp_path):
    # 다른 칸 읽기 · 저장과 겹친 읽기는 나눠 쓰느라 느린 것이 정상이다(12-07 19:06 둘째 측정 1,135 = 데우기와 겹침).
    b = bridge(tmp_path)
    read(b, 0, 8)
    read(b, 100, 37)
    b._busy_span(110, 115)          # 같은 때 다른 칸 일
    read(b, 200, 37)
    b._busy_span(230, 240)          # 저장
    assert b.stale_reads() is False


def test_unknown_best_never_judges(tmp_path):
    b = bridge(tmp_path)
    read(b, 0, 100)                 # 240 — 이 엔진 최고가 바닥보다 낮다
    read(b, 200, 400)
    read(b, 700, 400)
    assert b.stale_reads() is False


def test_receipt_feeds_only_cold_big_reads(tmp_path):
    b = bridge(tmp_path)
    # llama.cpp 의 prompt_n 은 「새로 읽은 몫」 · cache_n 은 기억에서 꺼낸 몫(12-09 운영 실측 34 = 21 + 13).
    b.receipt({"_upstream_mono": 1.0, "status": "ok", "prompt_n": 1000, "cache_n": 29000, "prefill_s": 0.5})
    b.receipt({"_upstream_mono": 2.0, "status": "skipped", "prompt_n": 30000, "cache_n": 0, "prefill_s": 1.0})
    assert b.best_read_rate == 0.0 and len(b.spans) == 2
    b.receipt({"_upstream_mono": 3.0, "status": "ok", "prompt_n": 24000, "cache_n": 0, "prefill_s": 8.0})
    assert b.best_read_rate == 3000.0
    assert "_upstream_mono" not in (tmp_path / "engine_calls.jsonl").read_text(encoding="utf8")


def test_big_read_on_a_deep_conversation_still_counts(tmp_path, monkeypatch):
    """12-10: 새로 읽은 몫은 prompt_n 그대로다. 예전 셈(prompt_n − cache_n)은 기억 몫이 크면 음수가 되어
    운영 영수증 2,798건 중 2,337건에서 음수 · 큰 읽기 203건을 판정에서 놓쳤다(12-04 23:50 · 9,169토큰 23.5초 · 기억 75,214)."""
    from alture_jarvis import engine_bridge
    ends = iter([9.0, 44.0, 85.0])   # 영수증마다 끝 시각 — 세 읽기가 서로 겹치지 않게
    monkeypatch.setattr(engine_bridge.time, "monotonic", lambda: next(ends))
    b = bridge(tmp_path)
    b.receipt({"_upstream_mono": 1.0, "status": "ok", "prompt_n": 24000, "cache_n": 0, "prefill_s": 8.0})
    b.receipt({"_upstream_mono": 20.0, "status": "ok", "prompt_n": 9169, "cache_n": 75214, "prefill_s": 23.5})
    b.receipt({"_upstream_mono": 60.0, "status": "ok", "prompt_n": 9500, "cache_n": 80000, "prefill_s": 24.0})
    assert [s[2][0] for s in b.spans if s[2]] == [24000, 9169, 9500]
    assert b.stale_reads() is True


def test_monitor_relaunches_a_stale_engine_only_when_idle_and_not_as_a_failure(tmp_path, monkeypatch):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    clock = 0

    def tick(_):
        nonlocal clock
        clock += 1
        return clock > 50       # 50초 안에 안 나가면 멈춤(= 다시 띄우지 않음)

    monkeypatch.setattr(er.time, "monotonic", lambda: clock)
    monkeypatch.setattr(svc.stop_event, "wait", tick)
    svc.child = Mock(**{"poll.return_value": None})
    svc.bridge = Mock(**{"ready.return_value": True, "stale_reads.return_value": True, "best_read_rate": 3000.0})
    svc.can_probe = lambda: clock >= 20
    # 실패 문구가 아니라 None — `_run` 이 저장하고 같은 설정으로 다시 띄운다(실패면 옛 모델로 내려앉는다)
    assert svc._monitor(er.LARGE, lambda: False) is None
    assert clock == 20 and svc.stale_restarts == 1
    # 30분 안에는 다시 하지 않는다
    clock = 30
    assert svc._monitor(er.LARGE, lambda: False) is None and svc.stale_restarts == 1 and clock == 51


def test_the_24gb_profile_keeps_card_headroom_with_q8_memory():
    # 12-07 저녁 대표 「D로 하자」 — f16 이면 3090 에서 23.5GB(넘침 문턱 약 24.2GB 바로 아래) · q8_0 이면 21.1GB 로 읽기 속도 그대로
    assert er.LARGE.kv == "q8_0" and er.LARGE.context == 262144 and er.LARGE.slots == 3
    argv = er.engine_argv("x", "m", er.LARGE, "slots")
    assert argv[argv.index("-ctk") + 1] == "q8_0" and argv[argv.index("-ctv") + 1] == "q8_0"


def test_a_mock_bridge_without_the_signal_is_left_alone(tmp_path, monkeypatch):
    svc = er.EngineService(JarvisConfig(data_dir=tmp_path))
    clock = 0

    def tick(_):
        nonlocal clock
        clock += 1
        return clock > 30

    monkeypatch.setattr(er.time, "monotonic", lambda: clock)
    monkeypatch.setattr(svc.stop_event, "wait", tick)
    svc.child = Mock(**{"poll.return_value": None})
    svc.bridge = Mock(**{"ready.return_value": True})   # stale_reads() 는 Mock(참 같은 값) — `is True` 가 아니다
    svc.can_probe = lambda: True
    svc._monitor(er.LARGE, lambda: False)
    assert svc.stale_restarts == 0
