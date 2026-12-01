"""같은 판의 모델 입력·재독·원장·실행 게이트를 함께 본다."""
import json
from types import SimpleNamespace

import pytest

from alture_jarvis.agent import AgentToolCatalog
from alture_jarvis.code_runtime import CODE_PACK_MENU
from alture_jarvis.local_computer import LocalComputerTools
from alture_jarvis.observations import ObservationStore
from alture_jarvis.result_budget import ResultFiles, allowance, unread_claims
from alture_jarvis.models import ToolResult
from test_coding_pushback_narrows_hands import _agent, _call


def test_single_and_batch_budgets_reset_on_next_assistant_turn(tmp_path):
    files = ResultFiles(tmp_path)
    batch = [{"role": "assistant", "tool_calls": [{}] * 4}]
    for step in range(1, 5):
        obj = {"ok": True, "result": {"text": "본문" * 10000}}
        limit = allowance(8192, batch)
        content, saved = files.for_model("j", step, obj, obj, limit)
        assert saved and len(content) <= int(8192 * 2 * .15)
        assert f"result://{step}/" in content
        batch.append({"role": "tool", "content": content})
    assert sum(len(m["content"]) for m in batch[1:]) <= int(8192 * 2 * .30)
    batch.append({"role": "assistant", "tool_calls": [{}]})
    assert allowance(8192, batch) == int(8192 * 2 * .15)
    small = {"ok": True}
    assert files.for_model("j", 5, small, small, 200) == (json.dumps(small), "")


def test_tool_instruction_echo_also_fits_the_batch(tmp_path):
    agent, _, _ = _agent(tmp_path, None)
    agent.observations = ObservationStore(data_dir=tmp_path)
    agent._job_windows = {("j", "chat"): 8192}
    steps = []
    messages = [{"role": "assistant", "tool_calls": [{}] * 4}]
    for number in range(1, 5):
        agent._record_observation(job_id="j", step_number=number, name="local_read_text_file",
                                  arguments={"path": "글.txt"}, label="읽기",
                                  observation={"ok": True, "result": {"text": "가" * 4000, "instruction": "★" + "나" * 12000}},
                                  steps=steps, messages=messages, evidence_urls=[], last_action_ids={},
                                  tool_numbers=set(), tool_numbers_body=set())
    assert all("result://" in m["content"] for m in messages if m["role"] == "tool")
    assert sum(len(m["content"]) for m in messages[1:]) <= int(8192 * 2 * .30)


def test_spilled_tail_is_a_source_but_a_guess_is_not_a_read(tmp_path):
    agent, _, _ = _agent(tmp_path, None)
    agent.observations = ObservationStore(data_dir=tmp_path)
    agent._job_windows = {("j", "chat"): 8192}
    steps, messages = [], []
    body = "머리 " + "가" * 135000 + " 끝 금액 95713원"
    actual = {"ok": True, "result": {"action": "local_read_text_file", "path": "값.txt", "text": body}}
    agent._record_observation(job_id="j", step_number=1, name="local_read_text_file", arguments={"path": "값.txt"},
                              label="읽기", observation=actual, steps=steps, messages=messages, evidence_urls=[],
                              last_action_ids={}, tool_numbers=set(), tool_numbers_body=set())
    assert steps[0]["result_file"] in messages[-1]["content"]
    assert "95713" not in messages[-1]["content"]
    ledger, resolve, _ = agent._evidence_view(steps, "j")
    assert ledger and body == resolve("j", 1)
    args = {"path": f"result://1/{len(body.encode('utf-8'))-12}", "__job_id": "j", "max_chars": 400}
    local = object.__new__(LocalComputerTools)
    local.config = SimpleNamespace(data_dir=tmp_path)
    page = local.read_text_file(args)
    assert "95713" in page["text"] and not page["next"]
    with pytest.raises(ValueError, match="missing"):
        local.read_text_file({**args, "__job_id": "elsewhere"})
    with pytest.raises(ValueError, match="invalid"):
        local.read_text_file({**args, "path": "result://../1/0"})
    assert unread_claims("금액 95713원", "", steps, messages)[0] == ["95713"]
    messages.append({"role": "tool", "tool_name": "local_read_text_file",
                     "content": json.dumps({"ok": True, "result": page}, ensure_ascii=False)})
    assert not unread_claims("금액 95713원", "", steps, messages)[0]
    assert unread_claims("금액 85713원", "", steps, messages)[0] == ["85713"]
    agent.observations = ObservationStore(data_dir=tmp_path)
    assert body == agent._evidence_view(steps, "j")[1]("j", 1)


def test_result_cannot_offer_a_broken_reference(tmp_path):
    occupied = tmp_path / "tool_results"
    occupied.write_text("x")
    obj = {"ok": True, "result": {"text": "x" * 2000}}
    text, saved = ResultFiles(tmp_path).for_model("j", 1, obj, obj, 200)
    assert not saved and "보관 실패" in text and "result://" not in text and len(text) <= 200


