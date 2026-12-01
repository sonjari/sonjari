import json

import httpx
import pytest

from alture_jarvis import search_provider
from alture_jarvis.external_search import ExternalSearch, VERSION
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from test_browser_popup_budget_1201 import chromium, session


def start_job(worker, task):
    # 기준판도 같은 폼과 이동을 실제로 실행해 양쪽의 동작을 비교한다.
    worker.forget_results()
    worker.set_named_addresses(task)
    if hasattr(worker, "begin_browser_job"):
        worker.begin_browser_job("fixture", task)


def finish_job(worker):
    if hasattr(worker, "_finish_job_tabs"):
        worker._finish_job_tabs("fixture")


def test_new_and_upgraded_consent(tmp_path):
    service = ExternalSearch(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore())
    assert service.status()["state"] == "off"
    assert [p["id"] for p in service.status()["providers"]] == ["tavily-key", "exa-key", "brave-key"]
    assert service.status()["recommended_provider"] == "tavily-key"
    for old in ("exa-free", "parallel-free", "exa-key"):
        service.path.write_text(json.dumps({"provider": old, "consent_version": 1, "consented_at": 1}))
        assert service.status()["state"] == "off" and service.status()["provider"] is None
        assert "consent_version" not in json.loads(service.path.read_text())
        assert service.lookup({"query": "일정"}, user_text="일정", private_text="")[2] == "chrome"
    for old in ("exa-free", "parallel-free"):
        with pytest.raises(ValueError):
            service.configure(dict(provider=old, enabled=True, consent=True, version=VERSION))
    service.configure(dict(provider="tavily-key", enabled=True, consent=True, version=VERSION))
    assert service.lookup({"query": "일정"}, user_text="일정", private_text="")[2] == "chrome_needs_key"


@pytest.mark.parametrize("provider", ["tavily-key", "exa-key"])
def test_search_summary_is_bounded(provider):
    def respond(req):
        body = json.loads(req.content)
        if provider == "tavily-key":
            assert str(req.url) == "https://api.tavily.com/search"
            assert req.headers["Authorization"] == "Bearer fixture" and body["search_depth"] == "basic"
        else:
            assert body["contents"]["highlights"]
        return httpx.Response(200, json={"results": [{"url": "https://example.org/a", "title": "목록",
                              "content": "가" * 500, "highlights": ["가" * 500]}]})
    result, = search_provider.search(provider, "목록", 2, "fixture", transport=httpx.MockTransport(respond))
    assert result["검색 결과 요약"] == "가" * 400
    assert "body" not in result


def test_guessed_url_uses_search_and_observed_urls_open(session, monkeypatch):
    worker, page, _ = session
    start_job(worker, "항공권 일정 https://example.test/given")
    opened = []
    monkeypatch.setattr(worker, "_search", lambda _, args: {"action": "searched", **args})
    monkeypatch.setattr(worker, "_goto_with_dates", lambda _, url: opened.append(url))
    monkeypatch.setattr(worker, "_wait_until_operable", lambda _: {"count": 0, "ms": 0, "polls": 0})
    worker._last_results = [{"url": "https://example.test/result?id=2", "rank": 1}]
    page.set_content('<a href="https://example.test/link?x=1">링크</a>')
    result = worker._open(page, {"url": "https://example.test/result?id=7"})
    assert result["action"] == "searched" and "id=7" not in result["query"]
    for url in ("https://example.test/", "https://example.test/given", "https://example.test/result?id=2",
                "https://example.test/link?x=1"):
        worker._open(page, {"url": url})
        assert opened[-1] == url
    worker._open(page, {"url": "https://example.test/fixed?q=2"}, trusted=True)
    assert opened[-1].endswith("/fixed?q=2")


@pytest.mark.parametrize("attributes", ['target="_blank"', '''onclick="window.open(this.href); return false"'''])
def test_same_tab_link_and_login_popup(session, monkeypatch, attributes):
    worker, page, document = session
    start_job(worker, "일정")
    page.context.route("https://example.test/**", lambda route: route.fulfill(body="<title>자료</title>", content_type="text/html"))
    page.set_content(f'<a {attributes} href="https://example.test/detail">상세</a>')
    monkeypatch.setattr(worker, "_ref_locator", lambda *args: worker._page.locator("a"))
    worker._click(page, {"ref": "j1"})
    assert worker._page is page and len(page.context.pages) == 1 and page.url.endswith("/detail")
    page.set_content('<a target=_blank href="https://example.test/oauth">로그인</a>')
    worker._click(page, {"ref": "j2"})
    assert len(page.context.pages) == 2


