"""할인 전·현재 총액·단가를 같은 카드와 기간 안에서 고르고 다시 쓸 때도 지킨다."""

from copy import deepcopy

import pytest
from openpyxl import load_workbook
from test_browser_code_contract_1129 import opened  # noqa: F401
from test_row_numbers_from_another_rows_page_1004 import (
    HEADER, LFM_ROW, QWEN, QWEN_MIXED, QWEN_RIGHT, _agent, _steps, _write,
)

from alture_jarvis.agent import _step_evidence
from alture_jarvis.table_evidence import checked_write_arguments


def snapshot(url, cards):
    raw = {"action": "extracted", "url": url, "price_snapshot": {"url": url, "cards": cards}}
    return {"step": 1, "tool": "browser_extract", "ok": True, "evidence": _step_evidence(raw, "browser_extract")}


def card(title, url, *quotes):
    return {"name": title, "href": url, "quotes": [
        {"amount": amount, "label": label, "struck": struck} for amount, label, struck in quotes]}


def test_card_roles_survive_a_real_read_and_both_price_columns(opened):  # noqa: F811
    worker, page = opened("""<article><h2>가온 숙소</h2><a href="https://example.test/room">숙소 보기</a>
        <p>2박 총액 <del>₩336,692</del></p><p>2박 총액 <b>₩303,000</b></p>
        <p>1박당 ₩151,500</p><p hidden>2박 총액 ₩12</p></article>
        <article><h2>이웃 숙소</h2><p>2박 총액 ₩20,000</p></article>""")
    raw = worker._extract_with_data(page, {})
    evidence = _step_evidence(raw, "browser_extract")
    step = {"tool": "browser_extract", "ok": True, "evidence": evidence}
    args = {"format": "xlsx", "sheets": {"숙소": [
        ["이름", "2박 총액", "할인 전 2박 총액"], ["가온 숙소", "₩336,692", "₩303,000"]]}}
    result = checked_write_arguments("local_write_document", args, "", [step])
    assert result["sheets"]["숙소"][1] == ["가온 숙소", "₩303,000", "₩336,692"]


@pytest.mark.parametrize("label,amount", [
    ("1박 총액", "₩100"), ("2박 요금", "₩100"), ("2박당 총액", "₩100"), ("2박 총액", "€100")])
def test_period_role_unit_and_currency_cannot_be_borrowed(label, amount):
    step = snapshot("https://example.test", [card("가온", "", (amount, label, False)),
                                             card("옆집", "", ("₩200", "2박 총액", False))])
    args = {"format": "xlsx", "rows": [["이름", "2박 총액"], ["가온", "₩200"]]}
    assert checked_write_arguments("local_write_document", args, "", [step])["rows"][1][1] == "₩200"


def test_reread_invalidates_old_period_and_names_do_not_override_a_conflicting_link():
    url = "https://example.test"
    old = snapshot(url, [card("가온", url + "/a", ("₩100", "2박 총액", False))])
    expired = snapshot(url, [])
    args = {"format": "xlsx", "rows": [["이름", "주소", "2박 총액"], ["가온", url + "/b", "₩200"]]}
    assert checked_write_arguments("local_write_document", args, "", [old])["rows"][1][-1] == "₩200"
    args["rows"][1][1] = url + "/a"
    assert checked_write_arguments("local_write_document", args, "", [old, expired])["rows"][1][-1] == "₩200"


@pytest.mark.parametrize("new_amount", ["₩303,000", "₩399,000"])
def test_restoring_an_older_row_keeps_the_current_total(tmp_path, new_amount):
    header = [*HEADER, "2박 총액"]
    before = _write(3, [*QWEN_RIGHT, "₩336,692"], header=header)
    now = _write(4, [*QWEN_MIXED, new_amount], [*LFM_ROW, ""], header=header)
    steps = _steps(before, now)
    steps.insert(0, snapshot("https://example.test/list", [
        card(QWEN_RIGHT[0], QWEN, ("₩303,000", "2박 총액", False), ("₩336,692", "2박 총액", True))]))
    path = tmp_path / "표.xlsx"
    assert _agent()._restore_grounded_rows("local_write_document", {"ok": True, "path": str(path)}, steps, "j")
    book = load_workbook(path)
    try:
        assert list(book.active.values)[1] == (*QWEN_RIGHT, new_amount)
    finally:
        book.close()


