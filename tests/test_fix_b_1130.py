"""요청한 조건, 도구가 읽은 표, 실제 저장된 통합문서를 함께 검사한다."""

from copy import deepcopy

import pytest
from test_browser_code_contract_1129 import opened  # noqa: F401
from openpyxl import load_workbook

from alture_jarvis.documents import write_document
from alture_jarvis.schedule_evidence import saved_schedule_status
from alture_jarvis.source_table import table_page
from alture_jarvis.table_evidence import checked_write_arguments


ASK = "가온점에서 12월 1일 저녁 6시 이후 상영하는 영화 3편의 제목, 시작 시각, 상영관을 엑셀로 정리해 줘"
HEAD = ["영화 제목", "시작 시각", "상영관"]
ROWS = [["첫 작품", "21:45", "가관"], ["첫 작품", "17:25", "나관"],
        ["둘째 작품", "18:00", "다관"], ["셋째 작품", "22:00", "나관"]]
URL = "https://example.test/times"


def source(rows, scope):
    grid = [HEAD, *rows]
    html = "<table>" + "".join(
        "<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in row) + "</tr>"
        for tag, row in zip(["th"] + ["td"] * len(rows), grid)
    ) + "</table>"
    table = table_page({"html": html, "url": URL, "title": scope, "number": 1})
    return {"step": 1, "ok": True, "tool": "browser_extract", "evidence_record": {"evidence_id": "read"},
            "evidence": {"url": URL, "source_table": table}}


def replay(tmp_path, rows, scope, form="blocks"):
    target = tmp_path / "일정.xlsx"
    content = {"rows": [HEAD, *rows]} if form == "rows" else {"blocks": [
        {"type": "paragraph", "text": "가온점 12월 1일을 확인했습니다."},
        {"type": "table", "rows": [HEAD, *rows]}]}
    args = {"path": str(target), "format": "xlsx", **content}
    before = deepcopy(args)
    steps = [source(ROWS, scope)]
    clean = checked_write_arguments("local_write_document", args, ASK, steps)
    assert before == args
    write_document(target, "xlsx", clean)
    steps.append({"step": 2, "ok": True, "tool": "local_write_document", "evidence": {"output_path": str(target)}})
    book = load_workbook(target)
    try:
        actual = list(book.active.values)
    finally:
        book.close()
    return target, actual, steps


@pytest.mark.parametrize("form", ["rows", "blocks"])
def test_three_distinct_titles_in_the_verified_scope(tmp_path, form):
    _, actual, steps = replay(tmp_path, ROWS, "가온점 2026-12-01", form)
    assert actual == [(*HEAD, "확인"), *((*row, "확인") for row in [ROWS[0], *ROWS[2:]])]
    status = saved_schedule_status(ASK, steps)
    assert not status["partial"] and status["verified_titles"] == 3


@pytest.mark.parametrize("scope,expected", [
    ("가온점 12월 16일", 0), ("이웃점 12월 1일", 0), ("가온점", 0), ("가온점 12월 1일", 1)])
def test_two_showings_same_title_wrong_day_or_before_six(tmp_path, scope, expected):
    _, actual, steps = replay(tmp_path, ROWS[:2], scope)
    assert len(actual) == 1 + expected + (scope == "가온점")
    if scope == "가온점":
        assert actual[1] == (*ROWS[0], "원문 대조 못 함")
    status = saved_schedule_status(ASK, steps)
    assert status["partial"] and status["verified_titles"] == expected


def test_mixed_row_and_modified_or_missing_file_do_not_complete(tmp_path):
    mixed = [ROWS[0][0], ROWS[-1][1], ROWS[0][2]]
    target, actual, steps = replay(tmp_path, [mixed, *ROWS[2:]], "가온점 12월 1일")
    assert actual == [(*HEAD, "확인"), (*mixed, "원문 대조 못 함"), *((*r, "확인") for r in ROWS[2:])]
    book = load_workbook(target)
    book.active.append(mixed)
    book.save(target)
    book.close()
    assert saved_schedule_status(ASK, steps)["unverified_rows"] == 2
    target.unlink()
    assert saved_schedule_status(ASK, steps)["unread_files_or_sheets"] == 1


