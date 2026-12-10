from copy import deepcopy
from types import SimpleNamespace

import pytest

from alture_jarvis import cold_cowork
from alture_jarvis.engine_bridge import BRIDGE_URL


def schema(name):
    return {"type": "function", "function": {"name": name, "description": "Read the available record. " * 12,
            "parameters": {"type": "object", "additionalProperties": False, "required": ["key"],
                           "properties": {"key": {"type": "string", "enum": ["a", "b"]}}}}}


@pytest.fixture
def inputs(monkeypatch):
    monkeypatch.setenv("JARVIS_ENGINE_COMPACT_COWORK", "1")
    return SimpleNamespace(ollama_base_url=BRIDGE_URL), [schema("browser_open"), schema("local_read_text_file"),
                                                         schema("schedule_create"), schema("browser_extract")]


def offer(config, tools, **kwargs):
    opts = dict(role="chat", route_denied={"schedule_create"}, requested={"local_read_text_file"},
                planned={"browser_extract"}, steps=[])
    return cold_cowork.cowork_surface(config, tools, **{**opts, **kwargs})


def test_stable_order_contract_and_full_help_for_requested_tools(inputs):
    config, tools = inputs
    before = deepcopy(tools)
    reduced = offer(config, tools)
    assert [tool["function"]["name"] for tool in reduced] == ["browser_open", "local_read_text_file", "browser_extract"]
    assert reduced[1] is tools[1] and reduced[2] is tools[3]
    assert len(reduced[0]["function"]["description"]) < len(tools[0]["function"]["description"])
    assert reduced[0]["function"]["parameters"] == tools[0]["function"]["parameters"]
    assert tools == before
    assert offer(config, tools, steps=[{"ok": True}]) == reduced


def test_ambiguous_tasks_keep_every_tool_and_never_resurrect_hidden_tools(inputs):
    config, tools = inputs
    out = offer(config, tools[:2], route_denied=None, planned={"not_offered"})
    assert [x["function"]["name"] for x in out] == ["browser_open", "local_read_text_file"]
    assert offer(config, [], planned={"not_offered"}) == []


def test_error_restores_original_surface_for_rest_of_task(inputs):
    config, tools = inputs
    assert offer(config, tools, steps=[{"ok": False}, {"ok": True}]) is tools


def test_a_job_keeps_its_first_surface_through_errors_and_new_denials(inputs):
    """12-10: 판 도중 목록 글이 바뀌면 Qwen 틀은 대화 전체를 다시 읽는다(12-09 운영 · 같은 도구 수 · 설명만 바뀐 걸음 20초 · 15초 · 14초).
    실패가 있어도, 막힌 도구가 걸음마다 바뀌어도 판 안에서는 첫 걸음의 목록 글을 그대로 쓴다."""
    config, tools = inputs
    first = offer(config, tools, job_id="job-a")
    assert offer(config, tools, job_id="job-a", steps=[{"ok": False}]) is first
    assert offer(config, tools, job_id="job-a", route_denied={"browser_open"}, steps=[{"ok": True}]) is first
    other = offer(config, tools, job_id="job-b", route_denied=None)
    assert [t["function"]["name"] for t in other] == [t["function"]["name"] for t in tools]
    # 들어온 도구가 달라지면(목록 자체가 바뀜) 다시 만든다 — 그땐 어차피 앞부분이 바뀐다.
    assert offer(config, tools[:2], job_id="job-a", route_denied=None) is not first


def test_failed_tool_gets_its_full_description_once_after_the_result(inputs):
    config, tools = inputs
    offer(config, tools, job_id="job-c")
    note = cold_cowork.failure_help("job-c", "browser_open")
    assert note.startswith("\n\n[이 도구의 전체 설명]") and tools[0]["function"]["description"].strip() in note
    assert cold_cowork.failure_help("job-c", "browser_open") == ""          # 판마다 한 번
    assert cold_cowork.failure_help("job-c", "local_read_text_file") == ""  # 처음부터 긴 설명으로 보낸 도구
    assert cold_cowork.failure_help("job-none", "browser_open") == ""       # 짧은 설명 판이 아님


def test_code_other_engine_and_opt_out_preserve_original(inputs, monkeypatch):
    config, tools = inputs
    assert offer(config, tools, role="code") is tools
    assert offer(SimpleNamespace(ollama_base_url="http://localhost:11434"), tools) is tools
    monkeypatch.setenv("JARVIS_ENGINE_COMPACT_COWORK", "0")
    assert offer(config, tools) is tools


def test_operator_marker_is_opt_in_and_explicit_setting_wins(tmp_path, monkeypatch):
    config = SimpleNamespace(ollama_base_url=BRIDGE_URL, data_dir=tmp_path)
    monkeypatch.delenv("JARVIS_ENGINE_COMPACT_COWORK", raising=False)
    assert cold_cowork.enabled(config) is False
    marker = tmp_path / "engine_compact_cowork.enabled"
    marker.touch()
    assert cold_cowork.enabled(config) is True
    monkeypatch.setenv("JARVIS_ENGINE_COMPACT_COWORK", "0")
    assert cold_cowork.enabled(config) is False
    marker.unlink()
    monkeypatch.setenv("JARVIS_ENGINE_COMPACT_COWORK", "1")
    assert cold_cowork.enabled(config) is True
    config.ollama_base_url = "http://localhost:11434"
    assert cold_cowork.enabled(config) is False


@pytest.mark.parametrize("request_text", ["최신 과학 소식 알아봐 주라", "지금 외환 시세 알아봐 주라"])
def test_project_folder_hint_does_not_force_a_second_model_for_public_research(tmp_path, request_text):
    from test_draft_discard import _runtime, _StreamingModel

    app = _runtime(tmp_path)
    prompt = f"프로젝트 폴더: C:\\work — 새 파일은 이 폴더에 저장된다.\n\n사용자 요청:\n{request_text}"
    assert app._requires_web_research(request_text) and not app._requires_web_research(prompt)
    app.ollama = _StreamingModel("ordinary answer")
    assert app._general_route(prompt, "s1", job_id="old")[0] == "answer"
    app.ollama = None  # The old model path would raise.
    assert app._general_route(prompt, "s1", job_id="new", research_prompt=request_text)[:2] == ("agent", "")


@pytest.mark.parametrize("request_text", ["이 폴더의 견적을 알아봐 줘", "검색하지 말고 이야기해 줘", "7 곱하기 9는?"])
def test_project_folder_option_keeps_local_negative_and_ordinary_routes(tmp_path, request_text):
    from test_draft_discard import _runtime, _StreamingModel

    app = _runtime(tmp_path)
    app.ollama = _StreamingModel("ordinary answer")
    prompt = f"프로젝트 폴더: C:\\work — 새 파일은 이 폴더에 저장된다.\n\n사용자 요청:\n{request_text}"
    before = app._general_route(prompt, "s1", job_id="old")[:2]
    assert app._general_route(prompt, "s1", job_id="new", research_prompt=request_text)[:2] == before
