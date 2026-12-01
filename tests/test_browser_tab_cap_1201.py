import subprocess
import time

from playwright.sync_api import sync_playwright

from test_browser_tab_exatabs import Context, Page
from test_browser_tab_pile import _worker


def test_seven_previous_tabs_only_spend_their_own_excess(tmp_path):
    worker = _worker(tmp_path, browser_max_tabs=3)
    old = [Page(str(i)) for i in range(7)]
    people = [Page("personal" + str(i)) for i in range(5)]
    worker._context = Context([*people, *reversed(old)])
    worker._page = people[-1]
    for page in old:
        worker._claim_page(page)
    worker.forget_results()
    assert worker._prune_tabs() == 4
    assert worker._context.pages == [*people, *reversed(old[4:])]
    assert worker._prune_tabs() == 0


def test_hidden_window_needs_its_own_visible_tab(tmp_path, monkeypatch):
    worker = _worker(tmp_path, browser_max_tabs=1, browser_headless=False)
    old, work = Page("old"), Page("work", "visible")
    worker._context, worker._page = Context([old, work]), work
    worker._connect_mode = "attached"
    worker._native_tab_visibility = True
    for page in (old, work):
        worker._claim_page(page)
    states = {old: (1, "hidden"), work: (2, "visible")}
    monkeypatch.setattr(worker, "_native_tab_state", states.get, raising=False)
    assert worker._prune_tabs() == 0
    assert worker._tab_census["kept_by_reason"]["foreground_or_unknown"] == 1
    states[work] = (1, "visible")
    assert worker._prune_tabs() == 1 and not work.closed


def test_visible_chrome_with_old_ticket_pages_and_a_current_login(tmp_path, monkeypatch):
    worker = _worker(tmp_path, browser_max_tabs=3, browser_headless=False)
    profile = tmp_path / "isolated-profile"
    with sync_playwright() as driver:
        chrome = subprocess.Popen([
            driver.chromium.executable_path, f"--user-data-dir={profile}",
            "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
            "--disable-search-engine-choice-screen", "--no-sandbox", "--disable-background-networking",
            "--disable-backgrounding-occluded-windows", "--window-position=-3000,0", "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port_file = profile / "DevToolsActivePort"
            deadline = time.monotonic() + 15
            while not port_file.exists() or not port_file.stat().st_size:
                assert chrome.poll() is None and time.monotonic() < deadline
                time.sleep(.05)
            worker._playwright = driver
            monkeypatch.setattr(worker, "_port_is_our_profile", lambda _: False)
            monkeypatch.setattr(worker, "_port_is_another_ontelic", lambda _: False)
            port = int(port_file.read_text().splitlines()[0])
            context = worker._context = worker._attach_chrome(port)
            context.set_default_timeout(5000)
            url = "https://example.test/tickets"
            context.route(url, lambda route: route.fulfill(
                content_type="text/html; charset=utf-8",
                body="<title>상영 시간</title><p>QR코드 찍고 입장하세요</p>"))
            # 12-01 클로드: 6갈래 회귀에서 붙자마자 첫 탭이 목록에 아직 없어 한 번 떨어짐(IndexError) — 최대 10초 기다린다.
            deadline = time.monotonic() + 10
            while not context.pages and time.monotonic() < deadline:
                time.sleep(0.1)
            personal = context.pages[0]
            old = []
            for _ in range(7):
                page = context.new_page()
                page.goto(url)
                worker._claim_page(page)
                old.append(page)
            worker.forget_results()
            worker._page = current = context.new_page()
            current.goto(url)
            current.set_content("<input type=password>")
            old[1].set_content("<input type=password>")
            others = [context.new_page() for _ in range(3)]
            old[0].bring_to_front()
            assert (len(context.pages), len(worker._our_pages)) == (12, 7)
            assert not worker._human_turn_tab(old[2])
            assert worker._human_turn_tab(old[1]) and worker._human_turn_tab(current)
            states = [page.evaluate("document.visibilityState") for page in old]
            assert worker._prune_tabs() == 4, (states, worker._tab_census)
            assert [page for page in old if page.is_closed()] == old[2:6]
            assert set(context.pages) == {personal, current, *others, old[0], old[1], old[6]}
            assert worker._tab_census["wanted_to_close"] == 4
            assert worker._tab_census["ours"] == 3
            assert worker._prune_tabs() == 0
            # 사이트가 보고하는 값이 바뀌어도 선택한 탭과 로그인 대기 탭은 남아야 한다.
            own_login = context.new_page()
            worker._claim_page(own_login)
            own_login.goto(url)
            own_login.set_content("<input type=password>")
            old[0].bring_to_front()
            old[0].evaluate("Object.defineProperty(document, 'visibilityState', {value:'hidden'})")
            worker._page = personal
            worker.config.browser_max_tabs = 1
            assert worker._prune_tabs() == 1 and old[6].is_closed()
            assert {old[0], old[1], current, own_login, personal, *others} == set(context.pages)
        finally:
            if chrome.poll() is None:
                chrome.terminate()
            chrome.wait(timeout=10)