def test_value_fill_cannot_put_back_the_old_price(tmp_path):
    from test_values_filled_from_pages import ML, TITLES, _agent as values_agent, _write as write_values

    agent, steps = values_agent()
    title = TITLES[ML].split(" - ")[0]
    steps.insert(0, snapshot("https://example.test/list", [
        card(title, ML, ("₩303,000", "2박 총액", False), ("₩336,692", "2박 총액", True))]))
    path = tmp_path / "표.xlsx"
    rows = [["이름", "적립 포인트", "2박 총액"], [title, "0P", "₩336,692"]]
    assert write_values(agent, steps, path, deepcopy(rows))
    book = load_workbook(path)
    try:
        assert list(book.active.values)[1][1:] == ("900P", "₩303,000")
    finally:
        book.close()


@pytest.mark.parametrize("query,expected", [
    ("start_date=2026-12-18&end_date=2026-12-20", "₩303,000"),
    ("start_date=2026-12-20&end_date=2026-12-22", "₩336,692"),
    ("created=2026-12-18&updated=2026-12-20", "₩336,692"),
    ("", "₩336,692"),
])
def test_two_nights_on_different_dates_are_not_interchangeable(query, expected):
    read = snapshot("https://example.test/search?" + query, [
        card("가온", "", ("₩303,000", "2박 총액", False), ("₩336,692", "2박 총액", True))])
    args = {"format": "xlsx", "rows": [["숙소", "2박 총액"], ["가온", "₩336,692"]]}
    result = checked_write_arguments("local_write_document", args, "12월 18일~20일 2박", [read])
    assert result["rows"][1][1] == expected


def test_two_current_totals_and_a_fee_exclusion_stay_unknown():
    candidates = snapshot("https://example.test", [
        card("하나", "", ("₩10", "2박 총액", False), ("₩20", "2박 총액", False)),
        card("둘", "", ("₩30", "2박 총액 (수수료 별도)", False))])
    args = {"format": "xlsx", "rows": [["객실", "2박 총액"], ["하나", "₩10"], ["둘", "₩30"]]}
    result = checked_write_arguments("local_write_document", args, "", [candidates])
    assert result["rows"][1:] == args["rows"][1:]


def test_disk_receipt_binds_only_the_price_that_kept_its_role(tmp_path):
    from alture_jarvis.documents import write_document
    from alture_jarvis.table_evidence import saved_cell_evidence

    step = snapshot("https://example.test", [card("가온", "",
        ("₩303,000", "2박 총액 ₩303,000", False), ("₩336,692", "2박 총액 ₩336,692", True))])
    step["evidence_record"] = {"evidence_id": "read-1"}
    path = tmp_path / "가격.xlsx"
    args = {"rows": [["이름", "2박 총액"], ["가온", "₩303,000"], ["가온", "₩336,692"]]}
    write_document(path, "xlsx", args)
    steps = [step, {"step": 2, "ok": True, "tool": "local_write_document", "evidence": {"output_path": str(path)}}]
    receipts = saved_cell_evidence("2박 총액", steps)
    assert [(r["cell"], r["evidence_id"], r["price_role"], r["price_basis"], r["amount"]) for r in receipts] == [
        ("B2", "read-1", "current", "total", "₩303,000")]


def test_repeated_divs_with_a_shared_total_label_stay_inside_one_card(opened):  # noqa: F811
    worker, page = opened("""<main>
        <div><a aria-labelledby="first" href="https://example.test/a"><span id="first">첫 숙소</span></a>
          <div><del>₩90,000</del><b>₩70,000</b><span>2박 총액</span></div></div>
        <div><a aria-label="다른 숙소" href="https://example.test/b">방 보기</a>
          <div><del>₩80,000</del><b>₩60,000</b><span>2박 총액</span></div></div></main>""")
    result = worker._read_with_data(page, {})
    step = {"tool": "browser_read", "ok": True, "evidence": _step_evidence(result, "browser_read")}
    args = {"path": "표.xlsx", "rows": [["이름", "2박 총액"], ["첫 숙소", "₩90,000"]]}
    assert checked_write_arguments("local_write_document", args, "", [step])["rows"][1][1] == "₩70,000"


