import os
import subprocess
import time

import pytest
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


# ★ 12-11: 깃허브 시험기 이미지가 20261111 → 20261207 로 바뀐 뒤, 같은 코드 · 같은 시험(0.4.76 통과)이 두 번 연속 떨어졌다 —
#   화면 밖(-3000) 크롬 창이 시험기에선 「보이는지 모름」으로 잡혀 탭을 하나도 안 닫는다. 이 시험은 실제 화면이 있는 PC 가
#   필요하다 → 깃허브 시험기에서만 건너뛰고, 개발 PC 회귀에서는 계속 돈다(이 PC 12-11 세 번 통과).
@pytest.mark.skipif(bool(os.environ.get("GITHUB_ACTIONS")), reason="실제 화면이 있는 PC 가 필요 — 깃허브 시험기 이미지 20261207 에서 창 보임 판정이 다름")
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
            url = "https://example.test/tickets"
            context.route(url, lambda route: route.fulfill(
                content_type="text/html; charset=utf-8",
                body="<title>상영 시간</title><p>QR코드 찍고 입장하세요</p>"))
            # 12-01 클로드: 6갈래 회귀에서 붙자마자 첫 탭이 목록에 아직 없어 한 번 떨어짐(IndexError) — 최대 10초 기다린다.
            personal = context.pages[0] if context.pages else context.wait_for_event("page", timeout=15000)
            old = []
            for _ in range(7):
                page = context.new_page()
                page.goto(url)
                worker._claim_page(page)
                old.append(page)
            worker.forget_results()
            worker._page = current = context.new_page()
            current.goto(url)
            password_form = "() => document.body.appendChild(Object.assign(document.createElement('input'), {type:'password'}))"
            current.evaluate(password_form)
            old[1].evaluate(password_form)
            others = [context.new_page() for _ in range(3)]
            old[0].bring_to_front()
            assert (len(context.pages), len(worker._our_pages)) == (12, 7)
            assert not worker._human_turn_tab(old[2])
            assert worker._human_turn_tab(old[1]) and worker._human_turn_tab(current)
            protected = {personal, current, *others, old[0], old[1]}

            def prune_until(count):
                deadline = time.monotonic() + 15
                closed = 0
                attempts = []
                while closed < count:
                    n = worker._prune_tabs()
                    attempts.append((n, worker._tab_census["kept_by_reason"]))
                    assert worker._tab_census["wanted_to_close"] == n, attempts
                    assert protected <= set(context.pages), attempts
                    closed += n
                    assert closed <= count, attempts
                    if closed < count:
                        assert time.monotonic() < deadline, attempts
                        personal.wait_for_timeout(100)

            prune_until(4)
            remaining = [page for page in old[2:] if not page.is_closed()]
            assert len(remaining) == 1
            assert set(context.pages) == protected | set(remaining)
            assert worker._tab_census["ours"] == 3
            assert worker._prune_tabs() == 0
            # 사이트가 보고하는 값이 바뀌어도 선택한 탭과 로그인 대기 탭은 남아야 한다.
            own_login = context.new_page()
            worker._claim_page(own_login)
            own_login.goto(url)
            own_login.evaluate(password_form)
            protected.add(own_login)
            old[0].bring_to_front()
            old[0].evaluate("Object.defineProperty(document, 'visibilityState', {value:'hidden'})")
            worker._page = personal
            worker.config.browser_max_tabs = 1
            prune_until(1)
            assert remaining[0].is_closed()
            assert {old[0], old[1], current, own_login, personal, *others} == set(context.pages)
        finally:
            if chrome.poll() is None:
                chrome.terminate()
            chrome.wait(timeout=10)
