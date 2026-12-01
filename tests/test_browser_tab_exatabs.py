import time
import sqlite3
from contextlib import closing
from types import SimpleNamespace

from playwright.sync_api import sync_playwright

from test_browser_tab_pile import _FakeContext, _FakePage, _worker


class Page(_FakePage):
    def __init__(self, target, visibility="hidden"):
        super().__init__("https://example.invalid/same")
        self.target = target
        self.visibility = visibility

    def evaluate(self, script):
        if "visibilityState" in script:
            if self.visibility is None:
                raise RuntimeError("disconnected")
            return self.visibility
        return super().evaluate(script)


class Context(_FakeContext):
    def new_cdp_session(self, page):
        return SimpleNamespace(send=lambda _: {"targetInfo": {"targetId": page.target}},
                               detach=lambda: None)


def test_restart_prunes_oldest_owned_target_even_if_all_urls_match(tmp_path):
    first = _worker(tmp_path, browser_max_tabs=3)
    old = [Page(name) for name in ("oldest", "middle", "recent")]
    first._context = Context(old)
    for page in old:
        first._claim_page(page)
    worker = _worker(tmp_path, browser_max_tabs=3)
    # CDP 연결이 바뀌면 Python 객체와 열거 순서가 바뀔 수 있다.
    reconnected = [Page(p.target) for p in reversed(old)]
    worker._context = Context(reconnected)
    worker._restore_owned_tabs(reconnected)
    new = Page("new")
    worker._context._pages.append(new)
    worker._page = new
    worker._claim_page(new)
    assert worker._prune_tabs() == 1
    assert [p.target for p in worker._context.pages] == ["recent", "middle", "new"]


def test_visible_unknown_and_personal_tabs_survive_overflow(tmp_path):
    worker = _worker(tmp_path, browser_max_tabs=1)
    visible, unknown, personal, current = Page("front", "visible"), Page("unknown", None), Page("person"), Page("current")
    worker._context = Context([visible, unknown, personal, current])
    worker._page = current
    for page in (visible, unknown, current):
        worker._claim_page(page)
    assert worker._prune_tabs() == 0
    assert len(worker._context.pages) == 4



def test_real_chromium_targets_survive_a_worker_reconnect(tmp_path):
    profile = tmp_path / "isolated-profile"
    document = tmp_path / "page.html"
    document.write_text("<title>공개 자료</title>", encoding="utf-8")
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(profile, headless=True, args=["--remote-debugging-port=0"])
        try:
            # 크롬은 이 파일을 띄운 뒤에 쓴다 — 느린 CI 에서는 바로 읽으면 아직 없다(12-02 공개 CI).
            active = profile / "DevToolsActivePort"
            deadline = time.monotonic() + 10
            while not active.is_file() and time.monotonic() < deadline:
                time.sleep(0.1)
            port = active.read_text().splitlines()[0]
            first = _worker(tmp_path, browser_max_tabs=3)
            first._context = context
            personal = context.pages[0]
            personal.goto(document.as_uri())
            for _ in range(3):
                page = first._new_page(home=False)
                page.goto(document.as_uri())
            with closing(sqlite3.connect(first._tab_ledger)) as db:
                rows = db.execute("SELECT target, first_url, opened FROM tabs ORDER BY opened, rowid").fetchall()
            assert len({target for target, _, _ in rows}) == 3
            assert all(url == "about:blank" and opened > 0 for _, url, opened in rows)

            again = _worker(tmp_path, browser_max_tabs=3)
            attached = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            again._context = attached.contexts[0]
            again._restore_owned_tabs(again._context.pages)
            # 격리된 헤드리스 크롬에는 사람의 앞 탭이 없다.
            again.config.browser_headless = True
            again._connect_mode = "launched"
            again._page = again._new_page(home=False)
            again._page.goto(document.as_uri())
            assert again._prune_tabs() == 2
            live = {again._target_id(page) for page in again._context.pages}
            assert live == {first._target_id(personal), rows[2][0], again._target_id(again._page)}
        finally:
            context.close()


def test_unknown_child_cannot_turn_into_a_quota_candidate_after_restart(tmp_path):
    first = _worker(tmp_path, browser_max_tabs=1)
    parent, unknown = Page("parent"), Page("child")
    first._context = Context([parent, unknown])
    first._claim_page(unknown, opener=parent)
    worker = _worker(tmp_path, browser_max_tabs=1)
    worker._page = parent
    worker._context = Context([unknown, parent])
    worker._restore_owned_tabs(worker._context.pages)
    assert worker._prune_tabs() == 0
