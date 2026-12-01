import json

import httpx
import pytest
from fastapi.testclient import TestClient

from alture_jarvis import search_provider
from alture_jarvis.api import create_app
from alture_jarvis.external_search import ExternalSearch, VERSION, search_request
from alture_jarvis.known_secrets import KnownSecrets, MASK_FAILED
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis.tool_gateway import ToolGateway
from alture_jarvis.result_budget import ResultFiles
from alture_jarvis.runtime import JarvisRuntime
from test_browser_deep_traversal import _worker, _Page, _Frame


@pytest.fixture(autouse=True)
def isolate_search_credentials(monkeypatch):
    monkeypatch.setattr("alture_jarvis.external_search.default_store", MemoryCredentialStore)


def choose(provider="tavily-key", **extra):
    if provider == "tavily-key":
        extra.setdefault("key", "fixture-search-key")
    return {"enabled": True, "provider": provider, "version": VERSION, "consent": True, **extra}


def test_settings_api_and_execution_share_consent(tmp_path, monkeypatch):
    worker = _worker(tmp_path, control_token="local-test")
    app = create_app(worker.config, start_services=False)
    client = TestClient(app)
    service = app.state.jarvis.external_search
    assert service is app.state.jarvis.browser.external_search
    path = "/v1/settings/external-search"
    headers = {"X-JARVIS-TOKEN": "local-test"}
    assert client.put(path, json=choose()).status_code == 401
    state = client.get(path, headers=headers).json()
    assert state["state"] == "off" and len(state["providers"]) == 3 and state["consented_at"] is None
    for invalid in ({"enabled": True}, choose(consent=False), choose(version=0), choose("other")):
        assert client.put(path, json=invalid, headers=headers).status_code == 400
    state = client.put(path, headers=headers, json=choose()).json()
    assert state["state"] == "ready" and state["consented_at"] and state["consent_version"] == VERSION
    monkeypatch.setenv("JARVIS_EXTERNAL_SEARCH_POLICY", "disabled")
    state = client.get(path, headers=headers).json()
    assert state["hidden"] and not state["providers"] and state["state"] == "off"
    assert client.put(path, headers=headers, json=choose()).status_code == 403
    service.send = lambda *a: pytest.fail("정책 중 전송")
    assert service.lookup({"query": "자료"}, user_text="자료 찾아줘", private_text="")[2] == "chrome"


def test_external_runs_before_chrome_and_stops_after_withdrawal(tmp_path, monkeypatch):
    worker = _worker(tmp_path)
    hits = []
    rows = [{"rank": 1, "url": "https://example.org/detail", "title": "새 일정"}]
    def send(*args):
        hits.append(args)
        return rows
    service = worker.external_search = ExternalSearch(tmp_path, KnownSecrets(), send=send)
    chrome = []
    def local(action, args):
        chrome.append((action, args["query"]))
        return {"action": "searched"}
    monkeypatch.setattr(worker, "_execute", local)
    args = {"query": "공개 일정", "__user_terms": True, "url": "https://private.invalid/page"}
    with search_request("공개 일정을 찾아줘", private_text=""):
        assert worker.execute("browser_search", args)["search_route"] == "chrome"
        service.configure(choose())
        result = worker.execute("browser_search", args)
        assert result["results"] == worker._last_results == rows
        assert result["search_note"] == "바깥 검색 사용" and len(chrome) == 1
        service.configure({"enabled": False})
        assert worker.execute("browser_search", args)["search_route"] == "chrome"
    service.configure(choose())
    assert worker.execute("browser_search", args)["search_route"] == "chrome_private_or_scoped"
    assert hits == [("tavily-key", "공개 일정", 12, "fixture-search-key")] and len(chrome) == 3


def test_job_scopes_user_words_and_discards_file_context(tmp_path, monkeypatch):
    from alture_jarvis.external_search import request_text
    worker = _worker(tmp_path)
    runtime = object.__new__(JarvisRuntime)
    worker.external_search = ExternalSearch(tmp_path, KnownSecrets(), send=lambda *a: [
        {"rank": 1, "url": "https://example.org/guide", "title": "자료"}])
    worker.external_search.configure(choose())
    def lookup(*args):
        return worker.execute("browser_search", {"query": "자료"})["search_route"]
    monkeypatch.setattr(worker, "_execute", lambda *a: {"action": "searched"})
    # 본문·기억을 아직 모으지 않은 진입점에서는 요청 글이 있어도 전송하지 않는다.
    monkeypatch.setattr(runtime, "_chat_job_inner", lambda job: (request_text.get(), lookup()))
    for extra, allowed in (({}, True), ({"attachments": ["file"]}, True), ({"origin": "mcp"}, True),
                           ({"handoff_direction": "continue"}, False)):
        route = runtime._chat_job({"payload": {"prompt": "자료 찾아줘", **extra}})
        assert route == ("자료 찾아줘" if allowed else "", "chrome_private_or_scoped")
        assert lookup() == "chrome_private_or_scoped"


