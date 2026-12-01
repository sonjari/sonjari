"""저장된 셀과 읽은 표의 유일한 원문 행을 연결한다."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from zipfile import BadZipFile


def xlsx_read_errors():
    from xml.etree.ElementTree import ParseError
    from openpyxl.utils.exceptions import InvalidFileException
    from zlib import error as CompressionError

    # 공유 문자열·스타일 번호는 통합문서를 연 뒤 셀을 순회할 때 비로소 해석된다.
    return (OSError, ValueError, KeyError, IndexError, TypeError, EOFError, OverflowError,
            BadZipFile, InvalidFileException, ParseError, SyntaxError, CompressionError)


def _label(value):
    return " ".join(str(value).split()) if value is not None else ""


def source_pages(steps):
    # 같은 표를 다시 읽었으면 그 판본만 쓴다. 같은 주소의 옛 표와 새 표를 섞지 않는다.
    tables = {}
    for step in steps:
        if step.get("tool") != "browser_extract" or not step.get("ok"):
            continue
        evidence = step.get("evidence") or {}
        table = evidence.get("source_table")
        record = step.get("evidence_record") or {}
        if not isinstance(table, dict) or not record.get("evidence_id"):
            continue
        key = (
            evidence.get("url"),
            evidence.get("table_frame"),
            table["url"],
            table["table"],
        )
        pages = tables.setdefault(key, {})
        if pages and next(iter(pages.values()))[0]["version"] != table["version"]:
            pages.clear()
        pages[table["offset"]] = table, record["evidence_id"]
    return [page for pages in tables.values() for page in pages.values()]


def _row_index(head, pages, *, normalize=_label):
    matches = defaultdict(list)
    for table, evidence_id in pages:
        columns = [[normalize(part) for part in path] for path in table["columns"]]
        # 겹치는 말단 머리글은 윗머리까지 쓴 경우에만 하나로 정해진다.
        positions = []
        for label in head:
            found = [
                i
                for i, path in enumerate(columns)
                if path and label in (path[-1], " / ".join(path))
            ]
            if len(found) != 1:
                break
            positions.append(found[0])
        else:
            for row in table["rows"]:
                if any(i >= len(row["values"]) for i in positions):
                    continue
                # 셀의 명시적 머리글 연결이 표 위쪽 열과 다르면 자동 연결하지 않는다.
                if row.get("cell_headers") and any(
                    row["cell_headers"][i]
                    and _label(table["columns"][i][-1]) not in row["cell_headers"][i]
                    for i in positions
                ):
                    continue
                key = tuple(_label(row["values"][i]) for i in positions)
                matches[key].append((evidence_id, table, row, positions))
    return matches


def saved_cell_evidence(request, steps, *, unverified_prices=None):
    """같은 원문 행에서 열과 값이 모두 맞은 셀만 기록한다. 조건 충족 판정은 별도다."""
    pages = source_pages(steps)
    from .price_evidence import correct_prices, has_quantity_column, price_roles, price_sources

    cards = price_sources(steps)
    audit_prices = unverified_prices is not None and any(
        s.get("ok") and s.get("tool") in {"browser_read", "browser_extract"} for s in steps)
    if not pages and not cards and not audit_prices:
        return []
    paths = {}
    for step in steps:
        if step.get("ok") and step.get("tool") in {
            "local_write_document",
            "local_edit_spreadsheet",
        }:
            evidence = step.get("evidence") or {}
            path = evidence.get("output_path")
            if (
                path
                and Path(path).suffix.lower() == ".xlsx"
                and (step["tool"] == "local_write_document" or path in paths)
            ):
                paths[path] = step["step"]
    if not paths:
        return []
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    unreadable = xlsx_read_errors()

    bindings = []
    headers = {
        name
        for table, _ in pages
        for path in table["columns"]
        if path
        for name in (_label(path[-1]), " / ".join(map(_label, path)))
        if name
    }
    for path, step_number in paths.items():
        try:
            book = load_workbook(
                path, read_only=True, data_only=False, keep_links=False
            )
        except unreadable:
            continue
        try:
            for sheet in book.worksheets:
                columns, rows = sheet.max_column or 0, sheet.max_row or 0
                if not (
                    0 < columns <= 256
                    and 0 < rows <= 20000
                    and columns * rows <= 250000
                ):
                    continue
                head = ()
                index = {}
                price_head = []
                price_cols = []
                for row_number, cells in enumerate(sheet.values, 1):
                    values = tuple(map(_label, cells))
                    if (cards or audit_prices) and row_number == 1:
                        price_head = list(values)
                        if not has_quantity_column(values):
                            price_cols = [i for i, head in enumerate(values) if price_roles(head, request)]
                    elif price_cols:
                        prices = []
                        correct_prices([price_head, list(values)], cards, web_read=True, request=request, bindings=prices)
                        if audit_prices:
                            known = {price["column"] for price in prices}
                            for i in price_cols:
                                if i not in known and values[i]:
                                    unverified_prices.append({"write_step": step_number, "path": path, "sheet": sheet.title,
                                                             "cell": f"{get_column_letter(i + 1)}{row_number}",
                                                             "value": values[i], "status": "가격 역할 미확인"})
                        for price in prices:
                            column = price.pop("column")
                            label = price_head[column]
                            at = request.find(label)
                            bindings.append({
                                **price, "write_step": step_number, "sheet": sheet.title,
                                "cell": f"{get_column_letter(column + 1)}{row_number}",
                                **({"request_quote": label, "request_span": [at, at + len(label)]} if at >= 0 else {}),
                            })
                    while values and not values[-1]:
                        values = values[:-1]
                    if not values:
                        head = ()
                        continue
                    if all(v in headers for v in values):
                        head = values if len(set(values)) == len(values) else ()
                        index = _row_index(head, pages) if head else {}
                        continue
                    if len(values) != len(head):
                        head = ()
                        continue
                    if any(value.startswith("=") for value in values):
                        continue
                    matches = index.get(values, [])
                    if len(matches) != 1:
                        continue
                    evidence_id, table, row, positions = matches[0]
                    scope = []
                    for literal in dict.fromkeys(
                        [table["title"], *table["scope"], *row["row_headers"]]
                    ):
                        at = request.find(literal)
                        if len(literal.strip()) > 1 and at >= 0:
                            scope.append(
                                {
                                    "quote": literal,
                                    "request_span": [at, at + len(literal)],
                                }
                            )
                    for j, label in enumerate(head):
                        start = request.find(label)
                        if start < 0 or not values[j]:
                            continue
                        bindings.append(
                            {
                                "request_quote": label,
                                "request_span": [start, start + len(label)],
                                "evidence_id": evidence_id,
                                "table_version": table["version"],
                                "source_row": row["row"],
                                "source_column": positions[j] + 1,
                                "column_headers": table["columns"][positions[j]],
                                "row_headers": row["row_headers"],
                                "request_scope": scope,
                                "table_title": table["title"],
                                "quote": row["values"][positions[j]],
                                "write_step": step_number,
                                "sheet": sheet.title,
                                "cell": f"{get_column_letter(j + 1)}{row_number}",
                            }
                        )
        except unreadable:
            # 읽다가 잠기거나 바뀐 파일의 일부 연결을 성공으로 남기지 않는다.
            bindings = [
                binding for binding in bindings if binding["write_step"] != step_number
            ]
            if audit_prices:
                unverified_prices[:] = [item for item in unverified_prices if item["path"] != path]
        finally:
            book.close()
    return bindings


def checked_write_arguments(name, arguments, request, steps, *, price_changes=None):
    """도구가 실제 쓸 표 모양에서 검사한다. 호출자의 인자와 예전 걸음은 보존한다."""
    if name != "local_write_document" or not isinstance(arguments, dict):
        return arguments
    fmt = str(arguments.get("format") or Path(str(arguments.get("path") or "")).suffix).lower().lstrip(".")
    if fmt not in {"xlsx", "csv"}:
        return arguments
    from .documents import _as_rows, _blocks_from_payload, _sheet_rows, _sheet_titles, _with_inferred_types, rows_from_blocks
    from .price_evidence import correct_prices, price_sources
    from .schedule_evidence import Schedule, checked_grid, schedule_pages

    rule = Schedule.requested(request) if fmt == "xlsx" else None
    web_read = any(s.get("ok") and s.get("tool") in {"browser_read", "browser_extract"} for s in steps)
    if not (rule or web_read):
        return arguments
    cards = price_sources(steps)
    sources = schedule_pages(steps) if rule else []

    def check(grid, sheet):
        # 문서 도구의 정규화는 늘 새 행을 돌려준다. 수정 여부는 그리드끼리 비교한다.
        revised = [list(row) for row in grid]
        if rule:
            revised, _ = checked_grid(rule, sources, revised)
        changes = [] if price_changes is not None else None
        correct_prices(revised, cards, web_read=web_read, request=request, changes=changes)
        if changes:
            price_changes.extend({**change, "sheet": sheet} for change in changes)
        return revised

    sheets = arguments.get("sheets")
    if fmt == "xlsx" and isinstance(sheets, dict) and sheets:
        updated = dict(sheets)
        for (title, value), actual in zip(sheets.items(), _sheet_titles(list(sheets))):
            grid = _sheet_rows(value)
            checked = check(grid, actual)
            if grid != checked:
                updated[title] = checked
        return {**arguments, "sheets": updated} if updated != sheets else arguments
    grid = _as_rows(arguments.get("rows"))
    if not grid:
        grid = rows_from_blocks(_with_inferred_types(_blocks_from_payload(arguments.get("blocks"))))
    checked = check(grid, "Sheet1" if fmt == "xlsx" else "")
    if checked == grid:
        return arguments
    return {**{k: v for k, v in arguments.items() if k != "blocks"}, "rows": checked}
