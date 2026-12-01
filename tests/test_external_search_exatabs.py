import json
from datetime import datetime, timezone

import httpx
import pytest

from alture_jarvis import search_provider
from alture_jarvis.external_search import search_request
from test_external_search_1201 import routes
from test_external_search_context_1201 import search_job


@pytest.mark.parametrize("query", [
    "이번 주 서울 AI 무료 행사 찾아줘", "2026년 12월 서울 AI 밋업 무료 행사",
    "Claude meetup", "Bluetooth LE Audio", "Wi-Fi 7", "ThinkPad X1 사양",
    "test-driven development", "machine_learning 연구",
])
def test_public_english_reaches_provider(routes, query):
    worker, sent, chrome = routes
    with search_request("이번 주 서울 AI 무료 행사 찾아줘", private_text=""):
        result = worker.execute("browser_search", {"query": query, "engine": "bing"})
    assert sent == [query] and chrome == []
    assert result["search_note"] == "바깥 검색 사용"


@pytest.mark.parametrize("query,private", [
    ("서버 qa-lab", ""), ("buildbox에서", ""), ("git.internal", ""),
    ("copperleaf 일정", "비공개 Copperleaf 일정"), ("copperleaf의 일정", "Copperleaf"),
    ("public_copperleaf 일정", "Copperleaf"), ("copperleaf자료 일정", "Copperleaf"),
    ("field-unit에서", ""), ("현장 field-unit", ""), ("기록 old-field-unit-backup", ""),
    ("연결 db-prod-02", ""), ("인증값 Sample-Code-903", ""), ("문서 123 Sample Road", ""),
])
def test_internal_names_and_private_material_stay_local(routes, monkeypatch, query, private):
    monkeypatch.setattr("socket.gethostname", lambda: "field-unit")
    worker, sent, chrome = routes
    with search_request("일정 찾아줘", private_text=private):
        worker.execute("browser_search", {"query": query})
    assert not sent and len(chrome) == 1


@pytest.mark.parametrize("provider", ["exa-free", "exa-key"])
def test_native_news_filter(provider):
    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"id": 1, "result": {"content": []}, "results": []})
    if provider == "exa-free":
        with pytest.raises(ValueError, match="search_provider_key_required"):
            search_provider.search(provider, "일정", 2, "", transport=httpx.MockTransport(respond))
        assert not requests
    else:
        search_provider.search(provider, "일정", 2, "fixture", tab="news", period="week",
                               transport=httpx.MockTransport(respond))
        body, = requests
        assert body["category"] == "news"
        age = datetime.now(timezone.utc) - datetime.fromisoformat(body["startPublishedDate"])
        assert abs(age.total_seconds() - 7 * 86400) < 60



def test_current_mcp_request_uses_exa_through_runtime(search_job):
    task = "이번 주 서울 AI 무료 행사 찾아줘"
    query = "2026년 12월 서울 AI 밋업 무료 행사"
    assert search_job(task + "\n\n(돌려받을 항목 — 행사 제목)", query,
                      extra={"needs": ["행사 제목"], "mcp_task_text": task}) == ([query], [])


def test_engine_receipt_comes_first_for_the_step_display(routes):
    worker, _, chrome = routes
    with search_request("네이버에서 공개 일정 찾아줘", private_text=""):
        result = worker.execute("browser_search", {"query": "공개 일정", "engine": "bing", "tab": "news"})
    assert list(result)[0] == "search_note"
    assert "사용자 지정" in result["search_note"]
    assert chrome[0]["engine"] == "naver" and chrome[0]["_single_search_engine"]
