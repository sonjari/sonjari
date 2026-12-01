"""게임 팩의 자동 선택과 나머지 팩의 문을 따로 확인한다."""

from types import SimpleNamespace

import pytest

from alture_jarvis.code_runtime import CodePackMenu, select_code_tool_profile
from alture_jarvis.unity_tools import UNITY_TOOL_NAMES


@pytest.mark.parametrize(
    ("asked", "bypass", "expected"),
    [
        ("유니티 프로젝트 점검", False, True),
        ("계속", True, True),
        ("계속", False, False),
    ],
)
def test_game_is_automatic_and_does_not_use_the_pack_slot(asked, bypass, expected):
    available = set(UNITY_TOOL_NAMES) | {"draw_frame"}
    packs = [
        SimpleNamespace(id="game", tools=tuple(UNITY_TOOL_NAMES), skills=()),
        SimpleNamespace(id="motion", tools=("draw_frame",), skills=()),
    ]
    menu = CodePackMenu(packs, available, asked, "", resumed="game")
    base = select_code_tool_profile(asked, available=available, open_all=bypass)
    assert (UNITY_TOOL_NAMES <= base.tool_names) is expected
    assert not menu.tools and menu.lookup("", {"game", "motion"})["packs"] == ["motion"]
    assert "draw_frame" not in menu.profile(base).tool_names
    assert menu.lookup("motion", {"motion"})["tools"] == ["draw_frame"]
    assert (UNITY_TOOL_NAMES <= menu.profile(base).tool_names) is expected


@pytest.mark.parametrize(
    ("prompt", "bypass"),
    [("유니티 프로젝트를 점검해", False), ("도구 상태를 봐", True)],
)
def test_agent_offers_unity_without_a_menu_call(tmp_path, prompt, bypass):
    from test_coding_pushback_narrows_hands import _agent

    class Model:
        def __init__(self):
            self.offered = []

        def chat_messages(self, messages, **kwargs):
            self.offered.append(
                {s["function"]["name"] for s in kwargs.get("tools") or []}
            )
            return {"role": "assistant", "content": "확인했습니다."}

    model = Model()
    agent, store, _ = _agent(tmp_path, model)
    agent.config.approval_bypass_enabled = bypass
    game = SimpleNamespace(id="game", tools=tuple(UNITY_TOOL_NAMES), skills=())
    agent.packs = SimpleNamespace(
        enabled=lambda: [game],
        pack_tools=lambda: set(UNITY_TOOL_NAMES),
        is_enabled=lambda key: key == "game",
    )
    extra = UNITY_TOOL_NAMES - agent.tools.names
    agent.tools.names = agent.tools.names | extra
    agent.tools.ollama_tools = agent.tools.ollama_tools + [
        {
            "type": "function",
            "function": {"name": name, "parameters": {"type": "object"}},
        }
        for name in sorted(extra)
    ]
    job = store.create_job("chat", prompt, {"prompt": prompt})
    store.claim_next()
    agent.run(prompt, job_id=job["id"], model_role="code", plan_push=False)
    assert any(
        UNITY_TOOL_NAMES <= names and "code_pack_tools" not in names
        for names in model.offered
    )


def test_disabled_game_stays_closed_even_with_bypass():
    assert not (
        UNITY_TOOL_NAMES
        & select_code_tool_profile("유니티", available=set(), open_all=True).tool_names
    )
