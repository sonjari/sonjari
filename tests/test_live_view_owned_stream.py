import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from alture_jarvis.live_view import LiveView


def view_for(target="owned"):
    worker = SimpleNamespace(_page=SimpleNamespace(_jarvis_owned_target=target),
                             _connected=True, _browser_is_ours=lambda: True,
                             config=SimpleNamespace(browser_cdp_port=9222))
    return LiveView(worker)


@pytest.mark.parametrize("owner,expected", [("owned", "owned"), ("absent", None), ("", None)])
def test_duplicate_urls_only_select_an_identified_target(monkeypatch, owner, expected):
    view = view_for(owner)
    targets = [{"type": "page", "id": name, "url": "https://example.test/"}
               for name in ("human", "owned")]
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: io.BytesIO(json.dumps(targets).encode()))
    assert (view._pick_target() or {}).get("id") == expected
    view._view_override = "human"
    assert view._pick_target()["id"] == "human"


def test_closed_and_switched_frames_cannot_receive_input():
    view = view_for()
    view._watch = lambda: None
    view._ws = Mock()
    view._generation, view._target_id = "first", "owned"
    view._frame = {"seq": 1, "generation": "first"}
    view._seq = 1
    assert view.frame(0, 0)
    view.worker._page._jarvis_owned_target = "next"
    assert view.frame(0, 0) is None
    assert view.input({"kind": "text", "text": "test", "generation": "first"})["error"] == "stale_frame"
    assert not view.human_in_control()
    view._close("switch")
    assert view.frame(0, 0) is None
    assert view._frame is None


def test_only_waiting_commands_retain_replies():
    view = view_for()
    view._ws = Mock()
    for number in range(1, 601):
        view._send("Page.screencastFrameAck", {"sessionId": 1}, wait=False)
        view._ws.recv.return_value = json.dumps({"id": number, "result": {}})
        view._pump(0)
    assert not view._pending and not view._replies


def test_paint_feedback_is_scoped_and_deduplicated():
    view = view_for()
    view._generation, view._target_id, view._seq = "current", "owned", 10
    for gen, seq in [("old", 4), ("current", 11), ("current", 4), ("current", 4)]:
        view.note_paint(gen, seq, 200)
    assert view._slow_paints == 1
    view.note_paint("current", 5, 40)
    assert view._slow_paints == 0 and view._quick_paints == 1


def test_same_tab_navigation_invalidates_the_old_document():
    view = view_for()
    view._target_id, view._generation = "owned", "old"
    view._loader = "first"
    view._frame = {"seq": 1}
    view._on_page_event("Page.frameNavigated", {"frame": {"id": "main", "loaderId": "next"}})
    assert view._frame is None and view._generation != "old"
    callback = Mock()
    assert view.displayed_action("old", callback)["error"] == "stale_frame"
    callback.assert_not_called()


def test_human_and_ambiguous_pages_are_excluded_from_automatic_paint():
    view = view_for()
    view._start_thread = Mock()
    view.worker._ambiguous_pages = {id(view.worker._page)}
    with view.painting_for_click(view.worker._page):
        assert not view._action_target
    view._start_thread.assert_not_called()
    view.take_control()
    with pytest.raises(RuntimeError, match="browser_human_in_control"):
        with view.painting_for_click(view.worker._page):
            pytest.fail("automatic click started during takeover")