def test_repeated_verified_showings_only_count_as_one_title(tmp_path):
    rows = [[ROWS[0][0], hour, "가관"] for hour in ("18:00", "20:00", "22:00")]
    path = tmp_path / "일정.xlsx"
    write_document(path, "xlsx", {"rows": [HEAD, *rows]})
    steps = [source(rows, "가온점 12월 1일"), {"step": 2, "ok": True, "tool": "local_write_document",
                                          "evidence": {"output_path": str(path)}}]
    assert saved_schedule_status(ASK, steps)["verified_titles"] == 1
    assert saved_schedule_status("새 표 양식을 만들어 줘", steps) is None


@pytest.mark.parametrize("closing,valid", [(False, False), (True, False), (False, True)])
def test_normal_and_forced_saves_apply_the_same_gate_before_writing(tmp_path, closing, valid):
    from alture_jarvis.agent import BrowserAgent
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.events import EventBus
    from alture_jarvis.jobs import JobStore
    from alture_jarvis.models import ToolResult
    from test_the_closing_answer_is_also_moved_into_the_file import (
        _Browser, _Gateway, _ReadsUntilCutOffThenTabulates, _Tools,
    )

    answer = ("가온점에서 12월 1일 저녁에 확인한 상영 시간표를 정리했습니다.\n\n"
              "| 영화 제목 | 시작 시각 | 상영관 |\n|---|---|---|\n"
              "| 첫 작품 | 21:45 | 가관 |\n| 첫 작품 | 17:25 | 나관 |\n\n"
              "서로 다른 세 편의 상영 정보를 모두 확인했습니다. 각 행에는 작품 제목과 시작 시각, 상영관을 옮겼습니다. "
              "첫 행과 둘째 행의 시간이 다르므로 두 회차를 그대로 실었습니다. 아래 파일에서 전체 일정을 볼 수 있습니다.")
    provided = [ROWS[0], *ROWS[2:]] if valid else ROWS[:2]
    if valid:
        answer = "가온점 12월 1일 상영작 세 편의 제목, 시작 시각, 상영관을 일정.xlsx에 저장했습니다."
    path = tmp_path / "일정.xlsx"

    class Gateway(_Gateway):
        def execute(self, name, arguments, *, job_id=""):
            if name == "local_write_document":
                write_document(path, "xlsx", arguments)
                self.calls.append((name, arguments))
                return ToolResult(True, name, result={"path": str(path), "action": name, "verified": True})
            result = super().execute(name, arguments, job_id=job_id)
            if name == "browser_extract":
                result.result.update(source(ROWS, "가온점 12월 1일" if valid else "가온점 12월 16일")["evidence"], action="extracted")
            return result

    class Normal(_ReadsUntilCutOffThenTabulates):
        def chat_messages(self, messages, **kwargs):
            if self.turns == 0:
                return super().chat_messages(messages, **kwargs)
            if self.turns == 1 and kwargs.get("tools"):
                self.turns += 1
                return {"role": "assistant", "content": "", "tool_calls": [{"function": {
                    "name": "local_write_document", "arguments": {"path": path.name, "format": "xlsx",
                                                               "rows": [HEAD, *provided]}}}]}
            return {"role": "assistant", "content": answer}

    gateway = Gateway()
    model = _ReadsUntilCutOffThenTabulates(answer) if closing else Normal(answer)
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                          browser_enabled=True, browser_task_timeout_sec=60)
    store = JobStore(tmp_path / "state.db")
    agent = BrowserAgent(config, model, gateway, _Browser(), _Tools(), store, EventBus())
    request = "example.test " + ASK
    job = store.create_job("chat", "agent", {"prompt": request})
    store.claim_next()
    result = agent.run(request, job_id=job["id"], origin="chat")
    assert any(name == "local_write_document" for name, _ in gateway.calls), result.verification["artifact_fallback"]
    book = load_workbook(path)
    try:
        assert list(book.active.values) == [(*HEAD, "확인"), *((*row, "확인") for row in (provided if valid else []))]
    finally:
        book.close()
    assert (result.verification["artifact_fallback"] == "fired_at_closing") == closing
    if valid:
        assert result.verification["completion_state"] == "complete"
        assert not result.verification["schedule_evidence"]["partial"]
        assert result.verification["verified"]
        return
    assert result.verification["completion_state"] == "partial"
    assert result.verification["verified"] is False
    assert "0개" in result.answer and "21:45" not in result.answer


