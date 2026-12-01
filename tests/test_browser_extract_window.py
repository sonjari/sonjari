import json

import pytest

from alture_jarvis.models import ToolResult
from alture_jarvis.observations import ObservationStore
from alture_jarvis.result_budget import allowance
from test_coding_pushback_narrows_hands import _agent, _call


@pytest.mark.parametrize("window", [32768, 49152, 131072])
@pytest.mark.parametrize("requested", [None, 3500, 30000])
def test_model_extract_default_and_explicit_size_reach_browser(tmp_path, window, requested):
    arguments = {} if requested is None else {"max_chars": requested}
    sizes = []
    body = "본문 한 줄. " * 5_000

    class Model:
        def effective_num_ctx(self, role):
            return window

        def chat_messages(self, messages, **kwargs):
            if not any(m.get("role") == "tool" for m in messages):
                return _call("browser_extract", **arguments)
            return {"role": "assistant", "content": "본문을 확인했습니다."}

    def execute(name, args, *, job_id):
        assert name == "browser_extract"
        size = args.get("max_chars", 20000)
        sizes.append(size)
        return ToolResult(True, name, result={"action": "extracted", "text": body[:size]})

    agent, store, _ = _agent(tmp_path, Model())
    agent.gateway.execute = execute
    agent.tools.names = {"browser_extract"}
    agent.tools.ollama_tools = [{"type": "function", "function": {
        "name": "browser_extract", "parameters": {"type": "object", "properties": {}}}}]
    agent.observations = ObservationStore(data_dir=tmp_path)
    prompt = "현재 본문을 읽어 줘"
    job = store.create_job("chat", prompt, {"prompt": prompt})
    store.claim_next()
    outcome = agent.run(prompt, job_id=job["id"], origin="chat", model_role="chat", plan_push=False)
    limit = allowance(window, [_call("browser_extract")], agent.config.model_for("chat"))
    assert len(sizes) == 1
    if requested is not None:
        assert sizes == [requested]
    elif window == 131072:
        assert sizes == [20000]
    else:
        assert limit - 1024 <= sizes[0] <= limit < 20000
    step = outcome.steps[0]
    if sizes[0] >= limit:
        assert step["result_file"].startswith("result://1/")
        saved = json.loads(agent.observations.files.read(job["id"], 1))
        assert saved["result"]["text"] == body[:sizes[0]]
    else:
        assert "result_file" not in step
