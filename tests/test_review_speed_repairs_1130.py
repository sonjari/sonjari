"""모델에 건넨 글, 보관한 원문, 재개한 판의 근거를 함께 확인한다."""
import json
import os
import time
from types import SimpleNamespace

import pytest

from alture_jarvis.agent import AgentToolCatalog, numbers_read_in
from alture_jarvis.code_runtime import CODE_PACK_MENU
from alture_jarvis.jobs import JobStore
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.mcp_tools import McpTools
from alture_jarvis.models import ToolResult
from alture_jarvis.observations import ObservationStore
from alture_jarvis.result_budget import PREVIEW, UNAVAILABLE, ResultFiles, unread_claims
from test_coding_pushback_narrows_hands import _agent, _call


def collect(agent, tool, text, *, reply=""):
    steps, messages = [], []
    agent._record_observation(job_id="j", step_number=1, name=tool, arguments={}, label="읽기",
                              observation=ToolResult(True, tool, result={"url": "https://example.test/clip", "text": text}).to_dict(),
                              steps=steps, messages=messages, evidence_urls=[], last_action_ids={},
                              tool_numbers=set(), tool_numbers_body=set(), reply_tool=reply)
    return steps, messages


def test_file_masks_large_data_and_escaped_keys(tmp_path):
    files = ResultFiles(tmp_path)
    known = files.known_secrets = KnownSecrets()
    sample = 'sample-"value-0927'
    known.learn(sample, "TEST_VALUE")
    text = "data:text/plain," + "x" * (2_000_000 - 21) + sample + "끝"
    obj = {"result": {sample: text, "second": [text]}}
    wire, ref = files.for_model("j", 1, obj, obj, 500)
    assert ref and sample not in json.loads(files.read("j", 1))["result"]
    masked = "[비밀 가림: TEST_VALUE]"
    saved = json.loads(files.read("j", 1))["result"]
    assert saved[masked] == saved["second"][0] == text.replace(sample, masked)
    assert masked in wire


def test_mask_failure_never_writes_a_preview_or_tempfile(tmp_path, monkeypatch):
    files = ResultFiles(tmp_path)
    known = files.known_secrets = KnownSecrets()
    known.learn("Sample-78219", "TEST_VALUE")
    def unavailable():
        raise RuntimeError("mask unavailable")
    monkeypatch.setattr(known, "_compiled", unavailable)
    obj = {"result": {"text": "Sample-78219" * 900}}
    wire, ref = files.for_model("j", 2, obj, obj, 500)
    assert not ref and wire.startswith(UNAVAILABLE) and "Sample-78219" not in wire
    assert not list(tmp_path.rglob("*.json")) and not list(tmp_path.rglob("*.tmp"))


def test_a_redaction_marker_cannot_reintroduce_a_registered_value(tmp_path):
    files = ResultFiles(tmp_path)
    known = files.known_secrets = KnownSecrets()
    known.learn("Sample-71823", "Sample-71823")
    obj = {"result": "Sample-71823" * 500}
    text, ref = files.for_model("j", 1, obj, obj, 400)
    assert not ref and "Sample-71823" not in text and not list(tmp_path.rglob("*.json"))


def test_serialized_input_masks_escaped_values_on_direct_write(tmp_path):
    files = ResultFiles(tmp_path)
    known = files.known_secrets = KnownSecrets()
    value = 'sample-"quoted-0927'
    known.learn(value, "TEST_VALUE")
    files.write("j", 1, json.dumps({"text": value}))
    assert json.loads(files.read("j", 1)) == {"text": "[비밀 가림: TEST_VALUE]"}


def clipped(body, answer):
    step = {"tool": "local_read_text_file", "ok": True, "step": 1, "result_file": "result://1/0"}
    message = {"role": "tool", "tool_name": step["tool"], "content": PREVIEW + "]\n" + body}
    return unread_claims(answer, "", [step], [message])[0]


def test_long_number_cannot_interrupt_grounding():
    assert clipped("9" * 5000 + "원, 123원", "123원과 456원") == ["456"]


@pytest.mark.parametrize("tail", ["957", "9,571", "95.71", "957,", "957."])
def test_clipped_number_is_not_a_source(tail):
    value = tail.strip(".,").replace(",", "")
    assert clipped("앞값 123원, 뒷값 " + tail, "123원과 " + value + "원") == [value]


def test_reread_from_middle_of_a_number_cannot_verify_its_suffix(tmp_path):
    files = ResultFiles(tmp_path)
    files.write("j", 1, "95713원, 456원")
    page = files.page("j", "result://1/2", 300)
    message = {"role": "tool", "tool_name": "local_read_text_file",
               "content": json.dumps({"ok": True, "result": page}, ensure_ascii=False)}
    step = {"ok": True, "tool": "local_read_text_file", "result_file": "result://1/0"}
    assert unread_claims("713원과 456원", "", [step], [message])[0] == ["713"]
    assert "713" not in numbers_read_in([message]) and "456" in numbers_read_in([message])


