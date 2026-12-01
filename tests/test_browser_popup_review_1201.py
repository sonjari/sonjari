"""읽기 전용 검토의 아홉 입력. 브라우저와 메모리 측정의 경계에서 재현한다."""
from types import SimpleNamespace

import psutil
import pytest

from test_browser_popup_budget_1201 import chromium, session
from test_browser_tab_pile import _FakeContext, _FakePage, _worker


def test_1_personal_note_arrives_during_wait(session):
    worker, origin, document = session
    worker._connect_mode = "attached"
    def during_wait(page, args):
        worker._context.new_page().goto(document("personal", "<title>메모</title>"))
        return {}
    worker._wait = during_wait
    worker._execute_once("browser_wait", {})
    assert len(worker._context.pages) == 2
    assert id(worker._context.pages[-1]) not in worker._our_pages


@pytest.mark.parametrize("title", ["Choose an account", "QR", "PASS", "about:blank"])
def test_2_unidentified_child_waits_for_a_person(session, title):
    worker, origin, document = session
    worker.config.browser_max_tabs = 1
    url = "about:blank" if title == "about:blank" else document("next", f"<h1>{title}</h1>")
    def during_wait(page, args):
        with page.expect_popup() as popup:
            page.evaluate("url => window.open(url)", url)
        popup.value.wait_for_load_state()
        return {}
    worker._wait = during_wait
    worker._execute_once("browser_wait", {})
    assert len(worker._context.pages) == 2


def operate(worker, page, action):
    args = {"ref": "j1"}
    if action == "browser_press":
        args["key"] = "Enter"
    elif action == "browser_click_at":
        box = page.locator("[data-jarvis-ref=j1]").bounding_box()
        args = {"x": int(box["x"] + box["width"]/2), "y": int(box["y"] + box["height"]/2)}
    return worker._execute_once(action, args)


@pytest.mark.parametrize("action", ["browser_click", "browser_press", "browser_click_at"])
def test_3_redirect_and_coupon_are_both_preserved(session, action):
    worker, origin, document = session
    worker.config.browser_read_only = False
    worker.config.browser_max_tabs = 1
    final = document("article", "<title>상세</title>")
    redirect = document("redirect", f"<script>location.replace('{final}')</script>")
    coupon = document("offer", "<title>쿠폰</title>")
    origin.set_content(f"""<a data-jarvis-ref=j1 href="{redirect}" onclick="window.open(this.href);
        window.open('{coupon}');return false">상세 보기</a>""")
    operate(worker, origin, action)
    assert worker._page is origin
    worker._execute_once("browser_tabs", {})
    assert {p.url for p in worker._context.pages} == {origin.url, final, coupon}


@pytest.mark.parametrize("action", ["browser_press", "browser_click_at"])
def test_3_single_child_is_adopted(session, action):
    worker, origin, document = session
    worker.config.browser_read_only = False
    detail = document("target", "<title>상세</title>")
    origin.set_content(f'<a data-jarvis-ref=j1 target="_blank" href="{detail}">상세</a>')
    operate(worker, origin, action)
    assert worker._page.url == detail


def test_3_second_candidate_arrives_while_events_are_pumped(session):
    worker, origin, document = session
    detail = document("article", "<title>상세</title>")
    extra = document("offer", "<title>쿠폰</title>")
    known = list(worker._context.pages)
    with origin.expect_popup() as first:
        origin.evaluate("url => window.open(url)", detail)
    first.value.wait_for_load_state()
    origin.evaluate("url => setTimeout(() => window.open(url), 250)", extra)
    assert worker._adopt_new_window(known, wait_ms=800) is None
    assert worker._page is origin
    assert len(worker._ambiguous_pages) == 2


def test_4_reattachment_does_not_claim_old_download(tmp_path, monkeypatch):
    from playwright import sync_api
    worker = _worker(tmp_path, browser_max_tabs=1)
    worker.config.browser_download_dir = tmp_path
    root, transferring = [_FakePage(f"https://local.test/{i}") for i in range(2)]
    pages = [transferring, root]
    for page in pages:
        page.on = lambda *args: None
    context = _FakeContext(pages)
    context.on = context.set_default_timeout = context.set_default_navigation_timeout = lambda *a: None
    worker._connect_mode = "attached"
    worker._attached_is_ours = True
    worker._reattach_url = root.url
    worker._downloading[id(transferring)] = 1
    monkeypatch.setattr(sync_api, "sync_playwright", lambda: SimpleNamespace(start=lambda: object()))
    monkeypatch.setattr(worker, "_connect_context", lambda: context)
    for name in ("_watch_page", "_apply_download_dir", "_maximize_window", "_go_home", "_yield_new_window",
                 "_read_automation_flag", "_start_pump", "_evidence"):
        monkeypatch.setattr(worker, name, lambda *a, **kw: {})
    worker._ensure_started()
    worker._prune_tabs()
    assert not transferring.closed


def test_5_conflicting_reject_is_not_consent(session):
    worker, origin, _ = session
    origin.set_content("""<section role=dialog>Cookies
      <button data-jarvis-ref=j1>Accept all</button>
      <button aria-label="Accept all" onclick="document.title='accepted'">Reject all</button></section>""")
    operate(worker, origin, "browser_click")
    assert not origin.title()


