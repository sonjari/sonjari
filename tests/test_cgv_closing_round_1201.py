"""12-01 대표 CGV 판(a0e4319d) — 바닥선 「대상 1개 읽기」로 목표 달성이 켜진 뒤 조사형 3걸음만 받아 극장 고르기 도중 잘림."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from alture_jarvis import agent, promise_gate
from alture_jarvis.promise_gate import _GOAL_MET_CLOSING_STEPS, _GOAL_MET_CLOSING_STEPS_MANIPULATION, operating_screen_lately


def _s(tool: str, ok: bool = True) -> dict:
    return {"tool": tool, "ok": ok, "arguments": {}, "evidence": {}}


def test_the_cgv_run_was_operating_the_screen_when_the_floor_was_met() -> None:
    # 그 판의 앞 15걸음 그대로(운영 기록 agent_trace.steps 0~14): 극장 찾기 칸에 「여수」 → 고르기 → 극장 페이지.
    tools = ["browser_open", "browser_open", "browser_snapshot", "browser_click", "browser_snapshot", "browser_click",
             "browser_find", "browser_open", "browser_click", "browser_snapshot", "browser_fill", "browser_click",
             "browser_snapshot", "browser_click", "browser_extract"]
    assert operating_screen_lately([_s(t) for t in tools])
    assert promise_gate.goal_met_closing_steps(SimpleNamespace(agent_autonomous_max_steps=48), [_s(t) for t in tools]) == 8


def test_a_research_tail_is_not_operating_the_screen() -> None:
    # 조사형 꼬리(열기 · 읽기 · 찾기만)는 3걸음 그대로 — 11.7분 꼬리 막이를 풀지 않는다.
    tools = ["browser_search", "browser_open", "browser_extract", "browser_open", "browser_read", "browser_find"]
    assert not operating_screen_lately([_s(t) for t in tools])
    # 오래전 클릭 하나는 「방금 하던 일」이 아니다.
    assert not operating_screen_lately([_s("browser_click")] + [_s("browser_open"), _s("browser_extract")] * 3)
    # 실패한 클릭만 있었으면 조작 중으로 치지 않는다.
    assert not operating_screen_lately([_s("browser_open"), _s("browser_click", ok=False), _s("browser_extract")])


@pytest.mark.parametrize("step", [
    _s("browser_click"), {**_s("browser_press"), "arguments": {"key": "Escape"}},
    _s("browser_fill", ok=False), {**_s("browser_pick_suggestion"), "evidence": {"verified": False}},
])
def test_only_successful_value_entry_qualifies(step) -> None:
    assert not operating_screen_lately([step])


@pytest.mark.parametrize(("reads", "expected"), [(5, True), (6, False)])
def test_entry_window_counts_all_steps(reads, expected) -> None:
    steps = [_s("browser_fill")] + [_s("browser_read", ok=False)] * reads
    assert operating_screen_lately(steps) is expected


@pytest.mark.parametrize(("room", "expected"), [(0, 3), (2, 3), (3, 3), (5, 5), (8, 8), (12, 8)])
def test_closing_round_uses_only_spare_capacity_above_three(room, expected) -> None:
    config = SimpleNamespace(agent_autonomous_max_steps=room + 1)
    assert promise_gate.goal_met_closing_steps(config, [_s("browser_fill")]) == expected


def test_the_loop_gives_the_manipulation_closing_round_when_operating() -> None:
    assert _GOAL_MET_CLOSING_STEPS == 3 and _GOAL_MET_CLOSING_STEPS_MANIPULATION == 8
    source = inspect.getsource(agent)
    head = source[source.index("if why == \"goal_met\" and not goal_met_closing_used"):]
    head = head[: head.index("step_limit = len(steps) + closing_steps")]
    assert "closing_steps = goal_met_closing_steps(self.config, steps)" in head
