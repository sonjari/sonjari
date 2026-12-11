"""커밋 여유에 「윈도우가 페이지 파일을 늘려 줄 몫」을 더한다 (2026-12-10 · 지인 PC 램 64GB · RTX 5080 「커밋 여유 부족」).

예전 셈은 「지금 한도 − 지금 예약」뿐이라, 가상 메모리가 자동 관리라 실제로는 켜질 PC 도 막았다.
"""
from types import SimpleNamespace

from alture_jarvis import engine_runtime as er

GIB = 1024**3


def _disk(free_gib, total_gib=1000):
    return lambda _path: SimpleNamespace(free=free_gib * GIB, total=total_gib * GIB)


def test_registry_values_are_parsed():
    assert er.parse_paging_files(["?:\\pagefile.sys"])[0][1] is None
    assert er.parse_paging_files(["C:\\pagefile.sys 0 0"]) == [("C:", None)]
    assert er.parse_paging_files(["d:\\pagefile.sys 98304 98304"]) == [("d:", 98304)]
    assert er.parse_paging_files(["C:\\pagefile.sys 4096 8192", "D:\\pagefile.sys 0 0"]) == [("C:", 8192), ("D:", None)]
    assert er.parse_paging_files([""]) == [] and er.parse_paging_files("") == []


def test_system_managed_grows_to_three_times_ram_within_disk():
    # 램 64GB · 지금 페이지 파일 4GB · 자동 관리 → 최대 192GB 이지만 드라이브 1/8(125GB)과 빈자리(200−10)에 묶인다
    grow = er.pagefile_growth_gib(64, 4, entries=[("C:", None)], disk_usage=_disk(200))
    assert round(grow) == 121                        # min(125 − 4, 190)
    assert round(er.pagefile_growth_gib(64, 4, entries=[("C:", None)], disk_usage=_disk(30))) == 20   # 빈자리 30 − 10


def test_fixed_size_grows_only_to_its_maximum():
    assert round(er.pagefile_growth_gib(64, 4, entries=[("C:", 8192)], disk_usage=_disk(500))) == 4
    assert er.pagefile_growth_gib(64, 8, entries=[("C:", 8192)], disk_usage=_disk(500)) == 0.0


def test_no_page_file_adds_nothing():
    assert er.pagefile_growth_gib(64, 0, entries=[], disk_usage=_disk(500)) == 0.0
    assert er.pagefile_growth_gib(64, 0, entries=None, disk_usage=_disk(500)) >= 0.0  # 레지스트리 못 읽어도 터지지 않음


def test_pagefile_state_for_the_screen_hint():
    assert er.pagefile_state([]) == "off"
    assert er.pagefile_state([("C:", 8192)]) == "fixed"
    assert er.pagefile_state([("C:", 8192), ("D:", None)]) == "auto"


def test_customer_screen_never_gets_internal_source_paths():
    """12-10 지인 PC 사진: 「측정 출처」에 D:\\models\\qwen4\\... 와 내부 문서 이름이 보였다. 화면 응답엔 출처를 싣지 않는다."""
    from alture_jarvis.model_catalog import CATALOG

    assert all(m.public()["sources"] == [] for m in CATALOG)
    assert any(m.sources for m in CATALOG)          # 추적용 기록은 코드에 남아 있다


def test_a_blocked_customer_passes_once_growth_counts(monkeypatch):
    """5080(16GB) 첫 후보는 커밋 16GB 가 필요하다. 지금 여유 9GB 라도 자동 관리로 늘릴 몫이 있으면 막지 않는다."""
    first = er.profiles_for(16303)[0]
    assert er.profile_problem(first, 16303, 0, 30.0, 9.0) == "commit"
    room = 9.0 + er.pagefile_growth_gib(64, 4, entries=[("C:", None)], disk_usage=_disk(200))
    assert er.profile_problem(first, 16303, 0, 30.0, room) is None
