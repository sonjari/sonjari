"""답의 값과 원문 주어를 같은 행에서 읽었을 때만 일부 판정한다."""
import json

import pytest

from alture_jarvis.models import ToolResult
from test_agent import _agent


REQUEST = "2026년 정보처리기사 시험 일정을 회차별로 정리해 줘"
CALENDAR = "기술자격\n기술사 제140회 면접시험, 기사 제3회 실기시험, 기능사 제4회 실기시험"
ANSWER = "| 회차 | 필기시험 |\n| --- | --- |\n| 제140회 | 2026.08.22 |"
URL = "https://example.test/calendar"


def extracted(columns, rows, title="", scope=()):
    return {"action": "extracted", "url": URL, "text": "\n".join(" ".join(row) for row in rows),
            "source_table": {"url": URL, "table": 1, "version": "v1", "offset": 0,
                             "columns": columns, "scope": list(scope), "title": title,
                             "rows": [{"row": i, "values": row} for i, row in enumerate(rows, 1)]}}


def finish(tmp_path, goal, answer, source, wire=None):
    agent, store, _, model = _agent(tmp_path)
    agent.tools.names = {"browser_extract"}
    agent.gateway.execute = lambda name, args, **kw: ToolResult(True, name, result=source)
    def chat(messages, **kw):
        if any(m.get("role") == "tool" for m in messages):
            if wire is not None:
                wire.append(json.dumps([m for m in messages if m["role"] == "tool"], ensure_ascii=False).encode())
            return {"role": "assistant", "content": answer}
        return {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "browser_extract", "arguments": {}}}]}
    model.chat_messages = chat
    job = store.create_job("chat", "agent", {"prompt": goal})
    store.claim_next()
    return agent.run(goal, job_id=job["id"], origin="chat", plan_push=False)


def test_wrong_round_in_mixed_calendar_reaches_final_verdict(tmp_path):
    result = finish(tmp_path, REQUEST, ANSWER, extracted([[], []], [["12.11", CALENDAR]]))
    first = result.answer.splitlines()[0]
    assert all(word in first for word in ("기사", "기술사", "140회"))
    assert result.verification["completion_state"] == "partial"
    assert result.verification["verified"] is False
    receipt, = result.verification["subject_conflicts"]
    assert (receipt["row"], receipt["column"], receipt["actual"]) == (1, 2, "기술사")
    assert receipt["evidence_id"] == result.steps[0]["evidence_record"]["evidence_id"]


FARE = "| 운임 |\n| --- |\n| 57,000원 |"


@pytest.mark.parametrize("goal,answer,source,actual", [
    ("왕복 요금을 알려줘", FARE, extracted([["운임"]], [["₩57000"]], title="편도 운임표"), "편도"),
    ("round trip 요금을 알려줘", FARE, extracted([["운임"]], [["57,000원"]], scope=["편도"]), "편도"),
    ("왕복 요금을 알려줘", FARE, extracted([["왕복", "운임"], ["편도", "운임"]], [["82,000원", "57,000원"]]), "편도"),
    ("푸른선 첫차를 알려줘", "| 첫차 |\n| --- |\n| 06:40 |",
     extracted([["노선"], ["첫차"]], [["푸른선", "07:20"], ["노을선", "06:40"]]), "노을선"),
    ("푸른선 첫차를 알려줘", "| 첫차 |\n| --- |\n| 06:40 |",
     extracted([["푸른선", "첫차"], ["노을선", "첫차"]], [["07:20", "06:40"]]), "노을선"),
    ("왕복 요금을 알려줘", "운임: 57,000원", {"action": "extracted", "url": URL,
                                     "text": "[왕복]\n운임: 82,000원\n[편도]\n운임: 57,000원"}, "편도"),
    (REQUEST, ANSWER, {"action": "extracted", "url": URL, "text": CALENDAR}, "기술사"),
    ("기술사 시험 일정을 정리해 줘", ANSWER.replace("140회", "3회"),
     extracted([[], []], [["12.11", CALENDAR]]), "기사"),
])
def test_scoped_values(tmp_path, goal, answer, source, actual):
    result = finish(tmp_path, goal, answer, source)
    assert actual in result.answer.splitlines()[0]
    assert result.verification["completion_state"] == "partial"


@pytest.mark.parametrize("goal,answer,source", [
    (REQUEST, ANSWER.replace("140회", "3회"), extracted([[], []], [["12.11", CALENDAR]])),
    (REQUEST, ANSWER, extracted([["회차"], ["필기시험"]], [["제140회", "2026.08.22"]])),
    (REQUEST, ANSWER, extracted([["회차"], ["필기시험"]], [["제140회", "2026.08.22"]], title="정처기 시험일정")),
    (REQUEST, ANSWER, extracted([["회차"], ["필기시험"]], [["제140회", "2026.08.22"]], title="국가기술자격 기사 등급 공통 일정")),
    (REQUEST, ANSWER, extracted([[], []], [["12.11", CALENDAR + ", 기사 제140회 추가 시험"]])),
    (REQUEST, ANSWER.replace("140회", "14회"), extracted([[], []], [["12.11", CALENDAR]])),
    ("왕복 요금을 알려줘", FARE, extracted([["구분"], ["운임"]], [["편도", "57,000원"], ["왕복", "57,000원"]])),
    ("왕복과 편도 요금을 비교해 줘", FARE, extracted([["운임"]], [["57,000원"]], scope=["편도"])),
    ("왕복 요금을 알려줘", FARE, extracted([["운임"]], [["57,000원"]], title="편도 제외 운임표")),
    ("왕복 요금을 알려줘", FARE, extracted([["운임"]], [["USD 57,000"]], title="편도 운임표")),
    (REQUEST, ANSWER, extracted([["종목"], ["회차"]], [["정보처리기사", "제3회"], ["정처기", "제140회"]])),
    (REQUEST, ANSWER, extracted([["등급"], ["회차"]], [["기사", "제3회"], ["기사·산업기사", "제140회"]])),
    (REQUEST, ANSWER, extracted([["등급"], ["회차"]], [["기사", "제3회"], ["미기재", "제140회"]])),
    ("왕복 운임과 시간을 알려줘", "| 운임 | 출발 |\n| --- | --- |\n| 57,000원 | 08:30 |",
     extracted([["운임"], ["출발"]], [["57,000원", "07:30"]], title="편도 운임표")),
    ("왕복 요금을 알려줘", FARE, {"action": "extracted", "url": URL, "text": "[편도]\n안내 끝\n운임: 57,000원"}),
])
def test_unproven_mismatch_preserves_answer(tmp_path, goal, answer, source):
    result = finish(tmp_path, goal, answer, source)
    assert not result.verification.get("subject_conflicts")
    assert result.answer.startswith(answer.splitlines()[0])


def test_matching_section_preserves_model_tool_bytes(tmp_path, monkeypatch):
    from alture_jarvis import agent

    goal = "왕복 요금을 알려줘"
    source = {"action": "extracted", "url": URL, "text": "[왕복]\n운임: 57,000원"}
    before, after = [], []
    for name in ("old", "new"):
        (tmp_path / name).mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(agent, "labeled_lines", lambda text: [])
        patch.setattr(agent, "subject_conflicts", lambda *args: [])
        baseline = finish(tmp_path / "old", goal, FARE, source, before)
    result = finish(tmp_path / "new", goal, FARE, source, after)
    assert result.steps[0]["evidence"]["subject_lines"]
    assert after == before and after
    assert (result.answer, result.verification["completion_state"]) == (
        baseline.answer, baseline.verification["completion_state"])
