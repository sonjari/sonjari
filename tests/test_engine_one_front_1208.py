"""생각 끔 호출도 켬과 같은 앞부분(12-08).

템플릿이 첫 줄에 「Reasoning effort is set to off/high」를 그려 끔 · 켬이 46번째 글자부터 갈렸다. 칸 둘에 같은 대화를
두 벌 쌓았고(쌍 데우기), 칸들이 창 하나(`--kv-unified`)를 같이 써 쓰기가 매 토큰 두 벌을 훑었다 — 짧은 질문 초당 48, 칸을 비우면 106.
"""
from alture_jarvis import engine_bridge


def _body(think, preserve=None):
    # 실제 판의 짝(`ollama._inference_contract`): 켬 medium 은 preserve_thinking True, 끔은 False.
    if preserve is None:
        preserve = think in ("medium", "deep")
    return {"model": engine_bridge.MODEL, "think": think, "stream": True, "preserve_thinking": preserve,
            "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
            "tools": [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}]}


def test_off_and_on_share_one_front():
    off = engine_bridge.engine_request(_body(False))
    # 실제 판은 켬을 `think:"medium"` 으로 보낸다(`ollama.steady_think_level`) — 0fdb4c9a 에서 이 차이가 표식을 갈랐다.
    for on_think in (True, "medium", "high"):
        on = engine_bridge.engine_request(_body(on_think))
        assert engine_bridge.front_key(off) == engine_bridge.front_key(on), on_think
        assert "reasoning_budget_tokens" not in on
    assert off["reasoning_budget_tokens"] == 0
    assert "enable_thinking" not in (off.get("chat_template_kwargs") or {})


def test_low_effort_keeps_its_own_front():
    low = engine_bridge.engine_request(_body("low"))
    assert engine_bridge.front_key(low) != engine_bridge.front_key(engine_bridge.engine_request(_body(False)))


def test_switch_off_restores_the_off_template(monkeypatch):
    monkeypatch.setenv("JARVIS_ENGINE_ONE_FRONT", "0")
    off, on = engine_bridge.engine_request(_body(False)), engine_bridge.engine_request(_body(True))
    assert off["chat_template_kwargs"]["enable_thinking"] is False
    assert off["chat_template_kwargs"]["preserve_thinking"] is False
    assert engine_bridge.front_key(off) != engine_bridge.front_key(on)
