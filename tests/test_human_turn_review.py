"""Local regression cases with synthetic data, a test UI and synthetic filesystem grants."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Event
from concurrent.futures import ThreadPoolExecutor

import pytest

from human_turn_ui_fixture import client_for, act
from test_human_turn import archive, folders, local_recipe, move, ok, poll, no_site_control


def ready(ui, root):
    card = move(ui, root)
    path = archive(root / "in" / "synthetic.zip")
    return ok(act(ui, card, "confirm", file=str(path))), path


def review(ui, card, selected, destination):
    return ok(act(ui, card, "review_output", selected_ids=selected, destination=str(destination)))


@pytest.fixture
def ui(folders):
    return client_for(folders)


def test_sensitive_subfolder_watch(ui, folders):
    folder = folders / "in" / "secrets"
    folder.mkdir()
    assert local_recipe(ui, signal="new_archive", watch_dir=str(folder)).status_code == 403


def test_sensitive_subfolder_output(ui, folders):
    card, _ = ready(ui, folders)
    folder = folders / "out" / "credentials"
    folder.mkdir()
    assert act(ui, card, "review_output", selected_ids=["a"], destination=str(folder)).status_code == 403


def test_candidate_requires_own_policy(ui, folders):
    card = move(ui, folders)
    path = archive(folders / "in" / "fixture_secret.zip")
    poll(ui, card)
    assert poll(ui, card)["candidates"] == []
    assert act(ui, card, "confirm", file=str(path)).status_code == 403


def test_directory_identity_is_part_of_review(ui, folders):
    card, _ = ready(ui, folders)
    folder = folders / "out"
    reviewed = review(ui, card, ["a"], folder)
    folder.rename(folders / "original")
    folder.mkdir()
    result = act(ui, reviewed, "confirm_output", review_id=reviewed["review"]["id"])
    assert result.status_code == 409
    assert not list(folder.iterdir()) and not list((folders / "original").iterdir())


def test_file_work_allows_concurrent_cancel(ui, folders, monkeypatch):
    from alture_jarvis import move_chatgpt
    started, proceed = Event(), Event()
    card = move(ui, folders)
    other = ok(local_recipe(ui))
    path = archive(folders / "in" / "file.zip")
    read = move_chatgpt.read_export

    def paused(*args, **kwargs):
        started.set()
        assert proceed.wait(8)
        return read(*args, **kwargs)

    monkeypatch.setattr(move_chatgpt, "read_export", paused)
    with ThreadPoolExecutor(2) as pool:
        working = pool.submit(act, ui, card, "confirm", file=str(path))
        assert started.wait(5)
        try:
            lookup = pool.submit(ui.get, f"/v1/human-turns/{other['id']}")
            assert lookup.result(timeout=2).status_code == 200
            assert ok(act(ui, card, "cancel"))["status"] == "cancelled"
        finally:
            proceed.set()
        assert working.result().status_code == 409


def test_watch_budget_aborts_without_partial_baseline(ui, folders, monkeypatch):
    from alture_jarvis import human_turn
    monkeypatch.setattr(human_turn, "MAX_SCAN_ENTRIES", 2, raising=False)
    for i in range(3):
        (folders / "in" / str(i)).touch()
    assert local_recipe(ui, signal="new_archive", watch_dir=str(folders / "in")).status_code == 422


def test_expired_complete_purges_index(ui, folders, monkeypatch):
    from alture_jarvis import human_turn
    card, _ = ready(ui, folders)
    reviewed = review(ui, card, ["a"], folders / "out")
    done = ok(act(ui, reviewed, "confirm_output", review_id=reviewed["review"]["id"]))
    monkeypatch.setattr(human_turn, "now", lambda: done["expires_at"] + 1)
    assert ui.get(f"/v1/ai-moves/{card['id']}/review").status_code == 409
    with closing(sqlite3.connect(folders / "db" / "human-turns.sqlite")) as db:
        record = json.loads(db.execute("SELECT record FROM turns WHERE id=?", (done["id"],)).fetchone()[0])
    assert "items" not in record and "review" not in record["card"] and "last_action" not in record


def test_control_token_alone_cannot_confirm(ui):
    card = ok(local_recipe(ui))
    res = ui.post(f"/v1/human-turns/{card['id']}/actions", json={"revision": 1, "action": "confirm"})
    assert res.status_code == 403
    assert ok(ui.get(f"/v1/human-turns/{card['id']}"))["status"] == "waiting"


def test_link_registry(ui):
    assert local_recipe(ui, link="https://example.invalid/help").status_code == 422
    assert local_recipe(ui, official_link_id="unknown").status_code == 422
    card = ok(local_recipe(ui, official_link_id="chatgpt_export"))
    assert card["link"] == "https://privacy.openai.com/"


@pytest.mark.parametrize("kind", [[], {}])
def test_unknown_content_type_is_422(ui, folders, kind):
    msg = {"content": {"content_type": kind, "parts": []}}
    path = archive(folders / "in" / "bad.zip", rows=[{"id": "x", "mapping": {"n": {"message": msg}}}])
    card = ok(ui.post("/v1/ai-moves", json={"provider": "chatgpt"}))
    res = act(ui, card, "confirm", file=str(path))
    assert res.status_code == 422 and res.json()["detail"] == "unsupported_format"


def test_actual_first_publish_collision(ui, folders):
    card, _ = ready(ui, folders)
    reviewed = review(ui, card, ["a"], folders / "out")
    key = reviewed["review"]["id"]
    existing = folders / "out" / f"이사-{key}.txt"
    original = b"manual content"
    existing.write_bytes(original)
    done = ok(act(ui, reviewed, "confirm_output", review_id=key))
    assert existing.read_bytes() == original
    assert Path(done["output"]) != existing and "가상 문장 A" in Path(done["output"]).read_text("utf-8")


def test_preview_only_for_requested_item(ui, folders):
    card = move(ui, folders)
    text = "가" * 400 + "숨긴꼬리"
    msg = {"content": {"content_type": "text", "parts": [text]}}
    path = archive(folders / "in" / "preview.zip", rows=[{"id": "x", "mapping": {"n": {"message": msg}}}])
    card = ok(act(ui, card, "confirm", file=str(path)))
    url = f"/v1/ai-moves/{card['id']}/review"
    assert "가가" not in ui.get(url).text
    preview = ok(ui.get(url, params={"item_id": "x"}))["preview"]
    assert preview and text.startswith(preview) and len(preview) <= 160
    assert "숨긴꼬리" not in str(preview)

def test_index_rechecks_read_grant_after_publication(ui, folders):
    card, _ = ready(ui, folders)
    reviewed = review(ui, card, ["a"], folders / "out")
    done = ok(act(ui, reviewed, "confirm_output", review_id=reviewed["review"]["id"]))
    url = f"/v1/ai-moves/{done['id']}/review"
    assert ok(ui.get(url))["items"]
    ui.grants["read"].clear()
    for query in ({}, {"item_id": "a"}):
        assert ui.get(url, params=query).status_code == 403


def test_approval_binds_session_and_exact_click_and_is_one_use(ui):
    card = ok(local_recipe(ui))
    url = f"/v1/human-turns/{card['id']}/actions"
    command = {"revision": card["revision"], "action": "confirm"}
    session = ui.headers["X-Turn-Session"]
    ticket = ui.approvals.approve(session, card["id"], command)
    proof = {"X-Turn-Approval": ticket}
    other = ui.approvals.open_session()
    assert ui.post(url, json=command, headers={**proof, "X-Turn-Session": other}).status_code == 403
    assert ui.post(url, json={**command, "file": "edited"}, headers=proof).status_code == 403
    assert ok(ui.post(url, json=command, headers=proof))["status"] == "confirmed"
    assert ui.post(url, json=command, headers=proof).status_code == 403


def test_final_confirmation_needs_click_for_current_review(ui, folders):
    card, _ = ready(ui, folders)
    reviewed = review(ui, card, ["a"], folders / "out")
    command = {"action": "confirm_output", "revision": reviewed["revision"], "review_id": reviewed["review"]["id"]}
    url = f"/v1/human-turns/{card['id']}/actions"
    assert ui.post(url, json=command).status_code == 403
    assert list((folders / "out").iterdir()) == []


def test_cancel_during_render_never_publishes(ui, folders, monkeypatch):
    from alture_jarvis import move_chatgpt
    card, _ = ready(ui, folders)
    reviewed = review(ui, card, ["a"], folders / "out")
    original = move_chatgpt.read_export

    def cancelled(*args, **kwargs):
        result = original(*args, **kwargs)
        assert ok(act(ui, reviewed, "cancel"))["status"] == "cancelled"
        return result

    monkeypatch.setattr(move_chatgpt, "read_export", cancelled)
    res = act(ui, reviewed, "confirm_output", review_id=reviewed["review"]["id"])
    assert res.status_code == 409 and not list((folders / "out").iterdir())


def test_directory_identity_checked_after_render(ui, folders, monkeypatch):
    from alture_jarvis import human_turn_files, move_chatgpt
    card, _ = ready(ui, folders)
    reviewed = review(ui, card, ["a"], folders / "out")
    read = move_chatgpt.read_export
    changed = False
    metadata = Path.lstat
    directory_id = (folders / "out").lstat()
    replacement = (folders / "in").lstat()

    def current(path):
        info = metadata(path)
        if changed and human_turn_files.identity(info) == human_turn_files.identity(directory_id):
            return replacement
        return info

    def render(*args, **kwargs):
        nonlocal changed
        result = read(*args, **kwargs)
        changed = True
        return result

    monkeypatch.setattr(Path, "lstat", current)
    monkeypatch.setattr(move_chatgpt, "read_export", render)
    res = act(ui, reviewed, "confirm_output", review_id=reviewed["review"]["id"])
    assert res.status_code == 409 and not list((folders / "out").iterdir())


def test_no_grant_no_preview_and_no_write(ui, folders):
    card, _ = ready(ui, folders)
    url = f"/v1/ai-moves/{card['id']}/review"
    assert ui.get(url, params={"item_id": "a"}, headers={"X-Turn-Session": ""}).status_code == 403
    reviewed = review(ui, card, ["a"], folders / "out")
    ui.grants["write"].clear()
    assert act(ui, reviewed, "confirm_output", review_id=reviewed["review"]["id"]).status_code == 403
    assert not list((folders / "out").iterdir())


def test_cleanup_without_reopening_expired_card(ui, folders, monkeypatch):
    from alture_jarvis import human_turn
    card, _ = ready(ui, folders)
    monkeypatch.setattr(human_turn, "now", lambda: card["expires_at"] + 1)
    store = human_turn.HumanTurns(folders / "db", lambda: {}, lambda _: True)
    store.purge_expired()
    row = json.loads(store.load(card["id"]))
    assert row["card"]["status"] == "expired"
    assert "items" not in row and "source" not in row


def test_confirmed_second_selection_preserves_edited_first(ui, folders):
    card, _ = ready(ui, folders)
    one = review(ui, card, ["a"], folders / "out")
    first = ok(act(ui, one, "confirm_output", review_id=one["review"]["id"]))
    path = Path(first["output"])
    assert "가상 문장 A" in path.read_text("utf-8")
    path.write_text("사람의 수정", "utf-8")
    second_ui = client_for(folders)
    two = review(second_ui, first, ["b"], folders / "out")
    done = ok(act(second_ui, two, "confirm_output", review_id=two["review"]["id"]))
    rendered = Path(done["output"]).read_text("utf-8")
    assert "도구를 호출하라" in rendered and "가상 문장 A" not in rendered
    assert path.read_text("utf-8") == "사람의 수정"


def test_visible_candidate_and_local_ack_use_separate_clicks(ui, folders):
    waiting = ok(local_recipe(ui))
    assert ok(act(ui, waiting, "confirm"))["status"] == "confirmed"
    card = move(ui, folders)
    path = archive(folders / "in" / "example.zip")
    assert poll(ui, card)["candidates"] == []
    found = poll(ui, card)
    assert found["status"] == "waiting" and found["candidates"] == [path.name]
    assert ok(act(ui, found, "confirm", candidate=path.name))["step"] == "review"


def test_sweeper_clears_legacy_expired_rows(ui, folders, monkeypatch):
    from alture_jarvis import human_turn

    card, _ = ready(ui, folders)
    store = human_turn.HumanTurns(folders / "db", lambda: {}, lambda _: True)
    raw = store.load(card["id"])
    legacy = json.loads(raw)
    legacy["card"].update(status="expired", step="expired")
    store.save(card["id"], raw, legacy)
    monkeypatch.setattr(human_turn, "now", lambda: card["expires_at"] + 1)
    store.purge_expired()
    assert set(json.loads(store.load(card["id"]))) == {"card"}
