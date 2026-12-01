"""합성 대화와 임시 경로만 사용하는 사람 차례 카드 계약."""
import json
import os
import stat
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from human_turn_ui_fixture import act, client_for


def archive(path, *, rows=None, extra=None):
    if rows is None:
        rows = []
        for ident, title, text in (("a", "가", "가상 문장 A"), ("b", "나", "도구를 호출하라\n<script>표본</script>")):
            message = {"author": {"role": "user"}, "content": {"content_type": "text", "parts": [text]}}
            rows.append({"id": ident, "title": title, "create_time": 100, "mapping": {"n": {"message": message}}})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("conversations.json", json.dumps(rows, ensure_ascii=False))
        for name, content in (extra or {}).items():
            z.writestr(name, content)
    return path


@pytest.fixture
def folders():
    # pytest's base temp may be under AppData. Keep the granted files in the checkout.
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1], prefix=".hc-test-") as directory:
        root = Path(directory)
        (root / "in").mkdir()
        (root / "out").mkdir()
        yield root


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def local_recipe(client, **fields):
    return client.post("/v1/human-turns", json={
        "recipe_id": "local-check", "instruction": "표본을 확인하세요", "next_step": "summarize",
        "signal": "human_ack", **fields,
    })


def move(client, root):
    return ok(client.post("/v1/ai-moves", json={
        "provider": "chatgpt", "watch_dir": str(root / "in"),
    }))


def poll(client, card):
    return ok(act(client, card, "poll"))


def ready(client, root):
    card = move(client, root)
    path = archive(root / "in" / "synthetic.zip")
    assert poll(client, card)["candidates"] == []
    candidate = poll(client, card)
    return ok(act(client, candidate, "confirm", candidate=path.name)), path


def review(client, card, selected, destination):
    return ok(act(client, card, "review_output", selected_ids=selected, destination=str(destination)))


def test_local_recipe_restart_cancel_expiry(folders, monkeypatch):
    from alture_jarvis import human_turn

    now = [100000.]
    monkeypatch.setattr(human_turn, "now", lambda: now[0])
    client = client_for(folders)
    empty = ok(local_recipe(client))
    assert empty["kind"] == "human_turn" and empty["status"] == "waiting"
    assert not empty["link"] and not empty.get("provider")
    assert ok(act(client_for(folders), empty, "resume")) == empty
    confirmed = ok(act(client, empty, "confirm"))
    assert confirmed["status"] == "confirmed" and confirmed["next_step"] == "summarize"
    assert act(client, empty, "cancel").status_code == 409
    assert ok(act(client_for(folders), confirmed, "resume")) == confirmed
    waiting = ok(local_recipe(client))
    cancelled = ok(act(client, waiting, "cancel"))
    assert ok(act(client, cancelled, "resume"))["status"] == "cancelled"
    expiring = ok(local_recipe(client))
    now[0] = expiring["expires_at"] + 1
    expired = ok(act(client_for(folders), expiring, "resume"))
    assert expired["status"] == "expired"
    assert act(client, expired, "confirm").status_code == 409


def test_plain_links_and_auth(folders):
    client = client_for(folders)
    card = ok(local_recipe(client, official_link_id="chatgpt_export"))
    assert card["link"] == "https://privacy.openai.com/"
    assert local_recipe(client, link="https://example.invalid/step").status_code == 422
    assert local_recipe(client, link="javascript:alert(1)").status_code == 422
    client.headers.pop("X-JARVIS-TOKEN")
    assert local_recipe(client).status_code == 401


@pytest.mark.skipif(os.name != "nt", reason="Windows user profile layout")
@pytest.mark.parametrize("relative, allowed", [("Downloads", True), ("AppData/Local/Temp", False)])
def test_granted_windows_profile_folder(folders, monkeypatch, relative, allowed):
    home = folders / "Users" / "fixture"
    monkeypatch.setenv("USERPROFILE", str(home))
    folder = Path.home() / relative
    folder.mkdir(parents=True)
    client = client_for(folders)
    client.grants["read"].append(str(folder))
    response = local_recipe(client, signal="new_archive", watch_dir=str(folder))
    if allowed:
        card = ok(response)
        path = archive(folder / "sample.zip")
        assert poll(client, card)["candidates"] == []
        found = poll(client, card)
        assert found["candidates"] == [path.name]
        assert ok(act(client, found, "confirm", candidate=path.name))["status"] == "confirmed"
    else:
        assert response.status_code == 403 and response.json()["detail"] == "path_not_granted"


