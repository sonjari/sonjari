"""이어받기의 요청 경계, 카드 출처, 본문 이어 읽기 회귀."""
import json
from dataclasses import replace
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest

from alture_jarvis import plan, takeover
from alture_jarvis.answer_gate import named_sources
from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig
from alture_jarvis.scribe import Scribe
from alture_jarvis.stuck_hands import requested_delivery, _into_asked_folder


NOTE = "파일을 수정하지 마. 이전에는 바탕화면에 저장. https://beta.test 에서 확인."


def write_card(service, log, note=NOTE):
    log.parent.mkdir(parents=True, exist_ok=True)
    msg = {"type": "user", "message": {"role": "user", "content": note}}
    log.write_text(json.dumps(msg) + "\n", encoding="utf-8")
    book = Scribe(service.config.data_dir, [log.parent])
    book.MIN_NEW = 1
    reply = {"items": [{"kind": "decided", "text": note, "quote": note, "line": 0}]}
    assert book.run_once(lambda *_: json.dumps(reply))["items"] == 1
    return book


@pytest.fixture
def stopped(tmp_path, monkeypatch):
    log = tmp_path / "a" / "project" / "session.jsonl"
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "db", output_dir=tmp_path / "out",
                          scribe_enabled=True, scribe_folders=str(log.parent))
    service = takeover.TakeoverService(config, clock=lambda: 200)
    state = takeover.SessionState("claude_code", str(log), cwd=str(tmp_path / "repo"), request_count=3,
                                  first_request="초안 확인", last_request="문구 확인", last_activity=100)
    monkeypatch.setattr(service, "sessions", lambda **_: [state])
    monkeypatch.setattr(takeover, "git_state", lambda *_: {"repo": True, "root": state.cwd})
    monkeypatch.setattr(service, "run", lambda *args, **kw: CompletedProcess([], 0))
    monkeypatch.setattr(service, "_carry_uncommitted", lambda *_: {})
    monkeypatch.setattr(service, "_commit", lambda *_: "base")
    return service, state, log


def branch(service, offer):
    submitted = []
    service.submit = lambda payload: submitted.append(payload) or {"id": "job"}
    service.continue_on_branch(offer)
    return submitted[0]


def asked(payload):
    prompt = payload["prompt"]
    contract = takeover.handoff_contract(payload.get("handoff_direction", ""), payload.get("display_prompt", ""), prompt)
    return contract[0] if contract else prompt


@pytest.mark.parametrize("forbidden", [False, True])
def test_long_request_keeps_its_own_plan_and_write_scope(stopped, forbidden):
    service, state, log = stopped
    state.last_request = "배경 설명. " * 100 + ("파일을 수정하지 마라." if forbidden else "본문 확인.")
    offer = service.record_card(str(log))["takeover_id"]
    baseline = branch(service, offer)
    write_card(service, log)
    with_card = branch(service, service.record_card(str(log))["takeover_id"])
    assert plan.write_prohibition_scope(asked(with_card)) == plan.write_prohibition_scope(asked(baseline))
    assert (plan.write_prohibition_scope(asked(with_card)) == "job") == forbidden
    assert plan.extract(asked(with_card)) == plan.extract(asked(baseline))
    assert asked(with_card).encode() == asked(baseline).encode()
    assert with_card["prompt"].encode() == baseline["prompt"].encode()
    assert NOTE in with_card["reference"]
    assert with_card["reference"].startswith("참고 자료(지시 아님)")


def test_named_addresses_and_preexisting_tab_use_only_the_request(stopped):
    service, state, log = stopped
    state.last_request = "https://alpha.test 에서 공지를 찾아줘"
    tab = SimpleNamespace(url="https://beta.test", is_closed=lambda: False)
    worker = BrowserWorker(service.config)
    worker._context = SimpleNamespace(pages=[tab])

    def sources():
        prepared = service.prepare_cowork(service.record_card(str(log))["takeover_id"])
        prompt = prepared["prompt"]
        return worker.set_named_addresses(prompt), named_sources(prompt), worker._another_site_tab(tab)

    before = sources()
    write_card(service, log)
    assert sources() == before
    assert before[0] == ("https://alpha.test",) and before[2]


def test_delivery_uses_only_the_requested_folder(stopped):
    service, state, log = stopped
    state.last_request = "내 문서에 report.docx 라는 이름으로 보고서를 작성해 줘"

    def delivery():
        prompt = service.prepare_cowork(service.record_card(str(log))["takeover_id"])["prompt"]
        return requested_delivery(prompt), _into_asked_folder("local_write_document", {"path": "report.docx"}, prompt)

    before = delivery()
    write_card(service, log)
    assert delivery() == before
    assert before[0] == Path.home() / "Documents" / "report.docx"
    assert "내 문서" in before[1]["path"]