@pytest.mark.parametrize("role", ["chat", "code"])
def test_pack_find_describe_call_uses_same_schemas_and_real_target(tmp_path, role):
    packs = [SimpleNamespace(id="motion", skills=(), tools=("draw_frame",))]
    schemas = []
    replies = []
    class Script:
        def chat_messages(self, messages, **kwargs):
            schemas.append(kwargs.get("tools"))
            replies.extend(m for m in messages if m["role"] == "tool")
            args = [{}, {"pack": "motion"}, {"pack": "motion", "tool": "draw_frame"},
                    {"pack": "motion", "tool": "draw_frame", "arguments": {"frame": 7}},
                    {"pack": "motion", "tool": "local_delete_file", "arguments": {}}]
            if len(schemas) <= len(args):
                return _call(CODE_PACK_MENU, **args[len(schemas)-1])
            return {"role": "assistant", "content": "도구 상태를 확인했습니다."}
    agent, store, _ = _agent(tmp_path, Script())
    agent.tools = AgentToolCatalog(agent.tools, SimpleNamespace(ollama_tools=[
        {"type": "function", "function": {"name": "draw_frame", "parameters": {
            "type": "object", "properties": {"frame": {"type": "integer"}}}}}]))
    agent.packs = SimpleNamespace(enabled=lambda: packs, is_enabled=lambda k: k == "motion",
                                  pack_tools=lambda: {"draw_frame"})
    prompt = "도구 상태를 확인해 줘"
    job = store.create_job("chat", prompt, {"prompt": prompt})
    store.claim_next()
    result = agent.run(prompt, job_id=job["id"], origin="mcp", model_role=role, plan_push=False)
    assert schemas and all(c == schemas[0] for c in schemas)
    names = [d["function"]["name"] for d in schemas[0]]
    assert CODE_PACK_MENU in names and "draw_frame" not in names
    assert any('"properties": {"frame"' in m["content"] for m in replies)
    assert any(s["tool"] == "draw_frame" and s["arguments"] == {"frame": 7} and s["ok"] for s in result.steps)
    assert any(s["error"] == "unknown_pack_tool" for s in result.steps)
    assert not any(s["tool"] == "local_delete_file" for s in result.steps)


