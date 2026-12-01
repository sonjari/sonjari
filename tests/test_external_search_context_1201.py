import base64

import pytest

from alture_jarvis.api import create_app
from alture_jarvis.external_search import search_request
from test_api import _config
from test_external_search_1201 import routes


@pytest.fixture
def search_job(tmp_path, routes, monkeypatch):
    worker, sent, chrome = routes
    runtime = create_app(_config(tmp_path), start_services=False).state.jarvis
    session = "search-context-test"

    def run(prompt, query, *, history="", extra=None, file_text=""):
        if history:
            runtime.memory.add_exchange(session, "앞 판 기록", history)
        class EndOfSearch(Exception):
            pass
        def agent_search(*args, **kwargs):
            if file_text:
                runtime.agent._record_observation(
                    job_id=kwargs["job_id"], step_number=1, name="local_read_text_file",
                    arguments={}, label="읽기", observation={"ok": True, "result": {"text": file_text}},
                    steps=[], messages=[], evidence_urls=[], last_action_ids={}, tool_numbers=set(),
                    tool_numbers_body=set(),
                )
            worker.execute("browser_search", {"query": query, "engine": "naver"})
            raise EndOfSearch
        monkeypatch.setattr(runtime.agent, "run", agent_search)
        job = runtime.enqueue("chat", "검색", {"prompt": prompt, "session_id": session, "origin": "mcp",
                                             "agent_mode": "browser", **(extra or {})})
        with pytest.raises(EndOfSearch):
            runtime._chat_job(runtime.store.get_job(job["id"]))
        return sent, [call["query"] for call in chrome]
    return run


@pytest.mark.parametrize("prompt,query", [
    ("큐넷에서 2026년 정보처리기사 시험 일정을 회차별로 원서접수, 필기시험, 합격 발표 날짜까지 엑셀로 정리해 줘",
     "큐넷 국가기술자격시험 홈페이지 2026 정보처리기사 시험 일정"),
    ("네이버 항공권 사이트에서 부산에서 일본 후쿠오카 까지가는 최저가 한번 알아봐줘",
     "부산 후쿠오카 항공권 최저가 12월 4일"),
    ("지역 행사를 알아봐줘", "축제 2026년 12월 4일 2회 3차"),
])
def test_actual_requests_use_provider(search_job, prompt, query):
    assert search_job(prompt, query) == ([query], [])


@pytest.mark.parametrize("source", ["history", "attachment", "needs", "reference", "handoff", "file"])
@pytest.mark.parametrize("borrowed", [True, False])
def test_only_terms_from_private_material_use_chrome(search_job, source, borrowed):
    private = "달무리 시제품"
    prompt = "그 일정 찾아줘"
    query = private + " 일정" if borrowed else "공휴일 일정"
    extra = {}
    if source == "attachment":
        extra["attachments"] = [{"name": "자료.txt", "mime_type": "text/plain",
                                 "data_base64": base64.b64encode(private.encode()).decode()}]
    elif source == "needs":
        extra.update(needs=[private], mcp_task_text=prompt)
        prompt += "\n\n(돌려받을 항목 — " + private + ")"
    elif source == "reference":
        extra["reference"] = private
    elif source == "handoff":
        extra.update(display_prompt=prompt, handoff_direction="continue")
        prompt = "인계 기록\n" + private
    result = search_job(prompt, query, history=private if source == "history" else "", extra=extra,
                        file_text=private if source == "file" else "")
    assert result == (([], [query]) if borrowed else ([query], []))


def test_current_request_authorizes_repeat_from_history(search_job):
    query = "달무리 시제품 일정"
    assert search_job(query, query, history=query) == ([query], [])


def test_legacy_scope_cannot_attest_to_private_material(routes):
    worker, sent, chrome = routes
    with search_request("공개 일정"):
        worker.execute("browser_search", {"query": "공개 일정"})
    assert sent == [] and len(chrome) == 1


def test_attachment_without_readable_text_keeps_chrome(search_job):
    attachment = {"name": "빈문서.txt", "mime_type": "text/plain",
                  "data_base64": base64.b64encode(b"   ").decode()}
    assert search_job("공개 일정", "공개 일정", extra={"attachments": [attachment]}) == ([], ["공개 일정"])


def test_common_words_in_history_do_not_block_the_provider_1201(search_job):
    """판 1a7a4f23: 모델이 다듬은 「2026 맥 Mac … 인기」가 대화 기록 · 고정 글에 그 낱말이 있다는 이유로 크롬으로 갔다."""
    prompt = "올해 나온 로컬 LLM 실행 프로그램 중에 맥에서 많이 쓰는 것 세 가지 알려줘"
    query = "2026 맥 Mac 로컬 LLM 실행 프로그램 인기"
    assert search_job(prompt, query, history="이 PC 는 Mac. 요즘 인기 있는 2026 년 계획") == ([query], [])


def test_shipped_static_text_is_public_vocabulary_but_private_names_still_block_1201() -> None:
    from alture_jarvis.external_search import _public_query
    asked = "로컬 LLM 실행 프로그램 알려줘"
    private = "달무리 시제품 · 하네스"
    assert _public_query("로컬 LLM 하네스", asked, private, public_text="손자리 하네스 안내") is True
    assert _public_query("로컬 LLM 하네스", asked, private) is False
    assert _public_query("달무리 시제품 일정", "그 일정 찾아줘", private, public_text="손자리 하네스 안내") is False