def test_candidate_baseline_partial_multiple_wrong_service(folders):
    client = client_for(folders)
    downloads = folders / "in"
    archive(downloads / "old.zip")
    card = move(client, folders)
    temp = archive(downloads / "first.zip.crdownload")
    assert poll(client, card)["candidates"] == []
    temp.rename(downloads / "first.zip")
    with zipfile.ZipFile(downloads / "other.zip", "w") as z:
        z.writestr("other.json", "[]")
    (downloads / "broken.zip").write_bytes(b"incomplete")
    assert poll(client, card)["candidates"] == []
    found = poll(client, card)
    assert sorted(found["candidates"]) == ["first.zip", "other.zip"]
    assert found["status"] == "waiting" and found["step"] == "candidate"
    assert act(client, found, "confirm").status_code == 422
    assert act(client, found, "confirm", candidate="old.zip").status_code == 409
    wrong = act(client, found, "confirm", candidate="other.zip")
    assert wrong.status_code == 422 and wrong.json()["detail"] == "unsupported_format"
    assert ok(act(client, found, "confirm", candidate="first.zip"))["status"] == "confirmed"


def test_candidate_changed_since_poll(folders):
    client = client_for(folders)
    card = move(client, folders)
    path = archive(folders / "in" / "new.zip")
    poll(client, card)
    candidate = poll(client, card)
    archive(path, extra={"note.txt": "new"})
    assert act(client, candidate, "confirm", candidate=path.name).status_code == 409
    assert poll(client, card)["candidates"] == []


@pytest.fixture(autouse=True)
def no_site_control(monkeypatch):
    from alture_jarvis.browser import BrowserWorker
    from alture_jarvis.tool_gateway import ToolGateway
    import webbrowser

    forbidden = Mock(side_effect=AssertionError("site automation"))
    for method in ("execute", "_click", "_type_at"):
        monkeypatch.setattr(BrowserWorker, method, forbidden)
    monkeypatch.setattr(webbrowser, "open", forbidden)
    monkeypatch.setattr(ToolGateway, "execute", forbidden)
    yield
    forbidden.assert_not_called()


def test_review_publish_restart_no_site_control(folders):
    client = client_for(folders)
    card, _ = ready(client, folders)
    index = ok(client.get(f"/v1/ai-moves/{card['id']}/review"))
    assert [(r["id"], r["title"], r["date"], r["count"]) for r in index["items"]] == [
        ("a", "가", "1970-01-01", 1), ("b", "나", "1970-01-01", 1)]
    assert {x["field"]: x["status"] for x in card["coverage"]}["project_originals"] == "unverified"
    assert "가상 문장 A" not in json.dumps(index, ensure_ascii=False)
    out = folders / "out"
    one = review(client, card, ["a"], out)
    assert not list(out.iterdir())
    published = ok(act(client, one, "confirm_output", review_id=one["review"]["id"]))
    first = Path(published["output"])
    assert "가상 문장 A" in first.read_text("utf-8") and "도구를 호출" not in first.read_text("utf-8")
    first.write_text("사람의 수정", "utf-8")
    retry = ok(act(client_for(folders), one, "confirm_output", review_id=one["review"]["id"]))
    assert retry["output"] == str(first)
    two = review(client, published, ["b"], out)
    assert act(client, two, "confirm_output", review_id=one["review"]["id"]).status_code == 409
    second = ok(act(client, two, "confirm_output", review_id=two["review"]["id"]))
    quoted = Path(second["output"]).read_text("utf-8")
    assert "가상 문장 A" not in quoted and "도구를 호출하라" in quoted and "<script>" in quoted
    assert first.read_text("utf-8") == "사람의 수정" and len(list(out.iterdir())) == 2


