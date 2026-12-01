from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from alture_jarvis import code_consent, search_provider
from alture_jarvis.external_search import ExternalSearch, search_request
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis.runtime import JarvisRuntime
from test_browser_deep_traversal import _worker
from test_external_search_1130 import choose


@pytest.fixture
def routes(tmp_path, monkeypatch):
    worker = _worker(tmp_path)
    sent, chrome = [], []

    def send(provider, query, limit, key):
        sent.append(query)
        return [{"rank": 1, "url": "https://example.org/", "title": "공개 자료"}]

    def local(action, arguments):
        assert action == "browser_search"
        chrome.append(arguments)
        return {"action": "searched"}

    monkeypatch.setattr(worker, "_execute", local)
    worker.external_search = ExternalSearch(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), send=send)
    worker.external_search.configure(choose())
    return worker, sent, chrome


@pytest.mark.parametrize("prompt,query", [
    ("공연 일정 찾아줘", "공연 홈페이지 2026"),
    ("find an event", "Summer concerts (2026)"),
    ("문서에서 찾아줘\n내용", "내용"),
    ("루모핀 작품 찾아줘", "루모핀 작품집"),
    ("가" * 140, "가" * 140),
])
def test_public_terms_reach_provider(routes, prompt, query):
    worker, sent, chrome = routes
    with search_request(prompt, private_text=""):
        worker.execute("browser_search", {"query": query})
    assert sent == [query] and chrome == []


@pytest.mark.parametrize("prompt,query", [
    ("메일 a@example.org", "example org"),
    ("첨부한 문서에서 단어를 찾아줘", "내부 문서 제목"),
    ("동화 작가를 찾아줘", "루모핀 작품집"),
])
def test_unsourced_terms_stay_in_chrome(routes, prompt, query):
    worker, sent, chrome = routes
    with search_request(prompt, private_text=query):
        worker.execute("browser_search", {"query": query})
    assert sent == [] and len(chrome) == 1


@pytest.mark.parametrize("query", [
    "연락 (02) 123-4567", "카드 4000-0000-0000-0000", "확인 １２３４５６", "상품 1234567",
    "a@example.invalid", "https://example.invalid", "예시。한국", "10.0.0.1", "[fd00::1]",
    "LOCALHOST:8080", "intranet에서 찾기", "site:office 일정", r"C:\문서\자료", "/tmp/자료", r"\\host\자료",
    "한 줄\n", "두\u2028줄", "가" * 141,
])
def test_private_shape_never_calls_provider(routes, query):
    worker, sent, chrome = routes
    with search_request("찾아줘 " + query, private_text=""):
        result = worker.execute("browser_search", {"query": query})
    assert result["search_route"] == "chrome_private_or_scoped"
    assert sent == [] and len(chrome) == 1


def test_known_value_never_reaches_either_engine(routes):
    worker, sent, chrome = routes
    query = "Fixture-Only-Word"
    worker.external_search.known.learn(query, "TEST")
    with search_request(query, private_text=""), pytest.raises(ValueError, match="search_query_has_secret"):
        worker.execute("browser_search", {"query": query})
    assert sent == chrome == []


@pytest.mark.parametrize("engine,prompt,chrome_engine", [
    ("naver", "공개 일정 찾아줘", None),
    ("google", "look up climbing events", None),
    ("bing", "빙수 축제 찾아줘", None),
    ("naver", "네이버에서 찾아줘", "naver"),
    ("naver", "Search NAVER", "naver"),
    ("google", "구글 검색", "google"),
    ("google", "Google에서 찾아줘", "google"),
    ("bing", "빙으로 찾아줘", "bing"),
    ("auto", "빙에서도 찾아줘", "bing"),
    ("bing", "use Bing please", "bing"),
    ("auto", "네이버에서 찾아줘", "naver"),
    ("naver", "구글에서 찾아줘", "google"),
])
def test_only_request_can_select_chrome_engine(routes, engine, prompt, chrome_engine):
    worker, sent, chrome = routes
    with search_request(prompt, private_text=""):
        worker.execute("browser_search", {"query": "공개 일정", "engine": engine})
    assert [args["engine"] for args in chrome] == ([chrome_engine] if chrome_engine else [])
    assert sent == ([] if chrome_engine else ["공개 일정"])


@pytest.mark.parametrize("scope", [{"tab": "news"}, {"period": "week"}])
def test_scoped_search_uses_provider(routes, scope):
    worker, sent, chrome = routes
    with search_request("공개 행사", private_text=""):
        worker.execute("browser_search", {"query": "공개 행사", **scope})
    assert sent == ["공개 행사"] and not chrome


@pytest.mark.parametrize("private", [
    {"workspace_mode": "code"}, {"attachments": ["file"]}, {"delegated": {"folder": "repo"}},
    {"delegated_repo": "repo"}, {"handoff_direction": "continue"},
])
def test_mcp_with_private_context_keeps_chrome(routes, monkeypatch, private):
    worker, sent, chrome = routes
    runtime = object.__new__(JarvisRuntime)
    runtime.ollama = SimpleNamespace(pin_role=lambda role: nullcontext())
    monkeypatch.setattr(code_consent, "delegated_job", lambda runtime, job: nullcontext(job))
    monkeypatch.setattr(runtime, "_chat_job_inner", lambda job: worker.execute("browser_search", {"query": "일정"}))
    runtime._chat_job({"payload": {"origin": "mcp", "prompt": "일정", **private}})
    assert sent == [] and len(chrome) == 1


@pytest.mark.parametrize("route", ["chrome_empty", "chrome_blocked"])
def test_vendor_fallback_runs_chrome_once(routes, route):
    worker, sent, chrome = routes
    def send(provider, query, limit, key):
        sent.append(query)
        if route == "chrome_blocked":
            raise search_provider.ProviderRefused()
        return []

    worker.external_search.send = send
    args = {"engine": "naver", "query": "공개 일정 홈페이지"}
    with search_request("일정을 찾아줘", private_text=""):
        result = worker.execute("browser_search", args)
    assert result["search_route"] == route
    assert sent == [args["query"]] and [(call["engine"], call["query"]) for call in chrome] == [("google", args["query"])]
