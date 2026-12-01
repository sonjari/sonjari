import asyncio
import json

import httpx
import pytest

from alture_jarvis.api import ChatRequest
from alture_jarvis.external_search import ExternalSearch, search_request
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.mcp_server import JarvisMcpBridge
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis import search_provider
from test_browser_deep_traversal import _Frame, _Page
from test_external_search_1130 import choose
from test_external_search_1201 import routes
from test_external_search_context_1201 import search_job


@pytest.mark.parametrize("provider", ["exa-key", "tavily-key", "off"])
def test_saved_key_after_restart(routes, tmp_path, provider):
    worker, sent, chrome = routes
    key = "fixtureword"  # 등록값 가림이 낱말로 보는 값도 정확히 비교해야 한다.
    credentials = MemoryCredentialStore()
    service = ExternalSearch(tmp_path, KnownSecrets(), credentials=credentials, send=worker.external_search.send)
    service.configure(choose("exa-key", key=key))
    service.configure({"enabled": False} if provider == "off" else choose(provider))
    worker.external_search = ExternalSearch(tmp_path, KnownSecrets(), credentials=credentials, send=service.send)
    with search_request(key, private_text=""), pytest.raises(ValueError, match="search_query_has_secret"):
        worker.execute("browser_search", {"query": key})
    assert sent == chrome == []


def test_checks_again_before_chrome(routes):
    worker, sent, chrome = routes
    query = "Fixture-Only-Word"
    def lookup(*args, **kwargs):
        worker.external_search.known.learn(query, "TEST")
        return None, [], "chrome_empty"
    worker.external_search.lookup = lookup
    with search_request(query, private_text=""), pytest.raises(ValueError, match="search_query_has_secret"):
        worker.execute("browser_search", {"query": query})
    assert sent == chrome == []


@pytest.mark.parametrize("query", ["aB3z" * 8, "a3" * 16, "aBcD" * 8])
def test_unregistered_token_stops_both(routes, query):
    worker, sent, chrome = routes
    with search_request(query, private_text=""), pytest.raises(ValueError, match="search_query_has_secret"):
        worker.execute("browser_search", {"query": query})
    assert sent == chrome == []


@pytest.mark.parametrize("query", [
    "M123A45678", "12가3456", "가상로 17", "가상동 17-3", "sample [at] example [dot] invalid",
    "sample (at) example (dot) invalid", "가상로17길 3", "990101-1234567",
    "+82 (10) 1234-5678", "4000 0000 0000 0000", "계좌 123-45-67890",
    "qa-lab", ".env", "설계초안.7z", "~sample", "buildbox", "host.local", "host.corp", "host.internal",
    "10.0.0.1", "fd00::1", "010-2025-2026", "모델 M123A45678", "계좌 2025-2026", "모델 AB1234567",
    "4000,0000,0000,0000", "가상로 (17)",
])
def test_even_explicit_private_shapes_stay_in_chrome(routes, query):
    worker, sent, chrome = routes
    with search_request(query, private_text=""):
        worker.execute("browser_search", {"query": query})
    assert sent == [] and len(chrome) == 1


@pytest.mark.parametrize("prompt,allowed", [
    ("그 일정 찾아줘", False), ("달무리새 시제품 일정", False), ("달무리 시제품 일정 찾아줘", True),
])
def test_prior_job_terms_need_current_request(routes, prompt, allowed):
    worker, sent, chrome = routes
    query = "달무리 시제품 일정"
    with search_request(prompt, private_text="달무리 시제품"):
        worker.execute("browser_search", {"query": query})
    assert sent == ([query] if allowed else []) and len(chrome) == int(not allowed)


def test_mcp_needs_are_model_context_only(search_job):
    task, private = "공개 일정 조사", "미공개별빛안건"
    async def receive():
        bodies = []
        def respond(request):
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "job"})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            bridge = JarvisMcpBridge("http://example.invalid", "test", client=client)
            _, error = await bridge._delegate("sonjari_task", {"task": task, "needs": [private]})
            assert not error
        return ChatRequest(**bodies[0]).model_dump()
    payload = asyncio.run(receive())
    assert private in payload["needs"] and private in payload["prompt"]
    payload["agent_mode"] = "browser"
    assert search_job(payload["prompt"], task, extra=payload) == ([task], [])
    assert search_job(payload["prompt"], private, extra=payload) == ([task], [private])


@pytest.mark.parametrize("payload", [
    {"prompt": "공개 일정\n\n(돌려받을 항목 — 별빛안건)", "needs": ["별빛안건"]},
    {"prompt": "공개 일정", "reference": "별빛안건"},
    {"prompt": "별빛안건 일정", "handoff_direction": "continue"},
])
def test_old_mcp_and_handoff_material_are_not_sources(search_job, payload):
    assert search_job(payload["prompt"], "별빛안건", extra=payload) == ([], ["별빛안건"])


@pytest.mark.parametrize("query", ["2026 수능", "2025-2026 수능", "모델 AB123456", "구글 픽셀 사양",
                                    "대학수학능력시험 일정", "기상청 예보", "모델 ZX-42", "climate change research"])
def test_public_counterexamples(routes, query):
    worker, sent, chrome = routes
    with search_request(query + " 찾아줘", private_text=""):
        worker.execute("browser_search", {"query": query})
    assert sent == [query] and chrome == []


@pytest.mark.parametrize("refused", [True, False])
def test_provider_fallback_visits_only_one_chrome_url(routes, monkeypatch, refused):
    worker, sent, _ = routes
    page = _Page(_Frame([]))
    def respond(request):
        sent.append(json.loads(request.content)["query"])
        if refused:
            return httpx.Response(429)
        return httpx.Response(200, json={"results": []})
    worker.external_search.send = lambda *args: search_provider.search(*args, transport=httpx.MockTransport(respond))
    monkeypatch.setattr(worker, "_execute", lambda action, args: worker._search(page, args))
    monkeypatch.setattr(worker, "_wait_until_operable", lambda p: {"count": 1, "polls": 1, "ms": 1})
    monkeypatch.setattr(worker, "_wait_for_results", lambda *a, **kw: {"results": [], "blocked": False, "polls": 1})
    with search_request("일정", private_text=""):
        result = worker.execute("browser_search", {"engine": "naver", "query": "일정"})
    assert result["search_route"] == ("chrome_blocked" if refused else "chrome_empty")
    assert sent == ["일정"] and len(page.goto_calls) == 1
    assert httpx.URL(page.goto_calls[0]).host == "www.google.com"