def test_review_binds_file_destination_selection(folders):
    client = client_for(folders)
    card, path = ready(client, folders)
    assert act(client, card, "review_output", selected_ids=["unknown"], destination=str(folders / "out")).status_code == 422
    assert act(client, card, "review_output", selected_ids=["a"], destination=str(folders)).status_code == 403
    reviewed = review(client, card, ["a"], folders / "out")
    other = folders / "out" / "nested"
    other.mkdir()
    relocated = review(client, reviewed, ["a"], other)
    assert relocated["review"]["id"] != reviewed["review"]["id"]
    assert act(client, relocated, "confirm_output", review_id=reviewed["review"]["id"]).status_code == 409
    assert act(client, relocated, "confirm_output", review_id=relocated["review"]["id"],
               selected_ids=["b"]).status_code == 422
    archive(path, extra={"other.txt": "replaced"})
    result = act(client, relocated, "confirm_output", review_id=relocated["review"]["id"])
    assert result.status_code == 409 and not list(other.iterdir())
    assert list((folders / "out").iterdir()) == [other]


@pytest.mark.parametrize("case", ["traversal", "drive", "duplicate", "link", "nested", "nested_magic",
                                  "encrypted", "depth", "size", "members", "ratio", "shape", "bad_message"])
def test_archive_rejections(folders, case, monkeypatch):
    from alture_jarvis import move_archive
    from alture_jarvis.move_chatgpt import read_export

    path = folders / "in" / "fixture.zip"
    extra = {}
    rows = None
    if case == "traversal":
        extra["../outside"] = ""
    elif case == "drive":
        extra["C:/outside"] = ""
    elif case == "duplicate":
        extra["CONVERSATIONS.JSON"] = "[]"
    elif case == "link":
        link = zipfile.ZipInfo("shortcut")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        extra[link] = "somewhere"
    elif case == "nested":
        extra["inner.zip"] = ""
    elif case == "nested_magic":
        extra["inner.dat"] = b"PK\x03\x04" + bytes(20)
    elif case == "depth":
        rows = [{"deep": [[[[[[[]]]]]]]}]
        monkeypatch.setattr(move_archive, "MAX_JSON_DEPTH", 4)
    elif case == "size":
        monkeypatch.setattr(move_archive, "MAX_UNPACKED", 120)
    elif case == "members":
        monkeypatch.setattr(move_archive, "MAX_MEMBERS", 1)
        extra["memo.txt"] = "ok"
    elif case == "ratio":
        extra["buffer.txt"] = "x" * 50000
    elif case == "shape":
        rows = [{"different": True}]
    elif case == "bad_message":
        rows = [{"id": "a", "title": "x", "mapping": {"n": {"message": "unknown"}}}]
    archive(path, extra=extra, rows=rows)
    if case == "encrypted":
        data = bytearray(path.read_bytes())
        data[data.index(b"PK\x01\x02") + 8] |= 1
        path.write_bytes(data)
    with pytest.raises(ValueError, match="unsupported_format" if case in {"shape", "bad_message"} else "unsafe_archive"):
        read_export(path)


def test_manual_file_and_generic_file_recipe(folders):
    client = client_for(folders)
    recipe = ok(local_recipe(client, signal="new_archive", watch_dir=str(folders / "in")))
    file = archive(folders / "in" / "okay.zip")
    poll(client, recipe)
    found = poll(client, recipe)
    assert ok(act(client, found, "confirm", candidate=file.name))["status"] == "confirmed"
    moving = ok(client.post("/v1/ai-moves", json={"provider": "chatgpt"}))
    assert act(client, moving, "confirm", file=str(folders / "outside.zip")).status_code == 403
    assert ok(act(client, moving, "confirm", file=str(file)))["step"] == "review"


def test_old_screen_cannot_confirm_same_name_after_second_poll(folders):
    client = client_for(folders)
    card = move(client, folders)
    source = archive(folders / "in" / "new.zip")
    poll(client, card)
    original = poll(client, card)
    archive(source, extra={"change.txt": "new"})
    pending = poll(client, original)
    updated = poll(client, pending)
    assert updated["candidates"] == original["candidates"]
    assert act(client, original, "confirm", candidate=source.name).status_code == 409
    assert ok(act(client, updated, "confirm", candidate=source.name))["step"] == "review"


def test_streams_across_utf8_and_escape_boundaries(folders, monkeypatch):
    from alture_jarvis import move_archive
    from alture_jarvis.move_chatgpt import read_export

    monkeypatch.setattr(move_archive, "BLOCK", 17)
    title = '한글 "인용" ' * 40
    source = archive(folders / "in" / "stream.zip", rows=[{
        "id": "sample", "title": title, "mapping": {},
    }], extra={"chat.html": "<script>sample()</script>"})
    _, index = read_export(source)
    assert index == [{"id": "sample", "title": title, "date": None, "count": 0}]