@pytest.mark.parametrize("query,request_text", [
    ("연락 010-1234-5678", "연락 010-1234-5678"),
    ("메일 a@example.org", "메일 a@example.org"),
    ("192.168.0.7 자료", "192.168.0.7 자료"),
    ("https://private.local/자료", "https://private.local/자료"),
    (r"C:\docs\비공개", r"C:\docs\비공개"),
    ("자료\n두줄", "자료 두줄"),
    ("내부 localhost", "내부 localhost"),
    ("인증값 Alpha-Key-093", "인증값 Alpha-Key-093"),
])
def test_private_or_file_derived_query_stays_in_chrome(tmp_path, query, request_text):
    known = KnownSecrets()
    known.learn("Alpha-Key-093", "TEST")
    service = ExternalSearch(tmp_path, known, send=lambda *a: pytest.fail("외부 호출"))
    service.configure(choose())
    if known.hide(query)[1]:
        with pytest.raises(ValueError, match="search_query_has_secret"):
            service.lookup({"query": query}, user_text=request_text, private_text="")
        return
    assert service.lookup({"query": query}, user_text=request_text, private_text="")[2] == "chrome_private_or_scoped"


@pytest.mark.parametrize("code", [401, 402, 403, 404, 429])
def test_refusal_blocks_only_selected_vendor_across_restarts(tmp_path, code):
    calls = []
    def handle(req):
        calls.append(req.url.host)
        return httpx.Response(code)
    clock = [1000.]
    credentials = MemoryCredentialStore()
    def service():
        def send(*args):
            return search_provider.search(*args, transport=httpx.MockTransport(handle))
        return ExternalSearch(tmp_path, KnownSecrets(), clock=lambda: clock[0], send=send, credentials=credentials)
    current = service()
    current.configure(choose())
    query = {"query": "일정"}
    assert current.lookup(query, user_text="일정을 찾아줘", private_text="")[2] == "chrome_blocked"
    current = service()
    clock[0] += 86399
    assert current.lookup(query, user_text="일정을 찾아줘", private_text="")[2] == "chrome_blocked" and current.status()["state"] == "cooldown"
    assert calls == ["api.tavily.com"]
    clock[0] += 1
    assert current.status()["state"] == "ready"
    assert current.lookup(query, user_text="일정을 찾아줘", private_text="")[2] == "chrome_blocked" and calls == ["api.tavily.com"] * 2


@pytest.mark.parametrize("provider", ["exa-free", "parallel-free", "brave-key", "exa-key"])
def test_wire_has_only_search_inputs_and_receives_observed_links(provider):
    url = "https://example.org/calendar?id=2"
    rows = [{"title": "한글 일정", "url": url, "text": "본문은 넘기지 않는다"}]
    def handle(request):
        assert "cookie" not in request.headers
        if provider == "brave-key":
            assert request.method == "GET" and dict(request.url.params) == {"count": "5", "q": "일정"}
            assert request.headers["X-Subscription-Token"] == "test-key"
            return httpx.Response(200, json={"web": {"results": rows}})
        data = json.loads(request.content)
        if provider == "exa-key":
            assert request.headers["x-api-key"] == "test-key"
            assert data == {"query": "일정", "numResults": 5, "contents": {"highlights": True}}
            return httpx.Response(200, json={"results": rows})
        pytest.fail("지원하지 않는 업체로 전송")
    if provider.endswith("-free"):
        with pytest.raises(ValueError, match="search_provider_key_required"):
            search_provider.search(provider, "일정", 5, "", transport=httpx.MockTransport(handle))
        return
    result = search_provider.search(provider, "일정", 5, "test-key", transport=httpx.MockTransport(handle))
    assert result == [{"rank": 1, "url": url, "title": "한글 일정"}]