def test_saved_preview_and_its_reread_have_different_numeric_evidence(tmp_path):
    files = ResultFiles(tmp_path)
    obj = {"ok": True, "result": {"text": " " * 800}}
    wire, _ = files.for_model("j", 1, obj, obj, 400)
    visible = wire.partition("\n")[2]
    offset = len(visible) - visible.index('"text": "') - len('"text": "') - 3
    obj["result"]["text"] = " " * offset + "95713원" + " " * (795 - offset)
    wire, ref = files.for_model("j", 1, obj, obj, 400)
    assert wire.endswith("957")
    steps = [{"step": 1, "tool": "browser_read", "ok": True, "result_file": ref}]
    messages = [{"role": "tool", "tool_name": "browser_read", "content": wire}]
    assert unread_claims("957원", "", steps, messages)[0] == ["957"]
    page = files.page("j", ref, 4096)
    messages.append({"role": "tool", "tool_name": "local_read_text_file",
                     "content": json.dumps({"ok": True, "result": page}, ensure_ascii=False)})
    assert unread_claims("95713원", "", steps, messages)[0] == []


@pytest.mark.parametrize("spill", [True, False])
def test_surrogate_replaced_in_result_and_checkpoint(tmp_path, spill):
    files = ResultFiles(tmp_path)
    store = JobStore(tmp_path / "state.db")
    obj = {"ok": True, "result": {"text": "앞\ud800뒤" + "x" * (3000 if spill else 0)}}
    wire, ref = files.for_model("j", 1, obj, obj, 500)
    job = store.create_job("chat", "요약", {})["id"]
    store.save_agent_checkpoint(job, {"messages": [{"content": wire}], "steps": [obj]})
    saved = store.get_agent_checkpoint(job)
    assert "앞�뒤" in saved["messages"][0]["content"] and "앞�뒤" in saved["steps"][0]["result"]["text"]
    assert bool(ref) == spill
    if ref:
        assert "앞�뒤" in files.read("j", 1)


def test_bridge_counts_only_the_delivered_read(tmp_path):
    agent, _, _ = _agent(tmp_path, None)
    agent.observations = ObservationStore(data_dir=tmp_path)
    agent._job_windows = {("j", "chat"): 8192}
    steps, messages = collect(agent, "video_read", "가격 95713원 " + "가" * 25000 + " 99881원", reply=CODE_PACK_MENU)
    assert messages[-1]["tool_name"] == CODE_PACK_MENU and steps[0]["result_file"]
    assert unread_claims("95713원과 99881원", "", steps, messages)[0] == ["99881"]


def test_read_only_code_lists_remote_tools_without_calling_them(tmp_path):
    schemas, calls = [], []
    class Script:
        def chat_messages(self, messages, **kwargs):
            schemas.append([s["function"]["name"] for s in kwargs.get("tools") or []])
            if len(schemas) == 1:
                return _call("mcp_find", query="상태")
            if len(schemas) == 2:
                return _call("mcp_call", server="test", tool="change", arguments={})
            return {"role": "assistant", "content": "도구 목록을 확인했습니다."}
    agent, store, _ = _agent(tmp_path, Script())
    hub = SimpleNamespace(servers=lambda: {"test": {"enabled": True}})
    agent.tools = AgentToolCatalog(agent.tools, McpTools(hub))
    agent.packs = SimpleNamespace(enabled=lambda: [], pack_tools=lambda: set())
    def execute(name, arguments, *, job_id):
        calls.append(name)
        return ToolResult(True, name, result={"tools": []})
    agent.gateway.execute = execute
    ask = "연결한 도구 목록을 읽어 줘"
    job = store.create_job("chat", ask, {})["id"]
    store.claim_next()
    agent.run(ask, job_id=job, read_only=True, model_role="code", plan_push=False)
    assert all("mcp_find" in s and "mcp_call" not in s for s in schemas)
    assert calls == ["mcp_find"]


def test_startup_cleanup_keeps_live_checkpoint_and_removes_expired(tmp_path, monkeypatch):
    store = JobStore(tmp_path / "state.db")
    files = ResultFiles(tmp_path)
    now = time.time()
    jobs = []
    for ttl in (21600, 60):
        owner = store.create_job("chat", "계속", {})["id"]
        jobs.append(owner)
        files.write(owner, 1, "근거")
        directory = files._file(owner, 1).parent
        os.utime(directory, (now - 3600, now - 3600))
        store.save_agent_checkpoint(owner, {"ref": "result://1/0"}, ttl_sec=ttl)
    monkeypatch.setattr(time, "time", lambda: now + 19800)
    # 재시작한 보관소는 메모리에 있던 판을 모른다.
    reopened = ObservationStore(data_dir=tmp_path, retained_jobs=store.result_file_owners)
    assert store.get_agent_checkpoint(jobs[0]) and reopened.files.page(jobs[0], "result://1/0", 20)["text"] == "근거"
    with pytest.raises(ValueError, match="missing"):
        reopened.files.page(jobs[1], "result://1/0", 20)


def test_finish_on_resume_uses_saved_schema(tmp_path):
    calls = []
    class Script:
        def chat_messages(self, messages, **kwargs):
            calls.append(kwargs.get("tools"))
            return {"role": "assistant", "content": "읽은 결과를 정리했습니다."}
    agent, store, _ = _agent(tmp_path, Script())
    agent.tools = AgentToolCatalog(agent.tools)
    prompt = "여기까지 정리해 줘"
    job = store.create_job("chat", prompt, {})["id"]
    store.claim_next()
    schemas = [s for s in agent.tools.ollama_tools if s["function"]["name"] == "browser_read"]
    store.save_agent_checkpoint(job, {"finish_now": True, "messages": [{"role": "user", "content": prompt}],
                                      "tool_surface": [schemas, None]})
    agent._offered_tools = {"다른 판": ([], None)}
    agent.run(prompt, job_id=job, plan_push=False)
    assert schemas and calls and all(s == schemas for s in calls)
