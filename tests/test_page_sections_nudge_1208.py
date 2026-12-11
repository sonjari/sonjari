"""구간 목차로 받은 페이지의 남은 구간을 안 읽고 쓰면 한 번만 짚는다 (2026-12-08 PC 판 05cc038e).

긴 페이지(3만 2천 자)를 「앞 11구간 + 남은 3구간 목차」로 넘겼는데 모델은 남은 구간을 안 읽고 문서를 썼다.
쓰기 앞에서 한 번 돌려보내고(끼어들기 사다리 둘째 칸), 다시 부르면 그대로 쓴다. 차례 문은 남은 구간 읽기를 막지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from alture_jarvis.agent import BrowserAgent
from alture_jarvis.config import JarvisConfig
from alture_jarvis.events import EventBus
from alture_jarvis.jobs import JobStore
from alture_jarvis.models import ToolResult
from alture_jarvis.page_sections import (
    page_sections_note, reads_page_section, sections_from_content, unread_page_sections,
)

_SECTIONS = [{"n": 12, "first": "댓글 12", "read": "result://2/30111", "max_chars": 2600},
             {"n": 13, "first": "댓글 13", "read": "result://2/32800", "max_chars": 2500}]


def _mapped_content() -> str:
    return json.dumps({"ok": True, "result": {"text": "앞부분", "sections": _SECTIONS}}, ensure_ascii=False)


def _page_step(step: int = 2) -> dict:
    return {"step": step, "tool": "browser_extract", "ok": True,
            "evidence": {"url": "https://example.com/t", "title": "16GB 실측"},
            "page_sections": sections_from_content(_mapped_content())}


def _read(path: str, step: int) -> dict:
    return {"step": step, "tool": "local_read_text_file", "ok": True, "arguments": {"path": path, "max_chars": 2600}}


def test_sections_are_unread_until_their_address_is_read() -> None:
    steps = [_page_step()]
    assert [item["n"] for item in unread_page_sections(steps)[0]["sections"]] == [12, 13]
    steps.append(_read("result://2/30111", 3))
    assert [item["n"] for item in unread_page_sections(steps)[0]["sections"]] == [13]
    steps.append({"step": 4, "tool": "local_read_text_file", "ok": True,
                  "arguments": {"paths": ["result://2/32800"]}})
    assert unread_page_sections(steps) == []


def test_reading_a_listed_section_counts_as_finishing_found_work() -> None:
    steps = [_page_step()]
    assert reads_page_section("local_read_text_file", {"path": "result://2/32800"}, steps)
    assert not reads_page_section("local_read_text_file", {"path": "result://9/0"}, steps)
    assert not reads_page_section("browser_open", {"url": "https://example.com"}, steps)


def test_note_names_the_sections_and_says_a_second_write_goes_through() -> None:
    note = page_sections_note(unread_page_sections([_page_step()]))
    assert "result://2/30111" in note and "16GB 실측" in note and "다시는 막지 않는다" in note


# ── 판 안에서 ────────────────────────────────────────────────────────────────────


class _Tools:
    names = {"local_write_document"}
    ollama_tools = [{"type": "function", "function": {"name": "local_write_document", "description": "d", "parameters": {
        "type": "object", "properties": {"path": {"type": "string"}, "text": {"type": "string"}}, "required": ["path"]}}}]


class _Gateway:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def execute(self, name, arguments, *, job_id=""):  # noqa: ANN001, ANN201
        self.calls.append(name)
        return ToolResult(True, name, result={"action": name, "path": str(arguments["path"]), "verified": True})


class _Model:
    def __init__(self) -> None:
        self.calls = 0
        self.seen: list[str] = []

    def chat_messages(self, messages, **kwargs):  # noqa: ANN001, ANN003, ANN201
        self.calls += 1
        self.seen.append("\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "tool"))
        if self.calls <= 2:
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {
                "name": "local_write_document", "arguments": {"path": "notes.md", "text": "정리"}}}]}
        return {"role": "assistant", "content": "notes.md 에 정리했습니다."}


def test_first_write_is_sent_back_once_and_the_second_goes_through(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("alture_jarvis.agent._unread_page_sections",
                        lambda steps: unread_page_sections([_page_step()]))
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                       browser_enabled=True, agent_stream_enabled=False)
    store = JobStore(tmp_path / "jarvis.db")
    gateway, model = _Gateway(), _Model()
    agent = BrowserAgent(cfg, model, gateway, SimpleNamespace(status=lambda: {"started": True}), _Tools(), store, EventBus())
    job = store.create_job("chat", "맡긴 일", {"prompt": "메모를 notes.md 로 저장해 줘"})
    store.claim_next()
    agent.run("메모를 notes.md 로 저장해 줘", job_id=job["id"], origin="mcp")
    assert gateway.calls == ["local_write_document"], "첫 쓰기는 돌려보내고 둘째 쓰기만 실행한다"
    assert "page_sections_unread" in model.seen[1] and "result://2/30111" in model.seen[1]
