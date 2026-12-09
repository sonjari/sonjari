"""하네스가 접어 「일부」로 끝난 판에 「이어서 더 하기」 (2026-12-09 대표 「걸음 상한으로 끊지 말고 · 답답하면 사용자가 참여」).

운영 2,510판에서 하네스가 접은 161판의 91%가 「일부」였다. 판 도중에 멈추지 않고, 끝난 뒤 단추 하나로 이어 간다.
"""

from __future__ import annotations

import pytest

from alture_jarvis.plan import is_continuation as plan_is_continuation
from alture_jarvis.runtime import harness_wrapped_partial


def _trace(stop: str, state: str) -> dict:
    return {"verification": {"stop_reason": stop, "completion_state": state}}


@pytest.mark.parametrize("stop", ["wrapped_up:no_progress_for_remaining_goal", "wrapped_up:no_progress", "step_cap",
                                  "wrapped_up:autonomous_step_cap", "wrapped_up:time_budget"])
def test_harness_wraps_that_ended_partial_get_the_button(stop: str) -> None:
    assert harness_wrapped_partial(_trace(stop, "partial")) is True


@pytest.mark.parametrize("stop,state", [
    ("model_done", "partial"),            # 모델이 스스로 끝냄 — 단추가 아니라 판정 · 답이 말한다
    ("wrapped_up:goal_met", "partial"),   # 다 채워 마무리
    ("step_cap", "complete"),             # 다 했으면 이을 것이 없다
    ("wrapped_up:pack_handed_off", "unmeasured"),
])
def test_other_endings_do_not(stop: str, state: str) -> None:
    assert harness_wrapped_partial(_trace(stop, state)) is False


def test_no_trace_no_button() -> None:
    assert harness_wrapped_partial(None) is False and harness_wrapped_partial({}) is False


@pytest.mark.parametrize("say", ["이어서 해줘", "continue"])
def test_what_the_button_says_is_read_as_a_continuation(say: str) -> None:
    assert plan_is_continuation(say)
