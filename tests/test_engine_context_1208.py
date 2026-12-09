import json

import httpx
import pytest

from alture_jarvis import engine_bridge, ollama, transcript
from alture_jarvis.observations import ObservationStore
from alture_jarvis.result_budget import ResultFiles
from test_llama_engine_w1 import rig, serving
from test_thinking_budget import _ANSWERED, _Client, _Response, _client, _thinking_lines
from test_transcript_append_only_1024 import _agent


def test_budget_recovery_keeps_the_native_prompt_and_slot(tmp_path, monkeypatch):
    client = _client(monkeypatch, [_Response(_thinking_lines(6500)), _Response([_ANSWERED])], budget=6000)
    client.config.data_dir = tmp_path
    monkeypatch.setattr(client, "_uses_engine_bridge", lambda: True)
    monkeypatch.setattr(client, "_front_seen", lambda body: None)
    messages = [{"role": "system", "content": "Read the evidence."}, {"role": "user", "content": "Inspect. " * 2500}]
    answer = client.chat_messages_stream(messages, model=engine_bridge.MODEL, think=True)
    before, after = (engine_bridge.engine_request(body) for body in _Client.bodies)
    assert before["messages"] == after["messages"]
    assert before.get("chat_template_kwargs") == after.get("chat_template_kwargs")
    assert after["reasoning_budget_tokens"] == 0
    assert answer["thinking"][-2000:] in after["reasoning_budget_message"]
    one, two = (engine_bridge.front_key(request) for request in (before, after))
    assert one == two
    bridge = engine_bridge.EngineBridge("http://127.0.0.1:9", tmp_path, "0" * 16, "t", "q8_0", 65536, 3)
    with pytest.raises(ConnectionError):
        with bridge.lease(one, False) as first:
            slot = first[0]
            raise ConnectionError("reasoning stream closed by the time limit")
    with bridge.lease(two, False) as second:
        assert second[0] == slot
    assert answer["content"] == "바로 답"


def test_thinking_time_starts_at_the_first_thought(tmp_path, monkeypatch):
    now = [0.0]

    class ClockedResponse(_Response):
        def iter_lines(self):
            for sec, payload in [
                (55, {"message": {"thinking": "앞부분"}}),
                (99, {"message": {"thinking": "중간"}}),
                (101, {"message": {"thinking": "결론"}}),
                (102, {"message": {"content": "여기까지는 읽지 않아야 한다"}, "done": True}),
            ]:
                now[0] = sec
                yield json.dumps(payload, ensure_ascii=False)

    client = _client(monkeypatch, [ClockedResponse([]), _Response([_ANSWERED])])
    client.config.data_dir = tmp_path
    monkeypatch.setattr(ollama.time, "monotonic", lambda: now[0])
    answer = client.chat_messages_stream([{"role": "user", "content": "Inspect."}], think=True)
    hit = answer["_thinking_budget"]
    assert hit["reason"] == "time" and hit["thinking_sec"] == 46
    assert hit["thinking_chars"] < hit["budget_chars"]
    assert "앞부분중간결론" in _Client.bodies[1]["messages"][-1]["content"]
    assert answer["content"] == "바로 답"


