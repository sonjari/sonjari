"""Run the verified retry contract through the real agent's planner and final decision."""
import pytest

from alture_jarvis.models import ToolResult
from alture_jarvis.plan import planning_prompt
from test_agent import _agent
from test_browser_review_1201 import GOAL, RETRY, card, runtime, turn


@pytest.mark.parametrize("prompt", ["다시다시 한번들어가줘", "다시", "한 번 더", "그거 계속", RETRY])
def test_retry_requires_job_record(prompt):
    previous = turn("old", GOAL, "complete")
    assert planning_prompt(prompt, previous[1]) == prompt
    assert runtime(turn("old", GOAL))._unfinished_turn_base("room", prompt) == GOAL


@pytest.mark.parametrize("source,amount,state", [
    ("회원 49,700원", "49,700원", "matched"), ("편도 최저가 103,200원", "103,200원", "unknown"),
    ("회원 가격 103,200원", "103,200원", "conflict"),
])
def test_price_decision(tmp_path, source, amount, state):
    agent, store, _, model = _agent(tmp_path)
    request = "상품A 금액 알아봐줘"
    contract, read_only = runtime(turn("old", request))._retry_contract("room", RETRY)
    url = "https://sample.test/product"
    answer = "|구분|가격|\n|---|---|\n|회원 가격|49,700원|"
    def chat(messages, **kwargs):
        if any(m.get("role") == "tool" for m in messages):
            return {"role": "assistant", "content": answer}
        return {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "browser_extract", "arguments": {}}}]}
    model.chat_messages = chat
    agent.tools.names = {"browser_extract"}
    agent.gateway.execute = lambda name, args, **kw: ToolResult(
        True, name, result={"action": "extracted", "url": url, "text": source,
                            "price_snapshot": {"url": url, "cards": [card("상품A", source, amount)]}})
    job = store.create_job("chat", "agent", {"prompt": RETRY})
    store.claim_next()
    result = agent.run(RETRY, job_id=job["id"], plan_prompt=contract + "\n" + RETRY, read_only=read_only,
                       origin="chat", plan_push=False)
    assert request in str(result.contract["clauses"])
    assert bool(result.verification.get("unbound_price_rows")) == (state == "unknown")
    assert bool(result.verification.get("conflicting_prices")) == (state == "conflict")
    assert (result.verification["completion_state"] == "partial") == (state == "conflict")