def test_cookie_replacement_activates_verified_rejection(session):
    worker, origin, _ = session
    origin.set_content("""<section role=dialog>Cookies <button data-jarvis-ref=j1>Accept all</button>
        <button aria-label="Reject all" onclick="document.title='rejected'">Reject all</button></section>""")
    result = operate(worker, origin, "browser_click")
    assert result["consent_steered"] == "decline" and origin.title() == "rejected"


@pytest.mark.parametrize("action", ["browser_click", "browser_press", "browser_click_at"])
@pytest.mark.parametrize("label", ["", "Autoriser", "Accepter", "Allow"])
def test_6_unknown_button_in_a_layer_never_activates(session, action, label):
    worker, origin, _ = session
    worker.config.browser_read_only = False
    origin.set_content(f"""<section role=dialog style="position:fixed;inset:0">Stay in the loop
        <button data-jarvis-ref=j1 style="width:80px;height:30px" onclick="document.title='pressed'">{label}</button></section>""")
    operate(worker, origin, action)
    assert origin.title() == ""


@pytest.mark.parametrize("action", ["browser_click", "browser_press", "browser_click_at"])
def test_verified_negative_works_on_each_input_path(session, action):
    worker, origin, _ = session
    worker.config.browser_read_only = False
    origin.set_content("""<dialog open><button type=button data-jarvis-ref=j1
        aria-labelledby="decline" onclick="document.title='closed'"><span id=decline>닫기</span></button></dialog>""")
    operate(worker, origin, action)
    assert origin.title() == "closed"


def test_7_late_restoration_and_late_site_child_are_distinguished(session):
    worker, origin, document = session
    worker.config.browser_max_tabs = 6
    # 처음 한 장, 일하지 않는 동안 25장이 돌아온다.
    restored = [worker._context.new_page() for _ in range(25)]
    ad = document("late", "<title>Advertisement</title>")
    def step(page, args):
        with page.expect_popup() as result:
            page.evaluate("url => window.open(url)", ad)
        result.value.wait_for_load_state()
        # 이벤트 콜백이 정리보다 늦더라도 목록 차이와 실제 opener로 복구한다.
        worker._our_pages.clear()
        return {}
    worker._wait = step
    result = worker._execute_once("browser_wait", {})
    assert worker._context.pages == [origin, *restored]
    assert result["closed_tabs"] and worker._tab_census["ours"] == 0


def budget_worker(tmp_path):
    w = _worker(tmp_path)
    w._connect_mode = "spawned"
    pages = [_FakePage(f"https://local.test/{i}") for i in range(10)]
    w._context = _FakeContext(pages)
    w._page = pages[0]
    for page in pages:
        w._claim_page(page)
    return w


@pytest.mark.parametrize("free,rss", [(None, 3840), (32000, None)])
def test_8_missing_measurement_uses_default(tmp_path, monkeypatch, free, rss):
    worker = budget_worker(tmp_path)
    monkeypatch.setattr(worker, "_available_tab_mib", lambda: free)
    monkeypatch.setattr(worker, "_chrome_rss_mib", lambda: rss)
    assert worker._prune_tabs() == 7
    assert worker._tab_census["max_tabs"] == 3


def test_8_remeasure_after_each_close_and_recover(tmp_path, monkeypatch):
    worker = budget_worker(tmp_path)
    monkeypatch.setattr(worker, "_available_tab_mib", lambda: 256 if len(worker._context.pages) == 10 else 32000)
    monkeypatch.setattr(worker, "_chrome_rss_mib", lambda: 3840)
    assert worker._prune_tabs() == 7
    assert worker._tab_census["max_tabs"] == 3


@pytest.mark.parametrize("configured", [7, None])
def test_9_process_enumeration_denied(tmp_path, monkeypatch, configured):
    worker = budget_worker(tmp_path)
    worker.config.browser_max_tabs = configured
    calls = []
    def denied(*args):
        calls.append(True)
        raise psutil.AccessDenied()
    monkeypatch.setattr(psutil, "process_iter", denied)
    assert worker._tab_limit(10) == (3 if configured is None else configured)
    assert bool(calls) == (configured is None)


def test_2_inflight_navigation_preserves_the_old_document(session):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Event, Thread

    worker, origin, document = session
    worker.config.browser_max_tabs = 1
    old = worker._new_page(home=False)
    old.goto(document("previous", "<title>이전 작업</title>"))
    release = Event()
    responded = Event()

    class Delayed(BaseHTTPRequestHandler):
        def do_GET(self):
            release.wait(3)
            responded.set()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<title>done</title>")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Delayed) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/next"
        worker._context.route("**/*", lambda route: route.continue_() if route.request.url == url else route.abort())
        worker._context.set_offline(False)
        try:
            with old.expect_request(url):
                old.evaluate("url => {setTimeout(() => location.assign(url), 0)}", url)
            assert worker._prune_tabs() == 0
            assert not responded.is_set(), "걸음 정리가 다음 문서의 응답까지 기다렸다"
            release.set()
            old.wait_for_url(url, wait_until="load")
            assert worker._prune_tabs() == 1 and not origin.is_closed()
        finally:
            release.set()
            server.shutdown()
            thread.join()
