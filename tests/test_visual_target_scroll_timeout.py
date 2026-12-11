from threading import Event
from types import SimpleNamespace

import pytest

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig
from test_ui_vision import _vision


@pytest.mark.parametrize("blocked", ["wheel", "evidence"])
def test_scroll_returns_on_action_deadline_without_replaying_wheel(tmp_path, monkeypatch, blocked):
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    cfg.browser_action_timeout_sec = 0.2
    cfg.browser_task_timeout_sec = 1
    browser = BrowserWorker(cfg)
    release = Event()
    dispatched = []

    def wheel(x, y):
        dispatched.append((x, y))
        if blocked == "wheel":
            release.wait(2)

    def evidence(action, **fields):
        if blocked == "evidence":
            release.wait(2)
        return {"action": action, **fields}

    page = SimpleNamespace(mouse=SimpleNamespace(wheel=wheel))
    monkeypatch.setattr(browser, "_execute", lambda action, args: browser._scroll(page, args))
    monkeypatch.setattr(browser, "_evidence", evidence)
    try:
        with pytest.raises(RuntimeError, match=f"scroll:{blocked}"):
            browser.execute("browser_scroll", {"amount": 200})
        detail = browser._last_timeout
        assert detail["name"] == "browser_scroll"
        assert detail["deadline_at"] - detail["started_at"] == pytest.approx(0.2)
        with pytest.raises(RuntimeError, match="browser_busy_stuck"):
            browser.execute("browser_scroll", {"amount": 200})
        assert dispatched == [(0, 200)]
        release.set()
        browser._stuck_future.result(timeout=1)
        assert browser.execute("browser_scroll", {"amount": -200})["amount"] == -200
    finally:
        release.set()
        browser._executor.shutdown(wait=True)


@pytest.mark.parametrize("method", ["find", "click"])
def test_hidden_tab_without_dom_match_stops_before_scrolling(tmp_path, monkeypatch, method):
    vision, worker, client = _vision(tmp_path, "1")
    execute = worker.execute

    def hidden(action, args):
        result = execute(action, args)
        if action == "browser_annotate":
            result.update(path="", screenshot_failed="screenshot_unavailable_hidden_tab")
        return result

    monkeypatch.setattr(worker, "execute", hidden)
    with pytest.raises(RuntimeError, match="ui_target_view_unavailable"):
        getattr(vision, method)({"goal": "unlisted control"})
    assert not client.seen
    assert all(action not in ("browser_click", "browser_scroll") for action, _ in worker.calls)


def test_hidden_tab_still_resolves_a_unique_dom_match(tmp_path, monkeypatch):
    vision, worker, client = _vision(tmp_path, "1")
    execute = worker.execute

    def hidden(action, args):
        result = execute(action, args)
        if action == "browser_annotate":
            result.update(path="", screenshot_failed="screenshot_unavailable_hidden_tab",
                          elements=[{"ref": "j1", "name": "example"}])
        return result

    monkeypatch.setattr(worker, "execute", hidden)
    assert vision.find({"goal": "example"})["ref"] == "j1"
    assert not client.seen
