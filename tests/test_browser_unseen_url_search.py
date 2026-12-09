from unittest.mock import Mock

import pytest

from alture_jarvis.external_search import ExternalSearch
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from test_browser_tab_pile import _FakePage, _worker


TASK = "그 우리가 이제 헤르메스에 플러그인으로 들어갔거든 너가 헤르메스에서 찾아줘"
QUERY_URL = "https://github.com/search?q=repo%3ANousResearch%2Fhermes-agent+%EC%86%90%EC%9E%90%EB%A6%AC&type=code"
PATH_URL = "https://github.com/NousResearch/hermes-agent/search?q=손자리"


@pytest.fixture
def browser(tmp_path, monkeypatch):
    worker = _worker(tmp_path)
    worker.begin_browser_job("first", TASK)
    worker._page = _FakePage("about:blank")
    search = Mock(side_effect=lambda page, args: {"action": "searched", **args})
    monkeypatch.setattr(worker, "_search", search)
    return worker


def open_url(browser, url):
    return browser._open(browser._page, {"url": url})


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:65489/index.html",
    "http://localhost:8000/",
    "http://[::1]:8000/index.html?checkInDate=2026-12-07#section",
])
def test_open_loopback_uses_the_exact_preview_url(browser, monkeypatch, url):
    go = Mock(side_effect=lambda page, target: setattr(page, "url", target))
    monkeypatch.setattr(browser, "_goto_checked", go)
    monkeypatch.setattr(browser, "_goto_with_dates", Mock(side_effect=AssertionError("address rewrite")))
    monkeypatch.setattr(browser, "_search_like_a_person", Mock(side_effect=AssertionError("human search")))
    monkeypatch.setattr(browser, "_wait_until_operable", lambda page: {"count": 1, "ms": 0, "polls": 1})
    result = open_url(browser, url)
    assert result["action"] == "opened" and result["url"] == url
    go.assert_called_once_with(browser._page, url)
    browser._search.assert_not_called()


def test_loopback_lookalike_keeps_external_url_grounding(browser):
    result = open_url(browser, "http://localhost.example.test/index.html")
    assert result["action"] == "search_words_needed"


@pytest.mark.parametrize("url", [QUERY_URL, PATH_URL])
def test_search_uses_requested_url_terms(browser, url):
    result = open_url(browser, url + "&utm_source=campaign")
    assert result["engine"] == "google"
    query = result["query"]
    assert all(term in query for term in ("github.com", "NousResearch", "hermes-agent", "손자리"))
    assert all(word not in query.split() for word in ("그", "우리가", "이제", "campaign", "code", "search"))


def test_wordless_url_asks_model_for_words_not_task_text(browser):
    # 12-07: 과제 글 앞 낱말로 대신 검색하던 길은 대화체 요청에서 요청문 통째 검색이 됐다 → 모델에게 검색어를 쓰게 돌려준다.
    browser.begin_browser_job("second", "네이버에서 지역 일정 찾아줘")
    result = open_url(browser, "https://example.test/www/search/index.html/123?p=2&utm_source=campaign")
    assert result["action"] == "search_words_needed"
    assert "browser_search" in result["instruction"]
    browser._search.assert_not_called()


def test_search_redirect_only_once_per_job(browser):
    assert open_url(browser, QUERY_URL)["action"] == "searched"
    for url in (QUERY_URL, PATH_URL):
        result = open_url(browser, url)
        browser._search.assert_called_once()
        assert "browser_open_result" in result["instruction"]
    assert open_url(browser, PATH_URL.replace("손자리", "다른검색어"))["action"] == "searched"

    browser.park_browser_job("first")
    browser.begin_browser_job("second", TASK)
    assert open_url(browser, QUERY_URL)["action"] == "searched"
    browser.finish_browser_job("second")
    browser.begin_browser_job("first", TASK)
    assert "browser_open_result" in open_url(browser, QUERY_URL)["instruction"]
    assert browser._search.call_count == 3


def test_search_blocks_secret_in_decoded_url(browser):
    url = "https://example.test/search?q=" + "%41" * 32
    with pytest.raises(ValueError, match="search_query_has_secret"):
        open_url(browser, url)
    browser._search.assert_not_called()


def test_search_blocks_saved_credential_in_path(browser, tmp_path):
    credentials = MemoryCredentialStore()
    credentials.write("Sonjari/search/brave-key", "fixture-key")
    browser.external_search = ExternalSearch(tmp_path, KnownSecrets(), credentials=credentials)
    with pytest.raises(ValueError, match="search_query_has_secret"):
        open_url(browser, "https://example.test/catalog/fixture%2Dkey")
    browser._search.assert_not_called()
