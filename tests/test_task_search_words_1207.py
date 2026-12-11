"""12-07 맥 판: 본 적 없는 주소를 열려다 사람 요청문이 통째로 구글 검색어가 됐다.

주소에서 낱말을 못 뽑으면 요청문으로 검색하지 않고, 모델에게 짧은 검색어를 직접 쓰라고 돌려준다.
"""
from test_browser_popup_budget_1201 import chromium, session  # noqa: F401
from test_chrome_first_1201 import start_job

TASK = "손자리 너가봤을떄 손자리의 가장 큰 소비자의 혜자는 머라고보노 너가 전수조사를 해주라 깃허브부터"


def _wire(worker, page, monkeypatch):
    searched = []
    monkeypatch.setattr(worker, "_search", lambda _, args: searched.append(args) or {"action": "searched", **args})
    monkeypatch.setattr(worker, "_goto_with_dates", lambda _, url: None)
    monkeypatch.setattr(worker, "_wait_until_operable", lambda _: {"count": 0, "ms": 0, "polls": 0})
    page.set_content("<p>빈 화면</p>")
    return searched


def test_wordless_unseen_address_asks_model_not_google(session, monkeypatch):
    worker, page, _ = session
    start_job(worker, TASK)
    searched = _wire(worker, page, monkeypatch)
    result = worker._open(page, {"url": "https://example.test/2026/12"})
    assert result["action"] == "search_words_needed"
    assert "browser_search" in result["instruction"]
    assert searched == []


def test_unseen_address_with_words_still_searches_those_words(session, monkeypatch):
    worker, page, _ = session
    start_job(worker, TASK)
    searched = _wire(worker, page, monkeypatch)
    result = worker._open(page, {"url": "https://example.test/orgs/sonjari/repositories"})
    assert result["action"] == "searched"
    query = searched[-1]["query"]
    assert "sonjari" in query and "repositories" in query
    for word in ("너가봤을떄", "혜자는", "머라고보노"):
        assert word not in query
