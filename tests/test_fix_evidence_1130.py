"""원문 행에서 실제 저장 파일까지 이어진 셀만 기록한다."""

from openpyxl import Workbook

from alture_jarvis.agent import _step_evidence
from alture_jarvis.evidence import record_for
from alture_jarvis.source_table import table_page
from alture_jarvis.table_evidence import saved_cell_evidence


def read_step(url, number, values):
    html = (
        "<table><tr><th>제목</th><th>시작</th></tr>"
        + "".join(
            f"<tr><td>{title}</td><td>{start}</td></tr>" for title, start in values
        )
        + "</table>"
    )
    table = table_page({"html": html, "url": url, "title": "일정", "number": 1})
    result = {
        "action": "table_read",
        "url": url,
        "source_table": table,
        "table_frame": 0,
    }
    ev = record_for("browser_extract", result, ok=True, step=number, job_id="run")
    return {
        "tool": "browser_extract",
        "ok": True,
        "step": number,
        "evidence": _step_evidence(result, "browser_extract"),
        "evidence_record": ev.to_dict(),
    }


def test_actual_saved_cell_and_unique_source_row(tmp_path):
    path = tmp_path / "report.xlsx"
    book = Workbook()
    sheet = book.active
    for row in [("제목", "시작"), ("첫 행", "10:00"), ("다른 행", "10:00")]:
        sheet.append(row)
    book.save(path)
    book.close()
    a = read_step(
        "https://example.test/a", 1, [("첫 행", "10:00"), ("다른 행", "11:00")]
    )
    write = {
        "tool": "local_write_document",
        "ok": True,
        "step": 2,
        "evidence": {"output_path": str(path)},
        "arguments": {"rows": [["다른 행", "11:00"]]},
    }
    found = saved_cell_evidence("시작 시각을 적어 줘", [a, write])
    assert len(found) == 1
    assert (found[0]["cell"], found[0]["source_row"], found[0]["quote"]) == (
        "B2",
        2,
        "10:00",
    )
    assert (
        found[0]["request_span"] == [0, 2]
        and found[0]["evidence_id"] == a["evidence_record"]["evidence_id"]
    )
    assert a["evidence_record"]["content_hash"] == found[0]["table_version"]
    duplicate = read_step("https://example.test/b", 3, [("첫 행", "10:00")])
    assert not saved_cell_evidence("시작", [a, duplicate, write])
    changed = read_step("https://example.test/a", 3, [("첫 행", "12:00")])
    assert not saved_cell_evidence("시작", [a, changed, write])


def test_old_trace_has_no_cell_claims():
    assert (
        saved_cell_evidence(
            "종료 날짜", [{"tool": "browser_extract", "ok": True, "evidence": {}}]
        )
        == []
    )
