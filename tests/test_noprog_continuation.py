from types import SimpleNamespace

import pytest

from alture_jarvis.agent import BrowserAgent, _step_evidence
from alture_jarvis.evidence import record_for
from alture_jarvis.plan import Requirement


URL = "https://example.test/article"
FIRST = " ".join(f"첫 단락의 항목 {i}에 대한 설명" for i in range(140))
SECOND = " ".join(f"다음 장의 표본 {i}에서 확인한 수치" for i in range(140))


def read(text, *, tool="browser_read", arguments=None, **fields):
    result = {"url": URL, "action": "read" if tool == "browser_read" else "extracted",
              "char_count": len(text), "text": text, **fields}
    return {"tool": tool, "ok": True, "arguments": arguments or {},
            "evidence": _step_evidence(result, tool),
            "evidence_record": record_for(tool, result, step=1, ok=True).to_dict()}


def wait():
    return {"tool": "browser_wait", "ok": True, "evidence": {"url": URL}}


def scroll():
    return {"tool": "browser_scroll", "ok": True, "evidence": {"url": URL}}


def history():
    return [read(FIRST, has_more=True, next_offset=len(FIRST)), *[wait() for _ in range(6)]]


def extension(steps, *, artifact=False, elapsed=10, **kwargs):
    agent = object.__new__(BrowserAgent)
    agent.config = SimpleNamespace(agent_autonomous_max_steps=30, agent_autonomous_lease_sec=900,
                                   browser_task_timeout_sec=180)
    plan = [(Requirement(kind="artifact", target="", label="문서"), False, "")] if artifact else []
    return agent._autonomous_extension(steps=steps, elapsed=elapsed, plan_results=plan, **kwargs)[1]


@pytest.mark.parametrize("artifact", [False, True])
def test_next_returned_offset_delivers_new_body(artifact):
    steps = history() + [read(SECOND, offset=len(FIRST))]
    assert extension(steps, artifact=artifact) == "reversible_and_progressing"


def test_scroll_delivers_a_new_body():
    assert extension(history() + [scroll(), read(SECOND)]) == "reversible_and_progressing"


def test_extract_fallback_and_read_share_a_cursor():
    first = read(FIRST, tool="browser_extract", fell_back=True, has_more=True, next_offset=len(FIRST))
    steps = [first, *[wait() for _ in range(6)], read(SECOND, offset=len(FIRST))]
    assert extension(steps) == "reversible_and_progressing"


def test_expanded_extract_delivers_new_suffix():
    first = read(FIRST, tool="browser_extract", truncated=True, truncated_note="본문이 더 있다(최소 3,781자 더).")
    steps = [first, *[wait() for _ in range(6)], read(FIRST + SECOND, tool="browser_extract")]
    assert extension(steps) == "reversible_and_progressing"


def test_repeated_cursor_is_stuck_even_if_requested_offset_changed():
    steps = history() + [read(SECOND, offset=len(FIRST), has_more=True, next_offset=6000)]
    steps.append(read(SECOND + " 시간 변경", offset=len(FIRST), arguments={"offset": 6000}))
    assert extension(steps) == "no_progress"


def test_same_remaining_after_scroll_is_stuck_even_if_body_changed():
    fields = dict(tool="browser_extract", truncated=True, truncated_note="본문이 더 있다(최소 44,346자 더).")
    steps = [read(FIRST, **fields), *[wait() for _ in range(6)], scroll(), read(SECOND, **fields)]
    assert extension(steps) == "no_progress"


@pytest.mark.parametrize("text", [FIRST.replace(" ", "\n "), FIRST[25:] + " 바뀐 시각"])
def test_cosmetic_or_highly_overlapping_scroll_is_stuck(text):
    assert extension(history() + [scroll(), read(text)]) == "no_progress"


def test_alternating_old_bodies_is_stuck():
    steps = history() + [scroll(), read(SECOND), scroll(), read(FIRST)]
    assert extension(steps) == "no_progress"


def test_remaining_without_continuation_is_stuck():
    assert extension(history()) == "no_progress"


def test_time_and_step_caps_still_win():
    steps = history() + [read(SECOND, offset=len(FIRST))]
    assert extension(steps, elapsed=900) == "autonomous_time_cap"
    assert extension([wait()] * 60 + steps) == "autonomous_step_cap"


def test_expired_segment_preserves_the_old_decision():
    assert extension(history() + [scroll(), read(SECOND)], time_expired=True) == "no_progress"


@pytest.mark.parametrize("offset,expected", [(6000, "reversible_and_progressing"), (20, "no_progress")])
def test_old_records_need_a_disjoint_returned_range(offset, expected):
    steps = history() + [read(SECOND, offset=offset, arguments={"offset": offset})]
    for step in steps:
        step["evidence"].pop("body_sample", None)
    assert extension(steps) == expected


def test_an_old_hash_change_after_scroll_cannot_prove_new_text():
    steps = history() + [scroll(), read(SECOND)]
    for step in steps:
        step["evidence"].pop("body_sample", None)
    assert extension(steps) == "no_progress"


def test_ignored_requested_cursor_cannot_pass_as_an_expanded_read():
    assert extension(history() + [read(SECOND * 2, arguments={"offset": len(FIRST)})]) == "no_progress"


def test_clamped_cursor_counts_only_the_first_nonempty_return_at_that_position():
    step = read(SECOND, offset=400_000, arguments={"offset": 450_000})
    steps = history() + [step]
    assert extension(steps) == "reversible_and_progressing"
    repeated = read(SECOND + " 변경", offset=400_000, arguments={"offset": 500_000})
    assert extension(steps + [repeated]) == "no_progress"


def test_changing_selector_is_not_scrolling_the_same_body():
    steps = history() + [scroll(), read(SECOND, arguments={"selector": "footer"})]
    assert extension(steps) == "no_progress"


def test_three_failures_after_progress_still_stop():
    steps = history() + [scroll(), read(SECOND)] + [dict(wait(), ok=False) for _ in range(3)]
    assert extension(steps) == "no_progress"
