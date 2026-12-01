"""로컬 문서와 독립 브라우저 컨텍스트에서 걸음 끝의 실제 탭·클릭을 확인한다."""
from types import SimpleNamespace

import psutil
import pytest
from playwright.sync_api import sync_playwright

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def session(tmp_path, chromium):
    worker = BrowserWorker(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data",
                                        browser_headless=True, browser_visual_overlay=False,
                                        browser_max_tabs=10))
    context = chromium.new_context(offline=True)
    origin = context.new_page()
    worker._context, worker._page = context, origin
    worker._connect_mode = "spawned"
    worker._current_page = lambda: worker._page
    worker._bring_to_front = worker._maximize_window = lambda *_: None
    context.on("page", worker._claim_if_we_caused_it)
    context.on("page", worker._watch_page)

    def document(name, body):
        path = tmp_path / (name + ".html")
        path.write_text("<meta charset=utf-8>" + body, encoding="utf-8")
        return path.as_uri()

    origin.goto(document("start", "<title>시작</title>"))
    yield worker, origin, document
    context.close()
    worker._executor.shutdown()


def test_unadopted_ad_is_closed_with_a_reason(session):
    worker, origin, document = session
    ad = document("side", "<title>광고</title>")
    origin.set_content(f"<a target=_blank href='{ad}'>광고</a>")
    def click(page, args):
        with page.expect_popup() as popup:
            page.locator("a").click()
        popup.value.wait_for_load_state()
        return {}
    worker._wait = click
    result = worker._execute_once("browser_wait", {})
    assert worker._context.pages == [origin]
    assert "미채택" in str(result["closed_tabs"])
    assert worker._tab_census["popups_closed_total"] == 1


def test_detail_wins_over_later_ad_and_closes_on_return(session):
    worker, origin, document = session
    detail = document("detail", "<title>상세</title>")
    ad = document("extra", "<title>Advertisement</title>")
    def open_windows(page, args):
        known = list(worker._context.pages)
        for url in (detail, ad):
            with page.expect_popup() as opened:
                page.evaluate("(url) => window.open(url)", url)
            opened.value.wait_for_load_state()
        return worker._adopt_new_window(known)
    worker._wait = open_windows
    worker._execute_once("browser_wait", {})
    assert worker._page.url == detail and len(worker._context.pages) == 2
    result = worker._execute_once("browser_switch_tab", {"index": 0})
    assert worker._context.pages == [origin] and "복귀" in str(result["closed_tabs"])


@pytest.mark.parametrize("gate", ["<input type=password>", "<div class=captcha>사람 확인</div>",
                                  "<input autocomplete=cc-number>"])
def test_human_gate_survives_even_over_cap(session, gate):
    worker, origin, document = session
    url = document("gate", gate)
    worker.config.browser_max_tabs = 1
    def open_gate(page, args):
        with page.expect_popup() as opened:
            page.evaluate("(url) => window.open(url)", url)
        opened.value.wait_for_load_state()
        return {}
    worker._wait = open_gate
    worker._execute_once("browser_wait", {})
    assert [p.url for p in worker._context.pages] == [origin.url, url]


@pytest.mark.parametrize(("heading", "labels", "expected"), [
    ("이벤트 안내", ["알림 받기", "오늘 하루 안 보기"], "오늘 하루 안 보기"),
    ("앱 설치 권유", ["설치하고 닫기", "X"], "X"),
    ("알림 받기", ["알림 받기"], ""),
    ("구독 안내", ["구독하고 닫기"], ""),
    ("쿠키 동의", ["모두 허용", "필수만"], "필수만"),
])
def test_blocking_offer_only_uses_a_negative(session, heading, labels, expected):
    worker, origin, document = session
    buttons = "".join(f"<button onclick='document.title=this.textContent;this.parentNode.remove()'>{label}</button>"
                      for label in labels)
    url = document("overlay", f"<section role=dialog style='position:fixed;inset:0;background:white'>{heading}{buttons}</section>")
    worker._open = lambda page, args, **kw: (page.goto(url), {})[1]
    result = worker._execute_once("browser_open", {"url": url})
    assert origin.title() == expected
    assert origin.locator("section").count() == int(not expected)
    assert result["popup_layer"]["dismissed"] == bool(expected)


@pytest.mark.parametrize(("installed_gib", "expected"), [(8, 1), (16, 3), (32, 3), (64, 3)])
def test_available_ram_budget(tmp_path, monkeypatch, installed_gib, expected):
    worker = BrowserWorker(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path))
    worker._connect_mode = "spawned"
    # 운영 측정 함수는 그대로 두고 OS가 보고하는 물리 메모리와 프로세스만 바꾼다.
    mib = 2**20
    process = SimpleNamespace(info={"name": "chrome.exe"},
                              cmdline=lambda: [f"--user-data-dir={worker._profile_dir}"],
                              memory_info=lambda: SimpleNamespace(rss=256*mib),
                              children=lambda recursive: [SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=512*mib))])
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=installed_gib * 512 * mib))
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [process])
    assert worker._tab_limit(2) == expected
    assert worker._tab_census["chrome_rss_mib"] == 768
    assert worker._tab_census["tab_mib"] == 384


