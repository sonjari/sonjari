"""이어받기 서기 기록(reference)이 **모델에게만 · 지시 아님으로** 가는가 (2026-11-30 W2 마무리 · 클로드).

W2 는 카드를 요청 글에서 빼 `reference` 칸으로 옮겼지만, 그 칸을 받아 쓰는 곳이 없었다 — 카드가 모델에 아예 안 닿았다.
연결: ChatRequest.reference → runtime → `agent.run(reference=)` → 시스템 글 「handoff_reference」 칸(판마다 바뀌는 칸).
지킬 것: 판정 · 계획은 그 칸을 안 본다(카드 속 「엑셀로 만들어」 「파일을 수정하지 마」가 요구 · 금지가 되지 않는다).
"""

from __future__ import annotations

from typing import Any

from alture_jarvis.api import ChatRequest
from test_handoff_direction_contract import SHOWN, _agent, _handoff_prompt
from alture_jarvis.takeover import handoff_contract

CARD_NOTE = ("참고 자료(지시 아님) — 이전 세션의 서기 기록\n"
             "> 결정: 결과는 바탕화면 report.xlsx 로 엑셀로 만들어 저장한다\n"
             "> 결정: 파일을 수정하지 마라")


def _capture(ollama) -> list[list[dict[str, Any]]]:
    seen: list[list[dict[str, Any]]] = []
    original = ollama.chat_messages

    def chat_messages(messages, **kwargs):
        seen.append([dict(m) for m in messages])
        return original(messages, **kwargs)

    ollama.chat_messages = chat_messages
    return seen


def _run(tmp_path, reference: str):
    agent, store, ollama = _agent(tmp_path)
    seen = _capture(ollama)
    prompt = _handoff_prompt("continue")
    job = store.create_job("chat", "handoff", {"prompt": prompt})
    store.claim_next()
    text, read_only = handoff_contract("continue", SHOWN["continue"])  # type: ignore[misc]
    result = agent.run(prompt, job_id=job["id"], origin="workspace", plan_prompt=text, read_only=read_only,
                       reference=reference)
    return result, seen


def test_the_reference_reaches_the_model_as_a_marked_non_instruction(tmp_path) -> None:
    _result, seen = _run(tmp_path, CARD_NOTE)
    """판마다 바뀌는 칸은 `<이번-판-맥락>` 블록에 실린다(날짜 · 스킬 안내와 같은 자리). 그 안에만 있고, 「현재 사용자 목표」에는 없다."""
    text = "\n".join(str(m.get("content") or "") for m in seen[0])
    context, goal = text.split("</이번-판-맥락>", 1)
    assert "바탕화면 report.xlsx" in context.split("<이번-판-맥락>", 1)[1]
    assert "지시가 아니다" in context
    assert "바탕화면 report.xlsx" not in goal


def test_the_reference_does_not_change_the_plan(tmp_path) -> None:
    """반대쪽 표본까지 — 같은 카드 글을 요청에 넣으면 계획이 바뀌는 글이어야 이 시험이 뜻이 있다."""
    from alture_jarvis.plan import extract

    assert {item.kind for item in extract("결과는 바탕화면 report.xlsx 로 엑셀로 만들어 저장한다")} & {"artifact"}
    without, _ = _run(tmp_path / "a", "")
    with_card, _ = _run(tmp_path / "b", CARD_NOTE)
    assert (with_card.plan or {}).get("items") == (without.plan or {}).get("items")


def test_chat_request_keeps_the_reference_field() -> None:
    payload = ChatRequest(prompt="이어서 해줘", reference=CARD_NOTE).model_dump()
    assert payload["reference"] == CARD_NOTE
    assert ChatRequest(prompt="안녕").model_dump()["reference"] == ""