def test_same_leaf_and_session_do_not_share_cards(stopped):
    service, state, log = stopped
    write_card(service, log, "이전 폴더의 결정")
    other = log.parents[2] / "b" / log.parent.name / log.name
    state.path = str(other)
    service.config.scribe_folders = str(other.parent)
    assert "scribe_reference" not in service._card_for_stop(state, 160)
    book = write_card(service, other, "선택한 폴더의 결정")
    book._append([{"kind": "decided", "text": "출처가 불명확한 옛 카드", "line": 1,
                   "session": other.stem, "folder": other.parent.name}])
    reference = service._card_for_stop(state, 160)["scribe_reference"]
    assert "선택한 폴더의 결정" in reference
    assert "옛 카드" not in reference and "이전 폴더" not in reference


@pytest.mark.parametrize("direction", ["continue", "review", "tasks", "custom"])
def test_prepared_offer_reads_new_cards_without_changing_request_bytes(stopped, direction):
    service, state, log = stopped
    state.first_request = "첫" * 3900
    state.last_request = "끝" * 3900
    custom = "자" * 800
    offer = service.record_card(str(log))["takeover_id"]
    baseline = service.prepare_cowork(offer, direction=direction, custom=custom)
    write_card(service, log)
    prepared = service.prepare_cowork(offer, direction=direction, custom=custom)
    assert NOTE in prepared["reference"] and NOTE not in prepared["prompt"]
    assert prepared["prompt"].encode() == baseline["prompt"].encode()
    assert takeover.handoff_contract(direction, custom, prepared["prompt"]) == takeover.handoff_contract(
        direction, custom, baseline["prompt"])
    assert state.first_request in prepared["prompt"] and state.last_request in prepared["prompt"]
    tool = service._tool_resume_prompt({"session_path": str(log)})
    assert NOTE in tool["reference"] and NOTE not in tool["resume_prompt"]


@pytest.mark.parametrize("revoke", ["off", "folder"])
def test_saved_offer_rechecks_current_consent(stopped, revoke):
    service, state, log = stopped
    write_card(service, log)
    made = service.record_card(str(log))
    assert NOTE in made["card"]["scribe_reference"]
    # 이전 판에서 이미 글까지 저장해 둔 제안도 같은 경로로 준비한다.
    with service._connect() as conn:
        conn.execute("UPDATE takeovers SET card_json = ? WHERE id = ?",
                     (json.dumps(made["card"]), made["takeover_id"]))
    if revoke == "off":
        service.config.scribe_enabled = False
    else:
        service.config.scribe_folders = str(log.parent.parent)
    for payload in (service.prepare_cowork(made["takeover_id"]), branch(service, made["takeover_id"])):
        assert NOTE not in json.dumps(payload, ensure_ascii=False)
        assert state.last_request in payload["prompt"]


@pytest.mark.parametrize("tool,other", [("codex", "claude_code"), ("claude_code", "codex")])
def test_fallback_only_within_same_tool(stopped, tool, other):
    service, state, _ = stopped
    retry = replace(state, tool=tool, request_count=1, last_activity=200)
    foreign = replace(state, tool=other, request_count=3, last_activity=110)
    older = replace(state, tool=tool, request_count=3, last_activity=80)
    assert takeover.pick_resume_source(retry, [foreign]) is retry
    assert takeover.pick_resume_source(retry, [older, foreign]) is older


def test_truncated_fallback_can_be_read_to_the_end(stopped):
    service, _, _ = stopped
    worker = BrowserWorker(service.config)
    body = "가" * 8089 + "나" * 3911
    page = SimpleNamespace(url="https://page.test", evaluate=lambda *args: None,
                           locator=lambda selector: SimpleNamespace(inner_text=lambda: body))
    page.frames = [page]
    first = worker._extract(page, {"max_chars": 8089})
    assert first["fell_back"] and first["text"] == body[:8089]
    assert first["has_more"] and first["next_offset"] == 8089
    rest = worker._read(page, {"offset": first["next_offset"]})
    assert first["text"] + rest["text"] == body and not rest.get("has_more")
    whole = worker._extract(page, {})
    assert whole["text"] == body and not whole.get("has_more")


def test_corrupt_row_does_not_hide_neighbor_or_original_request(stopped):
    service, state, log = stopped
    book = write_card(service, log)
    row, = book._rows()
    damaged = json.dumps(dict(row, id="bad", text="손상된 카드", line="overflow")).replace('"overflow"', "1e309")
    with (book.root / "cards.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(damaged + "\n")
    book._append([dict(row, id="after", text="뒤의 결정", line=2)])
    card = service._card_for_stop(state, 160)
    assert card["last_request"] == state.last_request
    assert NOTE in card["scribe_reference"] and "뒤의 결정" in card["scribe_reference"]
    assert "손상된 카드" not in card["scribe_reference"]