def test_a_conflicting_link_or_currency_is_not_proof_against_a_total():
    url = "https://example.test"
    source = snapshot(url, [card("가온", url + "/a", ("€100", "총액", False))])
    args = {"format": "xlsx", "rows": [["이름", "주소", "총액"],
                                       ["가온", url + "/b", "€100"], ["가온", url + "/a", "₩100"]]}
    checked = checked_write_arguments("local_write_document", args, "", [source])
    assert [row[-1] for row in checked["rows"][1:]] == ["€100", "₩100"]
    assert checked_write_arguments("local_write_document", checked, "", [source]) == checked

def test_eight_cells_only_a_contradicted_amount_changes():
    from alture_jarvis.price_evidence import correct_prices
    head = ["이름", "가격", "판매가", "현재가", "할인가", "합계", "2박 총액", "현재가(원)", "판매가(원)"]
    grid = [head, ["가온"] + ["49,900원"] * 7 + ["79,900원"]]
    quotes = [("49,900원", "49,900원", False)]
    one = [card("가온", "", *quotes)]
    changes = []
    correct_prices(grid, one, web_read=True, changes=changes)
    assert grid[1][1:] == ["49,900원"] * 7 + ["79,900원"] and not changes
    one[0]["quotes"].append({"amount": "₩79,900", "label": "₩79,900", "struck": True})
    correct_prices(grid, one, web_read=True, changes=changes)
    assert grid[1][1:] == ["49,900원"] * 8
    assert [(c["row"], c["column"], c["before"], c["after"], c["reason"]) for c in changes] == [
        (2, 9, "79,900원", "49,900원", "할인 전 가격")]


def test_proven_unit_price_is_cleared_only_if_replacement_is_ambiguous():
    changes = []
    step = snapshot("https://example.test", [card("하나", "", ("₩100", "1박당", False),
                    ("₩200", "2박 총액", False), ("₩240", "2박 총액", False))])
    args = {"format": "xlsx", "sheets": {"숙소/표": [["이름", "2박 총액"], ["하나", "₩100"], ["하나", "₩500"]]}}
    out = checked_write_arguments("local_write_document", args, "", [step], price_changes=changes)
    assert out["sheets"]["숙소/표"][1:] == [["하나", ""], ["하나", "₩500"]]
    assert len(changes) == 1 and changes[0]["sheet"] == "숙소 표" and changes[0]["reason"] == "박당 가격"

@pytest.mark.parametrize("write_ok,clear", [(True, False), (True, True), (False, False)])
def test_only_successfully_written_price_changes_reach_receipt_and_answer(tmp_path, write_ok, clear):
    from alture_jarvis.documents import write_document
    from test_the_closing_answer_is_also_moved_into_the_file import (
        CLOSING_ANSWER, _Gateway, _ReadsUntilCutOffThenTabulates, _run,
    )

    target = tmp_path / "결과.xlsx"

    class Gateway(_Gateway):
        def execute(self, name, arguments, *, job_id=""):
            result = super().execute(name, arguments, job_id=job_id)
            if name == "browser_extract":
                url = "https://example.test/목록"
                entry = card("가나 에이전트", "", ("₩700", "판매가", False), ("₩900", "원가", True))
                if clear:
                    entry["quotes"].pop(0)
                result.result.update(url=url, action="extracted", price_snapshot={"url": url, "cards": [entry]})
                result.result["text"] += " 판매가 ₩700, 할인 전 ₩900."
            if name == "local_write_document" and result.ok:
                write_document(target, "xlsx", arguments)
                result.result.update(action=name, path=str(target))
            return result

    answer = CLOSING_ANSWER.replace("| 가격 |", "| 판매가 |").replace("| 무료 |", "| ₩900 |").replace("| 유료 |", "| ₩400 |")
    result = _run(tmp_path, Gateway(write_ok=write_ok), _ReadsUntilCutOffThenTabulates(answer))
    if not write_ok:
        assert not target.exists() and not result.verification.get("price_changes")
        assert "가격을 1번 수정" not in result.answer
        return
    receipts = result.verification["price_changes"]
    assert len(receipts) == 1 and receipts[0]["path"] == str(target)
    assert (receipts[0]["row"], receipts[0]["column"], receipts[0]["before"], receipts[0]["after"]) == (2, 3, "₩900", "" if clear else "₩700")
    assert result.verification["unverified_prices"][0]["cell"] == "C3"
    assert ("C2 ₩900 → 빈칸" if clear else "C2 ₩900 → ₩700") in result.answer and "가격 1칸" in result.answer
    book = load_workbook(target)
    try:
        assert book.active["C2"].value == (None if clear else "₩700") and book.active["C3"].value == "₩400"
    finally:
        book.close()