def test_resume_tail_does_not_move_a_short_request_to_the_long_lane(rig):
    bridge = rig.new(slots=3, window=65536)
    body = {"model": engine_bridge.MODEL, "messages": [{"role": "user", "content": "x" * 7900}],
            "think": True, "stream": False}
    resume = {**body, "_sonjari_thinking_resume": "tail " * 300}
    with serving(bridge.handler()) as url:
        for request in (body, resume):
            response = httpx.post(f"{url}/api/chat", json=request, timeout=5)
            assert response.status_code == 200
    rows = [json.loads(line) for line in (rig.path / "engine_calls.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and {row["lane"] for row in rows} == {"short"}
    assert {row["slot"] for row in rows} == {2}
    assert len({row["front_key"] for row in rows}) == 1


@pytest.mark.parametrize("native_reply", ["runaway", "empty"])
def test_native_resume_budget_fallback_keeps_the_tail(tmp_path, monkeypatch, native_reply):
    retry = (_thinking_lines(5200) if native_reply == "runaway"
             else [json.dumps({"message": {}, "done": True})])
    client = _client(monkeypatch, [
        _Response(_thinking_lines(6500)), _Response(retry), _Response([_ANSWERED]),
    ], budget=6000)
    client.config.data_dir = tmp_path
    monkeypatch.setattr(client, "_uses_engine_bridge", lambda: True)
    monkeypatch.setattr(client, "_front_seen", lambda body: None)
    result = client.chat_messages_stream([{"role": "user", "content": "Inspect."}], model=engine_bridge.MODEL, think=True)
    assert result["_thinking_budget"]["second_pass"]["fell_back"]
    assert _Client.bodies[2]["think"] is False
    assert result["thinking"][-2000:] in _Client.bodies[2]["messages"][-1]["content"]
    assert result["content"] == "바로 답"


def test_small_full_result_can_be_archived_for_later_folding(tmp_path):
    files = ResultFiles(tmp_path)
    source = {"ok": True, "result": {"text": "보고서 원문"}}
    wire, ref = files.for_model("job", 7, source, source, 2000, retain=True)
    assert ref == "result://7/0"
    assert json.loads(wire) == source == json.loads(files.read("job", 7))


def test_long_body_transcript_bulk_folds_at_threshold_and_preserves_recent_reads():
    messages = [{"role": "system", "content": "s" * 16000}, {"role": "user", "content": "Inspect."}]
    state = {}
    last = []
    folded_while = []
    for i in range(30):
        name = ("browser_extract" if i % 2 else "local_read_text_file") if i < 12 else "browser_snapshot"
        raw = json.dumps({"path": f"page-{i}", "text": "한" * (11000 if i < 12 else 150)}, ensure_ascii=False)
        messages.extend([
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": {}}}]},
            {"role": "tool", "tool_name": name, "content": raw, "_result_ref": f"result://{i+1}/0"},
        ])
        bounded = transcript.bounded(messages, max_chars=300000, tool_result_max=30000,
                                     fold_state=state, compact_reads=True)
        folded = state.pop("just_folded", False)
        if folded:
            folded_while.append(i)
        else:
            assert bounded[:len(last)] == last
        last = bounded
        assert transcript.estimate_tokens(last) <= 60000
        for left, right in zip(last[2::2], last[3::2]):
            assert left["role"] == "assistant" and right["role"] == "tool"
    assert len(folded_while) == 1
    assert "result://1/0" in last[3]["content"]
    assert len(last[3]["content"]) < 1000
    assert all(last[i]["content"] == messages[i]["content"] for i in (21, 23, 25))
    assert len(messages[3]["content"]) > 11000


def test_private_agent_preserves_an_archive_ref_without_resending_the_body(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_BODY_FOLD", "1")  # 12-08 부터 기본 끔 — 켰을 때의 동작을 지킨다
    sent = _drive_private_agent(tmp_path, monkeypatch)
    assert transcript.estimate_tokens(sent) <= 60000
    old = next(item for item in sent if item["role"] == "tool")
    assert "result://1/0" in old["content"] and len(old["content"]) < 1000
    assert all("_result_ref" not in item for item in sent)


def test_body_fold_switch_off_sends_reads_unfolded(tmp_path, monkeypatch):
    """기본(스위치 없음)은 본문 접기를 안 한다 — 12-08 맞대기에서 끔이 나아 기본 끔."""
    monkeypatch.delenv("JARVIS_BODY_FOLD", raising=False)
    sent = _drive_private_agent(tmp_path, monkeypatch)
    tools = [item for item in sent if item["role"] == "tool"]
    assert not any("result://" in item["content"] for item in tools)
    assert "결과 0" in tools[0]["content"]


def _drive_private_agent(tmp_path, monkeypatch):
    agent, model = _agent(tmp_path)
    agent.config.ollama_base_url = engine_bridge.BRIDGE_URL
    agent.config.local_computer_enabled = True
    agent.observations = ObservationStore(data_dir=tmp_path)
    monkeypatch.setattr(agent, "_result_allowance", lambda *_: 30000)
    monkeypatch.setattr(agent, "_job_window", lambda *_: 262144)
    sent = []

    def reply(messages, **_kwargs):
        sent.extend(messages)
        return {"role": "assistant", "content": "완료"}

    monkeypatch.setattr(model, "chat_messages_stream", reply)
    messages = [{"role": "system", "content": "s" * 15000}, {"role": "user", "content": "Inspect."}]
    steps = []
    for index in range(12):
        body = "한" * 11000 + f" 결과 {index}"
        messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "local_read_text_file", "arguments": {"path": "source.txt"}}},
        ]})
        agent._record_observation(
            job_id="j", name="local_read_text_file", arguments={"path": "source.txt"}, step_number=index + 1,
            label="read", observation={"ok": True, "result": {"path": "source.txt", "text": body}},
            steps=steps, messages=messages, evidence_urls=[], last_action_ids={},
            tool_numbers=set(), tool_numbers_body=set(),
        )
    agent._model_message(messages, job_id="j", tools=None, think=False)
    assert json.loads(agent.observations.files.read("j", 1))["result"]["text"].endswith("결과 0")
    return sent
