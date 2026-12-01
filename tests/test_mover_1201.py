"""Synthetic exports and native click receipts only."""
import hashlib
import json
import socket
from unittest.mock import Mock
import zipfile
from pathlib import Path

import pytest
from human_turn_ui_fixture import act, client_for
from test_human_turn import archive, ok, review


@pytest.fixture
def folders(tmp_path, monkeypatch):
    # Real NTFS test volume, synthetic profile. The independent profile-denial tests stay unchanged.
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    return tmp_path


def start(ui, provider="claude"):
    return ok(ui.post("/v1/ai-moves", json={"provider": provider}))


def sample(path, rows=None):
    if rows is None:
        rows = [{"uuid": "one", "name": "계획", "created_at": "2026-01-02T03:04:05Z",
                 "chat_messages": [{"sender": "human", "text": "합성 인용"}]}]
    return archive(path, rows=rows, extra={"projects.json": '[{"prompt_template":"제외할 표본"}]'})


def test_claude_review_and_publish(folders, monkeypatch):
    ui = client_for(folders)
    network = Mock(side_effect=AssertionError("unexpected network connection"))
    connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return connect(sock, address)  # TestClient's Windows event-loop socket pair.
        return network(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    card = start(ui)
    assert {x["field"]: x["status"] for x in card["coverage"]}["project_originals"] == "omitted"
    card = ok(act(ui, card, "confirm", file=str(sample(folders / "in" / "sample.zip"))))
    review_url = "/v1/ai-moves/" + card["id"] + "/review"
    assert ok(ui.get(review_url))["items"] == [{"id": "one", "title": "계획", "date": "2026-01-02", "count": 1}]
    assert ok(ui.get(review_url, params={"item_id": "one"}))["preview"] == "합성 인용"
    card = review(ui, card, ["one"], folders / "out")
    assert card["review"]["parser"].startswith("claude/")
    output = ok(act(ui, card, "confirm_output", review_id=card["review"]["id"]))
    doc = Path(output["output"]).read_text("utf-8")
    assert all(s in doc for s in ("대화 색인", "계획", "합성 인용", "지침", "메모리", "확인 전"))
    assert "제외할 표본" not in doc
    network.assert_not_called()
    assert not any(p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} for p in folders.rglob("*"))


@pytest.mark.parametrize("kind", ["empty", "broken", "large", "escape", "wrong_provider"])
def test_claude_archive_variants(folders, kind, monkeypatch):
    from alture_jarvis import move_archive
    ui = client_for(folders)
    card = start(ui)
    path = folders / "in" / "sample.zip"
    if kind == "empty":
        sample(path, [])
    elif kind == "broken":
        path.write_bytes(b"not a zip")
    elif kind == "large":
        sample(path)
        monkeypatch.setattr(move_archive, "MAX_UNPACKED", 80)
    elif kind == "escape":
        sample(path)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("../outside", "x")
    else:
        archive(path)
    result = act(ui, card, "confirm", file=str(path))
    if kind == "empty":
        assert ok(result)["step"] == "review"
        assert ok(ui.get(f"/v1/ai-moves/{card['id']}/review"))["items"] == []
    else:
        assert result.status_code == 422
        assert ok(ui.get(f"/v1/human-turns/{card['id']}"))["status"] == "waiting"


def test_acknowledge_waits_and_list_survives_restart(folders):
    ui = client_for(folders)
    card = start(ui, "chatgpt")
    ack = ok(act(ui, card, "requested"))
    assert ack["step"] == "waiting_download" and ack["status"] == "waiting"
    assert ok(act(ui, card, "requested")) == ack
    fresh = client_for(folders)
    assert ack["id"] in ok(fresh.get("/v1/human-turns"))["ids"]
    ok(act(fresh, ack, "cancel"))
    assert ack["id"] not in ok(fresh.get("/v1/human-turns"))["ids"]


@pytest.mark.parametrize("member,detected", [("Takeout/My Activity/Gemini Apps/MyActivity.html", True),
                                              ("Takeout/Gemini/Gems/info.json", True), ("another/file.json", False)])
def test_gemini_only_checks_scope(folders, member, detected):
    ui = client_for(folders)
    card = start(ui, "gemini")
    path = folders / "in" / "scope.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(member, "SYNTHETIC PRIVATE TEXT")
    response = act(ui, card, "confirm", file=str(path))
    if detected:
        final = ok(response)
        assert final["step"] == "scope" and "output" not in final
        assert any(field["status"] == "detected" for field in final["coverage"])
        assert {x["field"]: x["status"] for x in final["coverage"]}["gems"] == "unverified"
        assert "SYNTHETIC PRIVATE TEXT" not in response.text
        assert act(ui, final, "review_output", selected_ids=["x"], destination=str(folders / "out")).status_code != 200
    else:
        assert response.status_code == 422


def test_native_click_is_command_bound_and_consumed(folders):
    ui = client_for(folders)
    card = start(ui, "chatgpt")
    path = archive(folders / "in" / "sample.zip")
    command = {"revision": 1, "action": "confirm", "file": str(path)}
    route = f"/v1/human-turns/{card['id']}/native"
    ticket = "A" * 32
    header = {"X-Turn-Click": ticket}
    payload = json.dumps([card["id"], command], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    marker = folders / "db" / (".mover-click-" + ticket)
    assert ui.post(route, json=command, headers=header).status_code == 403
    marker.write_bytes(hashlib.sha256(payload).digest())
    assert ui.post(route, json={**command, "revision": 2}, headers=header).status_code == 403
    marker.write_bytes(hashlib.sha256(payload).digest())
    assert ok(ui.post(route, json=command, headers=header))["step"] == "review"
    assert not marker.exists()
    assert ui.post(route, json=command, headers=header).status_code == 403


def test_only_reviewed_manual_notes_are_published(folders):
    ui = client_for(folders)
    card = start(ui)
    card = ok(act(ui, card, "confirm", file=str(sample(folders / "in" / "empty.zip", []))))
    args = dict(selected_ids=[], destination=str(folders / "out"))
    assert act(ui, card, "review_output", **args).status_code == 422
    notes = {"instructions": "합성 지침", "memory": ""}
    prepared = ok(act(ui, card, "review_output", notes=notes, **args))
    assert notes["instructions"] not in json.dumps(prepared, ensure_ascii=False)
    changed = ok(act(ui, prepared, "review_output", notes={**notes, "instructions": "고친 지침"}, **args))
    assert changed["review"]["id"] != prepared["review"]["id"]
    assert act(ui, changed, "confirm_output", review_id=prepared["review"]["id"]).status_code == 409
    saved = ok(act(ui, changed, "confirm_output", review_id=changed["review"]["id"]))
    document = Path(saved["output"]).read_text("utf-8")
    assert "고친 지침" in document and "합성 지침" not in document
    assert "메모리 · 내보내기에서 확인 전" in document


@pytest.mark.parametrize("age,allowed", [(-1.9, True), (-30, False), (65, False)])
def test_native_receipt_clock_resolution(folders, monkeypatch, age, allowed):
    from alture_jarvis import human_turn_approval as approval
    ticket = "Z" * 32
    proof = folders / (".mover-click-" + ticket)
    proof.write_bytes(hashlib.sha256(b'["id",{"action":"index"}]').digest())
    monkeypatch.setattr(approval, "time", lambda: proof_time + age)
    proof_time = proof.stat().st_mtime
    if allowed:
        approval.consume_native_click(folders, ticket, "id", {"action": "index"})
    else:
        with pytest.raises(PermissionError):
            approval.consume_native_click(folders, ticket, "id", {"action": "index"})
    assert not proof.exists()
