"""엔진 다리: 사용자 말이 아닌 자리의 그림을 떼지 않고 옮겨 싣는다 (12-10).

OpenAI 말에서 그림은 사용자 말에만 실린다. 예전 변환은 도구 결과 · 도우미 · 시스템 말에 붙은 그림을 말없이 버렸다
(Ollama 는 받는다). 이제 도구 결과 묶음이 끝난 뒤 사용자 말 하나로 싣는다 — 묶음 중간에 끼우면 도구 짝이 깨진다.
"""
from alture_jarvis.engine_bridge import codec

PNG = "iVBORw0KGgo"


def _convert(messages):
    return codec().to_openai_messages(messages)


def _images(message):
    content = message.get("content")
    return [p["image_url"]["url"] for p in content if p.get("type") == "image_url"] if isinstance(content, list) else []


def test_tool_result_image_follows_the_tool_block():
    out = _convert([
        {"role": "user", "content": "화면 봐"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "a", "arguments": {}}}, {"function": {"name": "b", "arguments": {}}}]},
        {"role": "tool", "content": "첫 결과", "images": [PNG]},
        {"role": "tool", "content": "둘째 결과"},
        {"role": "assistant", "content": "봤다"},
    ])
    roles = [m["role"] for m in out]
    assert roles == ["user", "assistant", "tool", "tool", "user", "assistant"]
    assert [m["tool_call_id"] for m in out if m["role"] == "tool"] == ["call_1_0", "call_1_1"]
    assert _images(out[4]) == ["data:image/png;base64," + PNG]


def test_image_at_the_end_is_not_lost():
    out = _convert([
        {"role": "user", "content": "가"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "a", "arguments": {}}}]},
        {"role": "tool", "content": "결과", "images": [PNG, "/9j/abc"]},
    ])
    assert out[-1]["role"] == "user" and len(_images(out[-1])) == 2
    assert _images(out[-1])[1].startswith("data:image/jpeg")


def test_user_images_and_plain_turns_are_unchanged():
    messages = [
        {"role": "system", "content": "지침"},
        {"role": "user", "content": "이거", "images": [PNG]},
        {"role": "assistant", "content": "응"},
    ]
    out = _convert(messages)
    assert [m["role"] for m in out] == ["system", "user", "assistant"]
    assert _images(out[1]) == ["data:image/png;base64," + PNG]
    plain = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}, {"role": "assistant", "content": "a"}]
    assert _convert(plain) == [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
                               {"role": "assistant", "content": "a"}]
