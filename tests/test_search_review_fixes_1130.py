"""바깥 검색 별도 검토 8건(generated_reports/fix_all_1130/review_search_out.md) 중 클로드가 고친 것 (11-30).

#2 바깥 결과도 도착지 검사 · #3 6자리 숫자는 업체로 안 보냄 · #1 등록된 비밀은 어느 검색창에도 · #4 주소 꼬리(#results)
#5 503 + Retry-After 쉬기 · #7 로그인 화면은 상세가 아님 · #8 한글 도메인 = 퓨니코드.
#6(저장 실패 뒤 재시작)은 디스크에 못 쓰는 상태라 더 할 것이 없어 그대로 두었다 — external_search.py 주석.
"""
import httpx
import pytest

from alture_jarvis import search_provider
from alture_jarvis.external_search import ExternalSearch, VERSION, private_query
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis.search_scope import SearchScope


def _service(tmp_path, send, clock=lambda: 1_000.0):
    service = ExternalSearch(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), send=send, clock=clock)
    service.configure({"enabled": True, "provider": "exa-key", "key": "fixture-search-key", "version": VERSION, "consent": True})
    return service


def test_six_digit_code_is_not_sent_to_a_provider(tmp_path):
    hits = []
    service = _service(tmp_path, lambda *a: hits.append(a) or [{"rank": 1, "url": "https://example.org/a", "title": "t"}])
    assert service.lookup({"query": "123456"}, user_text="인증번호 123456 공개 안내 찾아줘", private_text="")[2] == "chrome_private_or_scoped"
    assert hits == []
    # 네 자리(연도)는 그대로 보낸다.
    assert service.lookup({"query": "2026 일정"}, user_text="2026 일정 찾아줘", private_text="")[2] == "external"


FAKE_KEY = "sk-" + "test-ABCDEFGHIJKLMNOPQRSTUV"  # 가짜 값 — 공개판 비밀 검사에 안 걸리게 나눠 적는다


def test_known_secret_is_kept_out_of_every_search_box():
    known = KnownSecrets()
    known.learn(FAKE_KEY, "TEST_KEY")
    assert private_query(FAKE_KEY + " 오류", known) == "known_secret"
    # 페이지에서 읽은 상품번호로 다시 찾는 정상 검색은 막지 않는다(두더지 잡기 방지).
    assert private_query("이케아 70411545", known) == ""
    assert private_query("person@example.invalid", known) == ""


def test_retry_after_on_503_rests_the_provider(tmp_path):
    now = [1_000.0]
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(503, headers={"Retry-After": "3600"})

    def send(provider, query, limit, key):
        return search_provider.search(provider, query, limit, key, transport=httpx.MockTransport(handler))

    service = _service(tmp_path, send, clock=lambda: now[0])
    assert service.lookup({"query": "공개 일정"}, user_text="공개 일정 찾아줘", private_text="")[2] == "chrome_blocked"
    assert service.lookup({"query": "공개 일정"}, user_text="공개 일정 찾아줘", private_text="")[2] == "chrome_blocked"
    assert len(calls) == 1
    now[0] += 3601
    service.lookup({"query": "공개 일정"}, user_text="공개 일정 찾아줘", private_text="")
    assert len(calls) == 2


def test_429_still_rests_a_full_day(tmp_path):
    now = [1_000.0]
    calls = []

    def send(provider, query, limit, key):
        handler = lambda request: calls.append(1) or httpx.Response(429, headers={"Retry-After": "5"})
        return search_provider.search(provider, query, limit, key, transport=httpx.MockTransport(handler))

    service = _service(tmp_path, send, clock=lambda: now[0])
    service.lookup({"query": "공개 일정"}, user_text="공개 일정 찾아줘", private_text="")
    now[0] += 3600
    assert service.lookup({"query": "공개 일정"}, user_text="공개 일정 찾아줘", private_text="")[2] == "chrome_blocked"
    assert len(calls) == 1


def test_login_screen_is_not_the_detail_page():
    scope = SearchScope.parse("site:example.org 2026")
    assert not scope.landed("https://example.org/article/7", "https://example.org/login", "Login")
    assert not scope.landed("https://example.org/article/7", "https://example.org/article/7", "로그인 | Example")
    assert scope.landed("https://example.org/article/7", "https://example.org/article/7", "2026 공지 - Example")
    # 기사 제목에 낱말이 들어 있을 뿐인 것은 막지 않는다.
    assert scope.landed("https://example.org/a/1", "https://example.org/a/1", "How to fix login errors in Chrome")


def test_korean_domain_matches_its_punycode():
    puny = "예시.한국".encode("idna").decode()
    scope = SearchScope.parse("site:예시.한국 일정")
    assert scope.accepts(f"https://{puny}/notice") and scope.accepts("https://예시.한국/notice")
    assert SearchScope.parse(f"site:{puny} 일정").domain == puny


def test_external_result_landing_uses_the_same_site_rule():
    scope = SearchScope.for_url("https://www.ikea.com/kr/ko/p/billy-123/")
    assert scope.landed("https://www.ikea.com/kr/ko/p/billy-123/", "https://www.ikea.com/kr/ko/p/billy-123/?x=1", "BILLY")
    assert not scope.landed("https://www.ikea.com/kr/ko/p/billy-123/", "https://evil.example/p", "x")
    assert not scope.landed("https://www.ikea.com/kr/ko/p/billy-123/", "https://www.ikea.com/kr/ko/login", "로그인")
