"""표 하나의 머리글·원문·이어 읽기 경계를 확인한다."""

from test_browser_code_contract_1129 import opened  # noqa: F401

from alture_jarvis.source_table import table_page


def test_visible_table_keeps_product_codes_and_merged_headers(opened):  # noqa: F811
    worker, page = opened("""<div hidden><table><caption>옛 표</caption></table></div>
        <table><caption>시간표</caption><thead><tr><th rowspan=2>회차</th><th colspan=2>접수</th></tr>
        <tr><th>시작</th><th>끝</th></tr></thead><tbody><tr><th scope=rowgroup rowspan=2>01</th>
        <td>09:00</td><td>12:00</td></tr><tr><td>13:00</td><td>17:00</td></tr></tbody></table>
        <table><caption>옆 표</caption><tr><td>다른 값</td></tr></table>""")
    assert [
        t["title"] for t in worker._extract_with_data(page, {"table": 0})["tables"]
    ] == ["시간표", "옆 표"]
    table = worker._extract_with_data(page, {"table": 1})["source_table"]
    assert table["columns"] == [["회차"], ["접수", "시작"], ["접수", "끝"]]
    assert (
        table["title"] == "시간표" and table["all_rows_observed"] and table["last_page"]
    )
    assert [r["values"] for r in table["rows"]] == [
        ["01", "09:00", "12:00"],
        ["01", "13:00", "17:00"],
    ]
    assert [r["row_headers"] for r in table["rows"]] == [["01"], ["01"]]


def test_ordinary_extract_returns_the_table_from_the_read_article(opened):  # noqa: F811
    worker, page = opened(
        "<article><h1>연간 일정</h1><p>"
        + "신청 기간과 회차별 결과를 정리한 일정표입니다. " * 16
        + "</p><table><caption>발표</caption><tr><th>회차</th><th>날짜</th></tr>"
        "<tr><td>01</td><td>11.15</td></tr></table></article>"
    )
    result = worker._extract_with_data(page, {})
    assert result["source_table"]["title"] == "발표"
    assert result["source_table"]["rows"][0]["values"] == ["01", "11.15"]


def test_virtual_grid_is_partial_even_on_last_observed_row(opened):  # noqa: F811
    worker, page = (
        opened("""<div role=grid aria-label=기록 aria-rowcount=200><div role=row>
        <span role=columnheader>자료</span></div><div role=row aria-rowindex=130>
        <span role=gridcell>이 줄</span></div></div>""")
    )
    table = worker._extract_with_data(page, {"table": 1})["source_table"]
    assert table["rows"] == [{"row": 130, "row_headers": [], "values": ["이 줄"]}]
    assert table["last_page"] and not table["all_rows_observed"]


def test_only_the_selected_tab_controlling_this_panel_supplies_scope(opened):  # noqa: F811
    worker, page = opened("""<div role=tablist>
        <button role=tab id=old aria-selected=false aria-controls=panel>첫날</button>
        <button role=tab id=now aria-selected=true aria-controls=panel>다음날</button>
        <button role=tab id=other aria-selected=true aria-controls=elsewhere>다른 지점</button></div>
        <section role=tabpanel id=panel aria-labelledby="now old other">
        <table><tr><th>시간</th></tr><tr><td>10:00</td></tr></table></section>""")
    result = worker._extract_with_data(page, {"table": 1})["source_table"]
    assert result["scope"] == ["다음날"]
    page.locator("#now").evaluate("el => el.setAttribute('aria-selected', 'false')")
    current = worker._extract_with_data(page, {"table": 1})["source_table"]
    assert current["version"] != result["version"] and current["scope"] == []


def test_continuation_rejects_changes_and_keeps_every_row():
    body = (
        "<table><tr><th>식별자</th></tr>"
        + "".join(f"<tr><td>{n:05}</td></tr>" for n in range(60))
        + "</table>"
    )
    snapshot = {
        "html": body,
        "url": "https://example.test",
        "title": "자료",
        "number": 1,
    }
    first = table_page(snapshot, budget=500)
    second = table_page(snapshot, offset=first["next_offset"], version=first["version"])
    assert second["last_page"]
    assert [r["values"][0] for r in first["rows"] + second["rows"]] == [
        f"{n:05}" for n in range(60)
    ]
    assert (
        table_page(
            dict(snapshot, title="다른 자료"), offset=1, version=first["version"]
        )["error"]
        == "table_changed"
    )