def test_job_end_only_closes_its_own_spare_tabs(session):
    worker, page, document = session
    start_job(worker, "자료")
    extra = worker._new_page(home=False)
    extra.goto(document("detail", "<title>자료</title>"))
    blank = worker._new_page(home=False)
    human = page.context.new_page()
    human.goto(extra.url)
    login = worker._new_page(home=False)
    login.goto(document("identity", "<input type=password>"))
    finish_job(worker)
    assert blank.is_closed() and extra.is_closed()
    assert set(page.context.pages) == {page, human, login}


@pytest.mark.parametrize("human,unload", [(False, True), (True, True), (True, False)])
def test_leaving_search_form_keeps_human_edits(session, monkeypatch, human, unload):
    worker, page, _ = session
    start_job(worker, "일정")
    context = page.context
    context.route("https://example.test/**", lambda route: route.fulfill(
        content_type="text/html; charset=utf-8", body="<input id=q><input id=note>"))
    page.goto("https://example.test/start")
    worker._watch_dialogs(page)
    monkeypatch.setattr(worker, "_ref_locator", lambda *args: page.locator("#q"))
    page.locator("#q").click()
    worker._execute("browser_fill", {"ref": "j1", "value": "여수"})
    if human:
        page.locator("#note").fill("사람이 쓰던 글")
    if unload:
        page.evaluate("() => { window.onbeforeunload = e => { e.preventDefault(); e.returnValue = ''; }; }")
    result = worker._execute("browser_open", {"url": "https://example.test/"})
    assert bool(result.get("opened_in_new_tab")) == human
    assert len(context.pages) == (2 if human else 1)
    assert worker._page.url == "https://example.test/"
    if human:
        assert page.locator("#note").input_value() == "사람이 쓰던 글"
        finish_job(worker)
        assert page in context.pages


def test_google_challenge_uses_naver_once(tmp_path):
    from test_search_bot_check_late import _CHALLENGE, _Page, _worker
    from test_search_engine_cooldown import _hosts

    class GoogleChallenge(_Page):
        def body_text(self):
            return _CHALLENGE if "google.com" in self.url else "검색 결과"

    worker = _worker(tmp_path)
    page = GoogleChallenge(challenge_after=0)
    result = worker._search(page, {"query": "지역 일정", "_single_search_engine": True})
    assert _hosts(page.goto_calls) == ["google", "naver"] and result["engine"] == "naver"


@pytest.mark.parametrize("human", [True, False])
def test_site_search_from_a_form_uses_only_the_needed_tab(session, monkeypatch, human):
    worker, page, _ = session
    start_job(worker, "일정")
    page.context.route("https://example.test/**", lambda route: route.fulfill(
        content_type="text/html", body="<input id=q>" + "<input>" * 12))
    page.goto("https://example.test/list")
    monkeypatch.setattr(worker, "_ref_locator", lambda *args: page.locator("#q"))
    worker._fill(page, {"ref": "j1", "value": "검색"})
    if human:
        page.locator("input").last.fill("별도 작성")
    def search(here, args):
        if here.url.endswith("/list"):
            raise RuntimeError("site_search_box_not_found")
        return {"action": "site_searched"}
    monkeypatch.setattr(worker, "_site_search_here", search)
    assert worker._site_search(page, {"query": "일정"})["action"] == "site_searched"
    assert (worker._page is not page) == human
    assert len(page.context.pages) == (2 if human else 1)


def test_tavily_result_is_delivered_as_a_search_not_a_read(tmp_path):
    from alture_jarvis.external_search import search_request
    from test_browser_tab_pile import _worker

    worker = _worker(tmp_path)
    def send(provider, query, limit, key):
        assert (provider, key) == ("tavily-key", "fixture")
        return search_provider.search(provider, query, limit, key, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"results": [
                {"title": "일정", "url": "https://example.test/item", "content": "검색 업체가 보낸 설명"}]})))
    service = worker.external_search = ExternalSearch(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), send=send)
    service.configure(dict(enabled=True, consent=True, version=VERSION, provider="tavily-key", key="fixture"))
    with search_request("공개 일정", private_text=""):
        result = worker.execute("browser_search", {"query": "공개 일정"})
    assert result["action"] == "searched" and result["results"][0]["검색 결과 요약"] == "검색 업체가 보낸 설명"
    assert worker._reads_since_search == 0 and worker._context is None


def test_failed_site_search_keeps_a_window_the_person_is_viewing(session, monkeypatch):
    worker, page, _ = session
    start_job(worker, "일정")
    page.context.route("https://example.test/**", lambda route: route.fulfill(
        content_type="text/html", body="<input>" * 12))
    page.goto("https://example.test/form")
    page.locator("input").first.fill("작성 중")
    def missing(*args):
        raise RuntimeError("site_search_box_not_found")
    monkeypatch.setattr(worker, "_site_search_here", missing)
    monkeypatch.setattr(worker, "_background_tab", lambda *args: False)
    with pytest.raises(RuntimeError, match="site_search_box_not_found"):
        worker._site_search(page, {"query": "일정"})
    assert len(page.context.pages) == 2 and worker._page is page
