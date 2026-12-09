"""맥 실기 부산 원문과 차례 거절·정리 호출 경계 재현."""
import json
from pathlib import Path

import httpx
import pytest

from alture_jarvis.observations import ObservationStore
from test_coding_pushback_narrows_hands import _agent, _call
from test_side_calls_keep_the_tool_list import TOOLS


DATA = Path(__file__).resolve().parents[3] / "generated_reports/astra_1206_mac/mac_real_1207"
ASK = "한국어 위키백과에서 부산광역시와 대구광역시의 인구를 찾아 엑셀 파일 하나로 정리해 줘(도시 · 인구 · 기준 시점 · 출처 주소)."
NEED = "인구 3,224,242명(2026년 11월"


def _actual_page():
    return json.loads((DATA / "step7_extract_1207a.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("rate", [110, 735])
def test_actual_page_delivery_accounts_for_the_whole_json(tmp_path, monkeypatch, rate):
    agent, _, _ = _agent(tmp_path, None)
    agent.observations = ObservationStore(data_dir=tmp_path)
    monkeypatch.setattr("alture_jarvis.agent.usual_new_token_rate", lambda *_: rate)
    monkeypatch.setattr(agent, "_result_allowance", lambda *_: 19_500)
    messages, steps = [], []
    raw = _actual_page()
    agent._record_observation(
        job_id="j", name="browser_extract", arguments={}, step_number=7, label="본문",
        observation=raw, steps=steps, messages=messages, evidence_urls=[], last_action_ids={},
        tool_numbers=set(), tool_numbers_body=set(), write_request=ASK,
    )
    wire = next(item["content"] for item in messages if item["role"] == "tool")
    if rate == 110:
        assert len(wire) <= 6600  # 12-08: 잰 속도 110 tok/s × 30초 × 2자
        delivered = json.loads(wire)
        assert NEED in delivered["result"]["text"]
        assert delivered["result"]["url"] == raw["result"]["url"]
        assert steps[-1]["result_file"] == "result://7/0"
        assert json.loads(agent.observations.files.read("j", 7)) == raw
    else:
        assert len(wire) > 6500 and not steps[-1].get("page_excerpt")


def test_repeated_forbidden_search_exits_to_final_without_reopening_the_gate(tmp_path, monkeypatch):
    class Searcher:
        def chat_messages(self, messages, **kwargs):
            if any("원래 사용자 요구" in m.get("content", "") for m in messages):
                return {"role": "assistant", "content": "검색 단계가 끝났고 요청하신 파일은 만들지 못했습니다."}
            return _call("browser_search", query="부산광역시 인구")

    agent, store, _ = _agent(tmp_path, Searcher())
    monkeypatch.setattr(agent, "_step_budget", lambda *a, **kw: 12)
    monkeypatch.setattr("alture_jarvis.agent._offered_and_allowed",
                        lambda available, *a, **kw: (available, frozenset({"local_write_file"})))
    monkeypatch.setattr("alture_jarvis.agent.stage_gate_lets_through", lambda *a, **kw: "")
    monkeypatch.setattr(agent.gateway, "execute", lambda *args, **kw: pytest.fail("거절된 검색을 실행했다"))
    request = "웹에서 가람시 인구를 검색해서 엑셀 파일로 정리해 줘."
    job = store.create_job("chat", request, {"prompt": request})["id"]
    result = agent.run(request, job_id=job, must_observe=True)
    assert len(result.steps) == 3
    assert all(step.get("error") == "not_this_stage" for step in result.steps)
    assert "만들지 못했습니다" in result.answer


@pytest.mark.parametrize("socket_timeout", [False, True])
def test_slow_final_reuses_tools_first_then_uses_small_grounded_context(tmp_path, monkeypatch, socket_timeout):
    agent, _, _ = _agent(tmp_path, None)
    agent._offered_tools = {"j": (TOOLS, None)}
    monkeypatch.setattr("alture_jarvis.agent.usual_new_token_rate", lambda *_: 110)
    raw = _actual_page()
    messages = [
        {"role": "system", "content": "긴 고정 지시 " * 4000},
        {"role": "user", "content": ASK},
        _call("browser_extract"),
        {"role": "tool", "tool_name": "browser_extract", "content": json.dumps(raw, ensure_ascii=False)},
        {"role": "user", "content": "[시스템] [원래 사용자 요구]\n" + ASK},
    ]
    seen = []

    def answer(sent, *, tools, **kwargs):
        seen.append((sent, tools))
        if tools:
            if socket_timeout:
                raise httpx.ReadTimeout("timed out")
            return _call("browser_search", query="부산 인구"), 0
        combined = "\n".join(item["content"] for item in sent)
        assert len(combined) < 8500 and NEED in combined and ASK in combined
        return {"role": "assistant", "content": "확인한 부산 인구는 3,224,242명입니다."}, 0

    monkeypatch.setattr(agent, "_model_message", answer)
    reply, _ = agent._text_only_message(messages, job_id="j", think=False, purpose="final")
    assert seen[0] == (messages, TOOLS)
    assert len(seen) == (2 if socket_timeout else 3) and seen[-1][1] is None
    assert "3,224,242" in reply["content"]