@pytest.mark.parametrize("noun", ["장점", "관점", "시점", "백화점"])
def test_common_nouns_are_not_branches(noun):
    from alture_jarvis.schedule_evidence import Schedule
    assert Schedule.requested(ASK.replace("가온점", noun)) is None
    rule = Schedule.requested(noun + " " + ASK)
    assert rule.branches == {"가온점"}
    assert rule.verdict({"title": noun + " 12월 1일", "scope": [], "columns": []}, {"values": []}, "21:45") == "unknown"

@pytest.mark.parametrize("labeled", [False, True])
def test_three_list_rows_survive_and_only_one_source_line_can_verify_them(tmp_path, opened, labeled):
    from alture_jarvis.agent import _step_evidence
    from alture_jarvis.evidence import record_for

    rows = [ROWS[0], *ROWS[2:]]
    lines = [f"제목: {name} | 시작 시각: {time} | 상영관: {room}" for name, time, room in rows]
    scope = "지점: 가온점 | 날짜: 12월 1일"
    worker, page = opened("<ul>" + "".join("<li>" + line + (" | " if labeled else "</li><li>") +
                                           scope + "</li>" for line in lines) + "</ul>")
    read = worker._read_with_data(page, {})
    step = {"tool": "browser_read", "ok": True, "step": 1, "evidence": _step_evidence(read, "browser_read"),
            "evidence_record": record_for("browser_read", read, ok=True, step=1, job_id="j").to_dict()}
    path = tmp_path / "일정.xlsx"
    args = {"path": str(path), "rows": [HEAD, *rows]}
    checked = checked_write_arguments("local_write_document", args, ASK, [step])
    assert checked_write_arguments("local_write_document", checked, ASK, [step]) == checked
    write_document(path, "xlsx", checked)
    book = load_workbook(path)
    try:
        assert list(book.active.values) == [(*HEAD, "확인"), *((*row, "확인" if labeled else "원문 대조 못 함") for row in rows)]
    finally:
        book.close()
    proof = saved_schedule_status(ASK, [step, {"tool": "local_write_document", "ok": True,
                                               "evidence": {"output_path": str(path)}}])
    assert proof["verified_titles"] == (3 if labeled else 0)
    assert proof["unverified_rows"] == (0 if labeled else 3)
    assert proof["partial"] is not labeled

def test_ambiguous_sources_and_unrecognized_headers_keep_original_values_and_order():
    wrong, unknown = source(ROWS, "이웃점 12월 1일"), source(ROWS, "가온점")
    wrong["evidence"]["url"] += "/other"
    args = {"path": "일정.xlsx", "rows": [HEAD, ROWS[0]]}
    assert checked_write_arguments("local_write_document", args, ASK, [wrong, unknown])["rows"] == [
        [*HEAD, "확인"], [*ROWS[0], "원문 대조 못 함"]]
    grid = [["메모", "시각"], ["직접 작성", "17:25"]]
    checked = checked_write_arguments("local_write_document", {**args, "rows": grid}, ASK, [wrong])
    assert checked["rows"] == [[*grid[0], "확인"], [*grid[1], "원문 대조 못 함"]]

def test_enough_confirmed_titles_with_one_additional_unknown(tmp_path):
    extra = ["모르는 제목", "19:10", "다관"]
    _, actual, steps = replay(tmp_path, [ROWS[0], *ROWS[2:], extra], "가온점 12월 1일")
    assert actual[-1] == (*extra, "원문 대조 못 함")
    status = saved_schedule_status(ASK, steps)
    assert status["verified_titles"] == 3 and status["unverified_rows"] == 1 and not status["partial"]


def test_a_date_mentioned_in_a_sales_note_is_not_counterevidence(tmp_path):
    _, actual, steps = replay(tmp_path, [ROWS[0]], "가온점 12월 16일 예매 시작")
    assert actual == [(*HEAD, "확인"), (*ROWS[0], "원문 대조 못 함")]
    assert saved_schedule_status(ASK, steps)["unverified_rows"] == 1
