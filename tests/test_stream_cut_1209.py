"""흘려 받기가 도중에 끊기면 반쪽을 정상 답으로 받지 않는다 (2026-12-09 · Ollama 대 엔진 전수조사 3번).

엔진 다리는 위쪽(llama.cpp)이 헤더 뒤에 끊기면 연결만 닫는다. 예전 받는 쪽은 「done」이 없어도, 중간에
`{"error": ...}` 줄이 와도 그때까지 받은 글 · 도구 호출을 정상 답으로 돌려줬다 — 잘린 글이 다음 걸음으로 넘어가고
도구 호출이 사라질 수 있었다. 이제 한 번 다시 받고, 두 번째도 끊기면 「model_stream_cut」으로 올린다.
"""
from __future__ import annotations

from typing import Any

import pytest

from test_streaming_404_retries_too import DONE, _Client, _client, _Response

HALF = '{"message":{"content":"반쪽 답"},"done":false}'
ERROR = '{"error":"llama runner process has terminated"}'


def test_a_stream_without_done_is_asked_once_more(monkeypatch: Any) -> None:
    client, _ = _client(monkeypatch, [_Response(200, [HALF]), _Response(200, [DONE])], installed=True)
    result = client.chat_messages_stream([{"role": "user", "content": "안녕"}])
    assert _Client.opened == 2, "끊긴 흐름을 다시 열지 않았다"
    assert result["content"] == "답", "반쪽이 섞이면 안 된다"


def test_an_error_line_mid_stream_is_asked_once_more(monkeypatch: Any) -> None:
    client, _ = _client(monkeypatch, [_Response(200, [HALF, ERROR]), _Response(200, [DONE])], installed=True)
    assert client.chat_messages_stream([{"role": "user", "content": "안녕"}])["content"] == "답"
    assert _Client.opened == 2


def test_two_cuts_raise_instead_of_a_half_answer(monkeypatch: Any) -> None:
    client, _ = _client(monkeypatch, [_Response(200, [HALF]), _Response(200, [HALF]), _Response(200, [DONE])],
                        installed=True)
    with pytest.raises(RuntimeError, match="model_stream_cut"):
        client.chat_messages_stream([{"role": "user", "content": "안녕"}])
    assert _Client.opened == 2, "다시 받기는 한 번뿐이다"


def test_a_whole_stream_is_untouched(monkeypatch: Any) -> None:
    client, _ = _client(monkeypatch, [_Response(200, [HALF, DONE])], installed=True)
    assert client.chat_messages_stream([{"role": "user", "content": "안녕"}])["content"] == "반쪽 답답"
    assert _Client.opened == 1


def test_a_context_full_stop_becomes_an_overflow_refusal(monkeypatch: Any) -> None:
    """엔진 다리가 「창이 꽉 차서 멈췄다」(`context_full`)고 알리면 반쪽 답 대신 창 넘침으로 올린다 — 하네스가 접고 다시 부른다."""
    from alture_jarvis.agent import _context_overflow

    full = '{"message":{"content":""},"done":true,"done_reason":"context_full"}'
    client, _ = _client(monkeypatch, [_Response(200, [full])], installed=True)
    with pytest.raises(RuntimeError) as caught:
        client.chat_messages_stream([{"role": "user", "content": "안녕"}])
    assert _context_overflow(caught.value)