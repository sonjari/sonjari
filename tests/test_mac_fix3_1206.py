"""느린 읽기의 원문 전달, 전사 앞부분과 주소 대조를 검증한다."""
import json
from copy import deepcopy
from urllib.parse import quote

import pytest

from alture_jarvis.agent import BrowserAgent
from alture_jarvis.observations import ObservationStore
from alture_jarvis.result_budget import unread_claims
from alture_jarvis.transcript import READ_LEDGER_OPEN, bounded, set_fold_sheet, with_job_context
from test_coding_pushback_narrows_hands import _agent


URL = "https://example.test/wiki/가람시"
REQUEST = "가람시 인구, 주민등록 기준 시점, 출처 주소를 표로 정리해 줘."
ROW = "주민등록 인구 | 3,224,242명 | 기준 시점 2026년 11월"
BODY = "\n".join([
    *(["별도의 역사와 지형 설명입니다." * 9] * 57),
    "인구 통계표",
    ROW,
    *(["별도의 문화와 교통 설명입니다." * 9] * 57),
    "이 값은 요청과 무관하다. 777,919명",
    *(["추가 시설과 지리 설명입니다." * 9] * 60),
])


@pytest.mark.parametrize("rate", [105, 735, None])
def test_page_delivery_uses_measured_speed_preserves_evidence_and_can_reread(tmp_path, monkeypatch, rate):
    agent, _, _ = _agent(tmp_path, None)
    agent.observations = ObservationStore(data_dir=tmp_path)
    monkeypatch.setattr(agent, "_result_allowance", lambda *_: 30_000)
    monkeypatch.setattr("alture_jarvis.agent.usual_new_token_rate", lambda *_: rate)
    messages = [{"role": "user", "content": with_job_context("밤", REQUEST)}]
    steps = []
    observation = {"ok": True, "tool": "browser_extract", "result": {"url": URL, "title": "가람시", "text": BODY}}

    def read():
        agent._record_observation(
            job_id="j", name="browser_extract", arguments={}, step_number=len(steps) + 1,
            label="본문", observation=observation, steps=steps, messages=messages,
            evidence_urls=[], last_action_ids={}, tool_numbers=set(), tool_numbers_body=set(), write_request=REQUEST,
        )

    read()
    content = messages[-1]["content"]
    if rate == 105:
        assert len(content) <= 6500 and ROW in content and "인구 통계표" in content
        assert "777,919" not in content and steps[-1]["result_file"] == "result://1/0"
        assert json.loads(agent.observations.files.read("j", 1))["result"]["text"] == BODY
        assert unread_claims("인구 3,224,242명", REQUEST, steps, messages)[0] == []
        assert unread_claims("인구 777,919명", REQUEST, steps, messages)[0] == ["777919"]
        read()
        assert messages[1]["content"] == content
        assert "777,919" in messages[-1]["content"] and len(messages[-1]["content"]) > len(content)
    else:
        assert json.loads(content)["result"]["text"] == BODY
        assert not steps[-1].get("result_file")


def test_ledger_is_sent_on_the_latest_turn_and_the_first_request_stays_exact():
    request = with_job_context("처음 시각", REQUEST)
    messages = [
        {"role": "system", "content": "규칙"},
        {"role": "user", "content": request},
        {"role": "assistant", "tool_calls": [{"function": {"name": "browser_extract", "arguments": {}}}]},
        {"role": "tool", "tool_name": "browser_extract", "content": json.dumps(
            {"ok": True, "result": {"url": URL, "title": "가람시", "text": ROW}}, ensure_ascii=False
        )},
    ]
    before = deepcopy(messages)
    sent = bounded(messages, max_chars=15_000, tool_result_max=7000, pin_reads=True, tail_notes=True)
    assert sent[1] == messages[1] and READ_LEDGER_OPEN in sent[-1]["content"]
    assert sent[-1]["role"] == "user" and sent[-2] == before[-1]
    assert messages == before
    after_user_update = messages + [{"role": "user", "content": "기준 시점도 꼭 알려 줘."}]
    subsequent = bounded(after_user_update, max_chars=15_000, tool_result_max=7000, pin_reads=True, tail_notes=True)
    assert subsequent[1] == sent[1]
    assert subsequent[-3:-1] == [before[-1], after_user_update[-1]]
    assert subsequent[-1]["role"] == "user" and READ_LEDGER_OPEN in subsequent[-1]["content"]


def test_fold_sheet_stays_out_of_the_first_request_and_replaces_the_previous_sheet():
    first = {"role": "user", "content": with_job_context("처음 시각", REQUEST)}
    messages = [{"role": "system", "content": "규칙"}, dict(first)]
    assert set_fold_sheet(messages, "첫 정리", at_tail=True)
    assert messages[1] == first
    messages.append({"role": "user", "content": "이어 해 줘."})
    assert set_fold_sheet(messages, "둘째 정리", at_tail=True)
    assert messages[1] == first
    assert messages[-2]["content"] == "이어 해 줘."
    assert "둘째 정리" in messages[-1]["content"]
    assert not any("첫 정리" in m["content"] for m in messages)


def test_checkpoint_keeps_the_ledger_for_the_next_turn_without_storing_it_in_the_request():
    request = with_job_context("시작 시각", REQUEST)
    messages = [
        {"role": "system", "content": "규칙"},
        {"role": "user", "content": request},
        {"role": "tool", "tool_name": "browser_extract", "content": json.dumps(
            {"ok": True, "result": {"url": URL, "title": "가람시", "text": ROW}}, ensure_ascii=False
        )},
        {"role": "user", "content": "계속 " * 400},
    ]
    saved = bounded(messages, max_chars=1500, tool_result_max=7000, save_read_notes=True)
    saved = BrowserAgent._checkpoint_messages(saved)
    assert saved[1]["content"] == request
    assert all(item.get("role") != "tool" for item in saved)
    resumed = bounded(saved, max_chars=7000, tool_result_max=7000, tail_notes=True)
    assert resumed[1] == messages[1]
    assert resumed[-1]["content"].count(READ_LEDGER_OPEN) == 1
    assert "example.test/wiki/" in resumed[-1]["content"]


def _warning(address, opened):
    steps = [{
        "ok": True, "tool": "browser_extract",
        "evidence": {"url": opened, "title": "가람시"},
        "evidence_record": {"type": "body_read"},
    }]
    answer = f"| 도시 | 인구 | 출처 |\n|---|---|---|\n| 가람시 | 3,224,242 | {address} |"
    return BrowserAgent._row_page_binding_check(answer, steps)


@pytest.mark.parametrize("address, opened, warned", [
    (URL + "/#인구", "https://example.test/wiki/" + quote("가람시").lower(), False),
    ("https://example.test/wiki/다른시", URL, True),
    (URL + "/A/B", URL + "/A%2fB", True),
    (URL + "?id=2", URL + "?id=1", True),
])
def test_row_warning_distinguishes_equivalent_and_unopened_addresses(address, opened, warned):
    assert ("열지 않은 주소" in _warning(address, opened)) is warned