def test_key_absent_never_triggers_free_service(tmp_path):
    creds = MemoryCredentialStore()
    service = ExternalSearch(tmp_path, KnownSecrets(), credentials=creds, send=lambda *a: pytest.fail("익명 재시도"))
    assert service.configure(choose("brave-key"))["state"] == "needs_setup"
    assert service.lookup({"query": "일정"}, user_text="일정", private_text="")[2] == "chrome_needs_key"
    state = service.configure(choose("brave-key", key="test-only-key"))
    assert "test-only-key" not in str(state) + service.path.read_text()
    assert creds.read("Sonjari/search/brave-key") == "test-only-key"


def test_sse_returns_before_connection_closes():
    class Events(httpx.SyncByteStream):
        def __iter__(self):
            yield b": keepalive\n\n"
            packet = {"id": 1, "result": {"content": [{"type": "text", "text": "Title: 시험\nURL: https://example.org/1"}]}}
            data = ("data: " + json.dumps(packet, ensure_ascii=False) + "\r\n\r\n").encode()
            cut = data.index("시".encode()) + 1
            yield data[:cut]
            yield data[cut:]
            pytest.fail("응답 후 다음 사건을 기다렸다")
    def handle(req):
        return httpx.Response(200, stream=Events(), headers={"Content-Type": "text/event-stream"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert search_provider._mcp(client, "exa-free", "시험", 1)[0]["title"] == "시험"


def test_provider_refusal_reports_chrome_fallback_even_if_chrome_fails(tmp_path, monkeypatch):
    worker = _worker(tmp_path)
    def refused(*a):
        raise search_provider.ProviderRefused
    service = worker.external_search = ExternalSearch(tmp_path, KnownSecrets(), send=refused)
    service.configure(choose())
    monkeypatch.setattr(worker, "_execute", lambda *a: {"action": "searched"})
    with search_request("공개", private_text=""):
        assert "막혀서 크롬" in worker.execute("browser_search", {"query": "공개"})["search_note"]
        def broken(*args):
            raise RuntimeError("chrome_offline")
        monkeypatch.setattr(worker, "_execute", broken)
        with pytest.raises(RuntimeError, match="막혀서 크롬.*chrome_offline"):
            worker.execute("browser_search", {"query": "공개"})


def test_scoped_results_and_page_links_lead_only_to_matching_observed_detail(tmp_path, monkeypatch):
    worker = _worker(tmp_path)
    frame = _Frame([])
    page = _Page(frame)
    monkeypatch.setattr(worker, "_wait_until_operable", lambda p: {"count": 1, "polls": 1, "ms": 1})
    home = "https://example.org/"
    detail = home + "details?subject=2&year=2026"
    rows = [{"url": "https://example.org.other.test/2026", "title": "종목"},
            {"url": home + "2025", "title": "종목 2025"}, {"url": home, "title": "공식 안내"}]
    monkeypatch.setattr(worker, "_wait_for_results", lambda *a, **kw: {"results": rows, "blocked": False, "polls": 1})
    result = worker._search(page, {"query": "site:example.org 종목 2026", "engine": "google"})
    assert "site%3Aexample.org" in page.goto_calls[0]
    assert [r["url"] for r in result["results"]] == [home]
    worker._open_result(page, {"rank": 1})
    monkeypatch.setattr(frame, "evaluate", lambda *a: [{"href": home + "guide", "text": "안내"},
                                                       {"href": detail, "text": "보기", "nearby": "종목 2026"},
                                                       {"href": "https://other.test", "text": "종목"}])
    assert worker._links(page, {"limit": 1})["links"][0]["url"] == detail
    assert worker._open(page, {"url": detail})["action"] == "opened" and page.url == detail
    for wrong in (home, home + "index.html?utm_source=ref", "https://example.org.other.test/details", home + "2025"):
        monkeypatch.setattr(worker, "_goto_checked", lambda page, url: setattr(page, "url", wrong))
        with pytest.raises(RuntimeError, match="search_target_changed"):
            worker._open(page, {"url": detail})


@pytest.mark.parametrize("ok", [False, True])
def test_gateway_keeps_dictionary_when_redaction_fails(tmp_path, ok):
    class Fails:
        def for_storage(self, value):
            raise ValueError()
    gateway = object.__new__(ToolGateway)
    gateway.known_secrets = Fails()
    result = gateway._hide_known_secrets({}, {"ok": ok, "text": "private sample"})
    assert result == {"ok": ok, "error": MASK_FAILED, "redaction_failed": True}
    original = {"result": result}
    assert not ResultFiles(tmp_path).for_model("job", 1, original, original, 10)[1]