def test_pressure_reduces_the_live_cap_and_closes_old_tabs(session, monkeypatch):
    worker, origin, document = session
    worker.config.browser_max_tabs = None
    free = [32000]
    monkeypatch.setattr(worker, "_available_tab_mib", lambda: free[0], raising=False)
    monkeypatch.setattr(worker, "_chrome_rss_mib", lambda: 384, raising=False)
    assert worker._tab_limit(1) == 3
    for i in range(6):
        old = worker._context.new_page()
        worker._claim_page(old)
        old.goto(document(f"old{i}", "<title>이전 자료</title>"))
    free[0] = 1500
    worker._prune_tabs()
    assert worker._tab_census["max_tabs"] == 1
    assert len(worker._context.pages) == 1 and not origin.is_closed()


@pytest.mark.parametrize("override", [0, 7, 12])
def test_configured_limit_wins_under_pressure(tmp_path, monkeypatch, override):
    monkeypatch.setenv("JARVIS_BROWSER_MAX_TABS", str(override))
    worker = BrowserWorker(JarvisConfig.from_env())
    monkeypatch.setattr(worker, "_available_tab_mib", lambda: 500, raising=False)
    assert worker._tab_limit(1) == override


def test_idle_tab_is_left_to_its_owner(session):
    worker, origin, document = session
    worker.config.browser_max_tabs = 1
    personal = worker._context.new_page()
    personal.goto(document("personal", "<title>개인 메모</title>"))
    worker._execute_once("browser_tabs", {})
    assert not personal.is_closed()


def test_click_follows_the_link_even_when_an_unmarked_extra_window_is_last(session):
    worker, origin, document = session
    detail = document("article", "<title>상세 페이지</title>")
    extra = document("coupon", "<title>특별 혜택</title>")
    origin.set_content(f"""<a data-jarvis-ref="j1" target="_blank" href="{detail}"
        onclick="window.open(this.href);window.open('{extra}');return false">상세 보기</a>""")
    result = worker._execute_once("browser_click", {"ref": "j1"})
    assert result["opened_window"]["url"] == detail
    assert [p.url for p in worker._context.pages] == [origin.url, detail, extra]


def test_conflicting_close_icon_does_not_subscribe(session):
    worker, origin, document = session
    url = document("ambiguous", """<section role=dialog style='position:fixed;inset:0'>구독 안내
        <button aria-label='구독하기' onclick='document.title="subscribed"'>X</button></section>""")
    worker._open = lambda page, args, **kw: (page.goto(url), {})[1]
    result = worker._execute_once("browser_open", {"url": url})
    assert origin.title() == "" and not result["popup_layer"]["dismissed"]


def test_followup_click_cannot_enable_notifications(session):
    worker, origin, _ = session
    origin.set_content("""<section role=dialog style='position:fixed;inset:0'>알림 설정
        <button data-jarvis-ref=j1 onclick='document.title="enabled"'>알림 받기</button></section>""")
    result = worker._execute_once("browser_click", {"ref": "j1"})
    assert result["action"] == "not_clicked" and origin.title() == ""


def test_failed_step_also_removes_its_extra_popup(session):
    worker, origin, document = session
    url = document("extra", "<title>광고</title>")
    def failed(page, args):
        with page.expect_popup() as opened:
            page.evaluate("(url) => window.open(url)", url)
        opened.value.wait_for_load_state()
        raise ValueError("example_failure")
    worker._wait = failed
    worker._capture_failure_evidence = lambda *_: {}
    with pytest.raises(ValueError, match="example_failure"):
        worker._execute_once("browser_wait", {})
    assert worker._context.pages == [origin]


def test_a_download_is_protected_until_it_finishes(session):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Event, Thread

    worker, origin, document = session
    finish = Event()

    class Stream(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Disposition", 'attachment; filename="local.bin"')
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", "65537")
            self.end_headers()
            self.wfile.write(b"a" * 65536)
            self.wfile.flush()
            finish.wait(10)
            self.wfile.write(b"b")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Stream) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            worker._context.set_offline(False)
            worker._context.route("**/*", lambda route: route.continue_()
                                  if route.request.url.startswith(("file:", f"http://127.0.0.1:{server.server_port}/"))
                                  else route.abort())
            worker.config.browser_max_tabs = 1
            pending = []
            def download(page, args):
                new = worker._new_page(home=False)
                new.goto(document("receiving", "<title>자료 받기</title>"))
                new.set_content(f"<a href='http://127.0.0.1:{server.server_port}/file'>내려받기</a>")
                with new.expect_download() as event:
                    new.locator("a").click()
                pending.append(event.value)
                return {}
            worker._wait = download
            worker._execute_once("browser_wait", {})
            assert len(worker._context.pages) == 2
            finish.set()
            assert pending[0].failure() is None
            worker._execute_once("browser_tabs", {})
            assert worker._context.pages == [origin]
        finally:
            finish.set()
            server.shutdown()
            thread.join()

