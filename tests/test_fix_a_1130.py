"""마무리 근거 읽기의 횟수·찾은 대상·재개 경계를 확인한다."""

import pytest
from test_browser_code_contract_1129 import opened  # noqa: F401

from alture_jarvis.closing_read import closing_read, navigation_targets

URL = "https://example.test/schedule"
ASK = "기능사 일정에서 회차별로 접수일, 발표일을 엑셀에 적어 줘"


def step(number, tool, marker=None, ok=True):
    result = {"step": number, "tool": tool, "ok": ok, "evidence": {"url": URL}}
    if marker:
        result["closing_read"] = marker
    return result


def test_missing_field_allows_find_then_observed_link_then_read():
    steps = [step(1, "browser_read")]
    first = closing_read(ASK, "browser_find", {"query": "기능사"}, steps)
    assert first["field"] == "접수일"
    first["targets"] = navigation_targets(
        {
            "url": URL,
            "matches": [
                {
                    "tag": "a",
                    "role": "link",
                    "name": "기능사",
                    "ref": "j1",
                    "href": URL + "/detail",
                },
                {"tag": "button", "role": "button", "name": "기능사 저장", "ref": "j2"},
            ],
        },
        "기능사",
    )
    steps.append(step(2, "browser_find", first))
    assert not closing_read(ASK, "browser_click", {"ref": "j2"}, steps)
    assert not closing_read(ASK, "browser_open", {"url": URL + "/guess"}, steps)
    second = closing_read(ASK, "browser_open", {"url": URL + "/detail"}, steps)
    assert second["target"]["ref"] == "j1"
    steps.append(step(3, "browser_open", second))
    third = closing_read(ASK, "browser_extract", {"table": 1}, steps)
    assert third["field"] == "접수일"
    steps.append(step(4, "browser_extract", third, ok=False))
    assert not closing_read(ASK, "browser_find", {"query": "발표일"}, list(steps))


def test_repeated_failed_query_and_unrelated_request_do_not_open_the_gate():
    steps = [step(1, "browser_read")]
    assert not closing_read(ASK, "browser_find", {"query": "모르는 말"}, steps)
    first = closing_read(ASK, "browser_find", {"query": "기능사"}, steps)
    steps.append(step(2, "browser_find", first, ok=False))
    assert not closing_read(ASK, "browser_find", {"query": "기능사"}, list(steps))


def test_field_already_read_in_the_subjects_table():
    from test_fix_evidence_1130 import read_step

    steps = [read_step(URL, 1, [("기능사", "10:00")])]
    assert not closing_read(
        "기능사 제목, 시작",
        "browser_find",
        {"query": "기능사", "for_field": "시작"},
        steps,
    )


def test_a_found_tab_cannot_turn_into_a_submit_button(opened):  # noqa: F811
    worker, page = (
        opened("""<div role=tablist><button role=tab aria-controls=panel>일정</button></div>
        <div role=tabpanel id=panel>자료</div><script>window.count=0;
        document.addEventListener('click',()=>window.count++);</script>""")
    )
    found = worker._find(page, {"query": "일정"})
    (target,) = navigation_targets(found, "일정")
    args = {"ref": target["ref"], "__closing_read": {"url": page.url, "target": target}}
    worker._click(page, args)
    assert page.evaluate("window.count") == 1
    page.locator("button").evaluate(
        "el => {el.removeAttribute('role'); el.type='submit'}"
    )
    with pytest.raises(RuntimeError):
        worker._click(page, args)
    assert page.evaluate("window.count") == 1