@pytest.mark.parametrize("reread", [False, True])
def test_run_only_confirms_the_value_after_reading_the_omitted_part(tmp_path, reread):
    class Script:
        calls = 0
        def chat_messages(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return _call("local_read_text_file", path="자료.txt")
            if self.calls == 2:
                delivered = [m["content"] for m in messages if m["role"] == "tool"]
                assert any("result://1/" in m for m in delivered)
                assert all("95713" not in m for m in delivered)
            if self.calls == 3 and reread:
                return _call("local_read_text_file", path="result://1/135000")
            return {"role": "assistant", "content": "금액은 95713원입니다."}

    model = Script()
    agent, store, _ = _agent(tmp_path, model)
    agent.observations = ObservationStore(data_dir=agent.config.data_dir)
    local = LocalComputerTools(agent.config)

    def execute(name, arguments, *, job_id):
        if arguments.get("path", "").startswith("result://"):
            result = local.read_text_file({**arguments, "__job_id": job_id})
        else:
            result = {"path": "자료.txt", "text": "가" * 45100 + " 원문 금액 95713원"}
        return ToolResult(True, name, result=result)
    agent.gateway.execute = execute
    prompt = "자료에 적힌 금액을 알려 줘"
    job = store.create_job("chat", prompt, {"prompt": prompt})
    store.claim_next()
    run = agent.run(prompt, job_id=job["id"], origin="mcp", plan_push=False)
    if reread:
        assert not run.verification.get("unverified_result_values")
        assert any(s.get("result_reread") and s["ok"] for s in run.steps)
        assert "95713" in run.answer
    else:
        assert run.verification["completion_state"] == "partial"
        assert run.verification["unverified_result_values"] == ["95713"]
        assert not run.verification["verified"] and "대조하지 못한" in run.answer


@pytest.mark.parametrize("revoked", [False, True])
def test_approval_resume_keeps_schema_and_rechecks_exact_pack(tmp_path, revoked):
    from alture_jarvis.jobs import ApprovalRequired

    pack = SimpleNamespace(id="motion", tools=("draw_frame",), skills=())
    enabled = [pack]
    args = {"pack": "motion", "tool": "draw_frame"}
    schemas = []
    class Script:
        def chat_messages(self, messages, **kwargs):
            schemas.append(kwargs.get("tools"))
            if len(schemas) == 1:
                return _call(CODE_PACK_MENU, **args)
            if len(schemas) == 2:
                return _call(CODE_PACK_MENU, **args, arguments={"frame": 7})
            assert any(m.get("tool_name") == CODE_PACK_MENU and "draw_frame" in str(m["content"])
                       for m in messages if m["role"] == "tool")
            return {"role": "assistant", "content": "도구의 상태를 확인했습니다."}
    agent, store, _ = _agent(tmp_path, Script())
    agent.tools = AgentToolCatalog(agent.tools, SimpleNamespace(ollama_tools=[
        {"function": {"name": "draw_frame", "parameters": {"type": "object"}}}]))
    agent.packs = SimpleNamespace(enabled=lambda: enabled, pack_tools=lambda: {"draw_frame"},
                                  is_enabled=lambda key: bool(enabled) and key == "motion")
    executions = []
    def execute(name, arguments, *, job_id):
        executions.append((name, arguments))
        if len(executions) == 1:
            raise ApprovalRequired("nonce")
        return ToolResult(True, name, result={"action": name})
    agent.gateway.execute = execute
    prompt = "도구 상태를 확인해 줘"
    job = store.create_job("chat", prompt, {"prompt": prompt})
    store.claim_next()
    kwargs = dict(job_id=job["id"], origin="mcp", model_role="code", plan_push=False)
    with pytest.raises(ApprovalRequired):
        agent.run(prompt, **kwargs)
    if revoked:
        enabled.clear()
    final = agent.run(prompt, **kwargs)
    step = next(s for s in final.steps if s["tool"] == "draw_frame")
    assert step["ok"] is (not revoked)
    assert executions == [("draw_frame", {"frame": 7})] * (1 if revoked else 2)
    assert all(s == schemas[0] for s in schemas)


def test_later_screen_hand_uses_the_same_bridge_without_opening_other_core_tools():
    from alture_jarvis.pack_bridge import PackBridge

    schemas = [{"function": {"name": name}} for name in ("browser_read", "local_delete_file")]
    bridge = PackBridge({}, schemas, late_tools=True)
    offered = bridge.surface(schemas[:1])
    request = {"tool": "browser_read", "arguments": {"tab": 1}}
    assert bridge.resolve(request, set())[2]["error"] == "code_pack_unavailable"
    assert bridge.resolve({"tool": "browser_read"}, set(), late_names={"browser_read"})[2]["schema"] == schemas[0]["function"]
    assert bridge.resolve(request, set(), late_names={"browser_read"})[:2] == ("browser_read", {"tab": 1})
    assert bridge.resolve({"tool": "local_delete_file", "arguments": {}}, set(),
                          late_names={"browser_read"})[2]["error"] == "code_pack_unavailable"
    assert offered == bridge.surface(schemas[:1])


def test_connected_mcp_is_deferred_in_code_and_revocation_stops_execution(tmp_path):
    from alture_jarvis.mcp_tools import McpTools

    connected = [True]
    hub = SimpleNamespace(servers=lambda: {"test": {"enabled": connected[0]}})
    schemas = []
    class Script:
        def chat_messages(self, messages, **kwargs):
            schemas.append(kwargs.get("tools"))
            if len(schemas) == 1:
                return _call("mcp_find", query="원격 읽기")
            if len(schemas) == 2:
                assert any("read_item" in m["content"] for m in messages if m["role"] == "tool")
                connected[0] = False
                return _call("mcp_call", server="test", tool="read_item", arguments={})
            return {"role": "assistant", "content": "연결 상태를 확인했습니다."}

    agent, store, _ = _agent(tmp_path, Script())
    agent.tools = AgentToolCatalog(agent.tools, McpTools(hub))
    agent.packs = SimpleNamespace(enabled=lambda: [], pack_tools=lambda: set())
    called = []
    def execute(name, arguments, *, job_id):
        called.append(name)
        return ToolResult(True, name, result={"tools": [{"server": "test", "tool": "read_item"}]})
    agent.gateway.execute = execute
    prompt = "도구 상태를 확인해 줘"
    job = store.create_job("chat", prompt, {"prompt": prompt})
    store.claim_next()
    run = agent.run(prompt, job_id=job["id"], origin="mcp", model_role="code", plan_push=False)
    assert all(s == schemas[0] for s in schemas)
    names = {s["function"]["name"] for s in schemas[0]}
    assert {"mcp_find", "mcp_call"} <= names and "read_item" not in names
    assert called == ["mcp_find"]
    assert any(s["tool"] == "mcp_call" and not s["ok"] for s in run.steps)


def test_forget_removes_only_the_owners_result(tmp_path):
    store = ObservationStore(data_dir=tmp_path)
    for job in ("first", "second"):
        store.files.write(job, 1, "kept")
    store.forget("first")
    with pytest.raises(ValueError, match="missing"):
        store.files.page("first", "result://1/0", 30)
    assert store.files.page("second", "result://1/0", 30)["text"] == "kept"

