"""엔진이 다시 뜨는 중이면 판을 죽이지 않고 기다렸다가 한 번 다시 보낸다 (2026-12-10 · 엔진 해자 문서 5절).

Ollama 는 모델을 다시 올리는 동안 요청을 붙잡고 기다려 준다. 엔진 다리는 위쪽(llama.cpp)이 안 받으면 까닭 없는 502
「engine request failed」 · 503 「engine unavailable」을 주고, 다리 자체가 다시 뜨는 중이면 연결이 안 된다 — 예전엔
그 자리에서 판이 죽었다. 까닭이 붙은 502(창 넘침 등 · 엔진이 살아서 거절한 것)와 Ollama 를 쓰는 판은 예전 그대로다.
"""
from __future__ import annotations

from typing import Any

import httpx
import pytest

from test_streaming_404_retries_too import DONE, _Client, _client, _Response

RESTARTING = '{"error": "engine request failed"}'
OVERFLOW = '{"error": "engine request failed: request (120000 tokens) exceeds the available context size (100000 tokens)"}'


class _Refused(_Response):
    def __enter__(self) -> "_Response":
        raise httpx.ConnectError("connection refused")


def _engine(monkeypatch: Any, plan: list[_Response], *, on_engine: bool = True) -> tuple[Any, list[int]]:
    client, _ = _client(monkeypatch, plan, installed=True)
    waits: list[int] = []
    monkeypatch.setattr(type(client), "_on_engine_bridge", lambda self: on_engine)
    monkeypatch.setattr(type(client), "_wait_for_engine_ready", lambda self: waits.append(1) or True)
    return client, waits


def test_a_restarting_engine_is_waited_for_once(monkeypatch: Any) -> None:
    client, waits = _engine(monkeypatch, [_Response(502, [], RESTARTING), _Response(200, [DONE])])
    assert client.chat_messages_stream([{"role": "user", "content": "안녕"}])["content"] == "답"
    assert _Client.opened == 2 and waits == [1]


def test_unavailable_503_is_waited_for_too(monkeypatch: Any) -> None:
    client, waits = _engine(monkeypatch, [_Response(503, [], '{"error": "engine unavailable"}'), _Response(200, [DONE])])
    assert client.chat_messages_stream([{"role": "user", "content": "안녕"}])["content"] == "답"
    assert waits == [1]


def test_a_refused_connection_to_the_bridge_is_waited_for(monkeypatch: Any) -> None:
    client, waits = _engine(monkeypatch, [_Refused(0, []), _Response(200, [DONE])])
    assert client.chat_messages_stream([{"role": "user", "content": "안녕"}])["content"] == "답"
    assert _Client.opened == 2 and waits == [1]


def test_a_reasoned_refusal_is_not_waited_for(monkeypatch: Any) -> None:
    client, waits = _engine(monkeypatch, [_Response(502, [], OVERFLOW), _Response(200, [DONE])])
    with pytest.raises(RuntimeError, match="exceeds the available context size"):
        client.chat_messages_stream([{"role": "user", "content": "안녕"}])
    assert _Client.opened == 1 and waits == []


def test_ollama_runs_are_unchanged(monkeypatch: Any) -> None:
    client, waits = _engine(monkeypatch, [_Response(502, [], RESTARTING), _Response(200, [DONE])], on_engine=False)
    with pytest.raises(RuntimeError):
        client.chat_messages_stream([{"role": "user", "content": "안녕"}])
    assert waits == []
    client, waits = _engine(monkeypatch, [_Refused(0, []), _Response(200, [DONE])], on_engine=False)
    with pytest.raises(httpx.ConnectError):
        client.chat_messages_stream([{"role": "user", "content": "안녕"}])
    assert waits == []


def test_waiting_happens_only_once(monkeypatch: Any) -> None:
    client, waits = _engine(monkeypatch, [_Response(502, [], RESTARTING), _Response(502, [], RESTARTING),
                                          _Response(200, [DONE])])
    with pytest.raises(RuntimeError, match="engine request failed"):
        client.chat_messages_stream([{"role": "user", "content": "안녕"}])
    assert _Client.opened == 2 and waits == [1]


def test_ready_probe_polls_until_the_bridge_says_ready(monkeypatch: Any) -> None:
    from alture_jarvis import ollama as module
    from alture_jarvis.config import JarvisConfig

    answers = iter([httpx.ConnectError("refused"), 503, 503, 200])
    posted: list[dict] = []

    class Probe:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        def __enter__(self) -> "Probe":
            return self

        def __exit__(self, *_e: Any) -> None:
            return None

        def post(self, _url: str, json: dict) -> Any:
            posted.append(json)
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return type("R", (), {"status_code": answer})()

    monkeypatch.setattr(module.httpx, "Client", Probe)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    client = module.OllamaClient(JarvisConfig())
    # 진짜 Ollama 에는 빈 대화를 보내지 않는다 — 그건 모델을 올린다.
    monkeypatch.setattr(type(client), "_on_engine_bridge", lambda self: False)
    assert client._wait_for_engine_ready() is False and posted == []
    monkeypatch.setattr(type(client), "_on_engine_bridge", lambda self: True)
    assert client._wait_for_engine_ready() is True
    assert len(posted) == 4 and all(p["messages"] == [] for p in posted)
