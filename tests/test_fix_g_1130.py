"""팩 조회 한 번은 기존 코드 도구의 순서와 실행 범위를 보존한다."""
from types import SimpleNamespace

from alture_jarvis.code_runtime import CODE_PACK_MENU, CodePackMenu, CodeToolProfile, qwen_code_tools
from alture_jarvis.tool_gateway import tool_runs_here
from alture_jarvis.tool_roster import _platform_scoped_tool_definitions


def menu(prompt="", skill="", resumed=""):
    packs = [
        SimpleNamespace(id="motion", skills=("pose",), tools=("draw_frame", "render_frame", "outside_only")),
        SimpleNamespace(id="audio", skills=(), tools=("play_track",)),
        SimpleNamespace(id="unavailable", skills=(), tools=("not_on_platform",)),
    ]
    return CodePackMenu(packs, {"draw_frame", "render_frame", "play_track"}, prompt, skill, resumed)


def test_explicit_tool_selected_skill_and_document_mentions():
    assert menu(prompt="use draw_frame").selected == "motion"
    assert menu(prompt="draw_frame을 실행해 결과를 알려 줘").selected == "motion"
    assert menu(prompt="Call render_frame to inspect the pose").selected == "motion"
    assert menu(prompt="그걸로 해", skill="pose").selected == "motion"
    assert menu(prompt="문서에 적힌 draw_frame 설명을 고쳐").selected == ""
    assert menu(prompt="docs/draw_frame.md").selected == ""


def test_discover_select_once_resume_and_revoke():
    choice = menu()
    enabled = {"motion", "audio"}
    assert set(choice.lookup("", enabled)["packs"]) == enabled
    assert not choice.selected
    assert choice.lookup("motion", enabled)["opened_code_pack"] == "motion"
    assert choice.lookup("audio", enabled)["error"] == "code_pack_already_selected"
    assert choice.lookup("motion", enabled)["opened_code_pack"] == "motion"
    assert choice.lookup("motion", {"audio"})["error"] == "code_pack_unavailable"
    assert menu(resumed="motion").tools == choice.tools
    assert menu(resumed="gone").tools == frozenset()
    assert not menu(resumed="gone").lookup("audio", enabled).get("opened_code_pack")


def test_exposure_preserves_core_prefix_and_excludes_unavailable_tools():
    choice = menu(skill="motion")
    base = CodeToolProfile("core", frozenset({"local_read_text_file"}), "")
    profile = choice.profile(base)
    names = ["draw_frame", "outside_only", "local_read_text_file", "render_frame", "play_track"]
    schemas = [{"function": {"name": name}} for name in names]
    offered = qwen_code_tools(choice.ordered(schemas, base.tool_names), profile.tool_names)
    assert [item["function"]["name"] for item in offered] == ["local_read_text_file", "draw_frame", "render_frame"]
    assert choice.profile(profile) is profile


def test_small_window_and_mac_capability_filter():
    packs = [SimpleNamespace(id="render", skills=(), tools=("gen_3d_status", "gen_video_batch"))]
    available = {name for name in packs[0].tools if tool_runs_here(name, platform="darwin")}
    choice = CodePackMenu(packs, available, "", "render")
    assert choice.tools == {"gen_3d_status"}
    schemas = [{"function": {"name": "gen_3d_status"}}]
    assert not _platform_scoped_tool_definitions(schemas, "continue", pack_lean=True)
    assert _platform_scoped_tool_definitions(schemas, "continue", pack_lean=True,
                                             selected_pack_tools=choice.tools) == schemas


def test_agent_opens_one_pack_at_dispatch(tmp_path):
    from test_coding_pushback_narrows_hands import _agent, _call

    class Script:
        def __init__(self):
            self.schemas = []

        def chat_messages(self, messages, **kwargs):
            self.schemas.append([s["function"]["name"] for s in kwargs.get("tools") or []])
            calls = [(CODE_PACK_MENU, {"pack": "motion"}), ("draw_frame", {}),
                     (CODE_PACK_MENU, {"pack": "audio"}), ("play_track", {})]
            if len(self.schemas) <= len(calls):
                name, args = calls[len(self.schemas) - 1]
                return _call(name, **args)
            return {"role": "assistant", "content": "요청한 도구 상태를 확인했습니다."}

    model = Script()
    agent, store, _ = _agent(tmp_path, model)
    packs = [SimpleNamespace(id="motion", tools=("draw_frame",), skills=()),
             SimpleNamespace(id="audio", tools=("play_track",), skills=())]
    agent.packs = SimpleNamespace(enabled=lambda: packs, pack_tools=lambda: {"draw_frame", "play_track"},
                                  is_enabled=lambda key: key in {"motion", "audio"})
    extra = {"draw_frame", "play_track"} - agent.tools.names
    agent.tools.names = agent.tools.names | extra
    agent.tools.ollama_tools = agent.tools.ollama_tools + [
        {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
        for name in sorted(extra)
    ]
    asked = "도구 상태를 확인해 줘"
    job = store.create_job("chat", asked, {"prompt": asked})
    store.claim_next()
    result = agent.run(asked, job_id=job["id"], model_role="code", plan_push=False)
    assert model.schemas[1] == model.schemas[0] + ["draw_frame"]
    assert all(schema == model.schemas[1] for schema in model.schemas[2:4])
    assert any(s["tool"] == "draw_frame" and s["ok"] for s in result.steps)
    assert any(s["tool"] == "play_track" and not s["ok"] for s in result.steps)
    assert result.verification["code_pack"] == "motion"
