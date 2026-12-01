"""화면에 그려진 표의 셀과 머리글을 원래 줄에 묶는다."""

from __future__ import annotations

import hashlib
import json

# 브라우저에서 보이는 값만 작은 표로 옮긴다. 원래 HTML에는 숨은 탭과 입력값도 있다.
TABLE_SNAPSHOT = r"""selection => {
  const selector = 'table,[role="table"],[role="grid"],[role="treegrid"]';
  const visible = e => !e.closest('[hidden],[aria-hidden="true"]') &&
    e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
  const tables = [...document.querySelectorAll(selector)].filter(e =>
    visible(e) && !['presentation','none'].includes(e.getAttribute('role')));
  const title = e => {
    const ids = (e.getAttribute('aria-labelledby') || '').split(/\s+/);
    const labels = ids.map(id => document.getElementById(id)).filter(Boolean);
    const heading = e.previousElementSibling;
    return labels.map(n => n.innerText || '').join(' ').trim() ||
      e.getAttribute('aria-label') || e.caption?.innerText ||
      (heading?.matches('h1,h2,h3,h4,h5,h6,[role="heading"]') && visible(heading) ? heading.innerText : '');
  };
  let number = selection;
  if (typeof selection !== 'number') {
    const owned = tables.filter(t => selection.contains(t) && !t.querySelector(selector) &&
      t.querySelector('th,[role="columnheader"],[role="rowheader"]'));
    if (owned.length !== 1) return null;
    number = tables.indexOf(owned[0]) + 1;
  }
  const list = tables.map((e, i) => ({number: i + 1, title: title(e).slice(0, 256)}));
  const table = tables[number - 1];
  if (!table) return {tables: list};
  const root = document.createElement('table');
  const rows = [...table.querySelectorAll('tr,[role="row"]')].filter(
    r => r.closest(selector) === table && visible(r));
  const groups = new Map();
  let size = 0;
  for (const r of rows) {
    size += 16;
    if (size > 1000000) return {error:'table_too_large', tables:list};
    const group = r.closest('thead,tbody,tfoot,[role="rowgroup"]') || table;
    if (!groups.has(group)) groups.set(group, groups.size);
    const row = root.insertRow();
    row.setAttribute('data-group', groups.get(group));
    if (group.tagName === 'THEAD') row.setAttribute('data-head','1');
    if (r.hasAttribute('aria-rowindex')) row.setAttribute('aria-rowindex', r.getAttribute('aria-rowindex'));
    for (const c of r.querySelectorAll('th,td,[role="cell"],[role="gridcell"],[role="rowheader"],[role="columnheader"]')) {
      if (!visible(c) || c.closest('tr,[role="row"]') !== r || c.closest(selector) !== table) continue;
      if (c.querySelector(selector)) return {error:'nested_table', tables:list};
      const cell = document.createElement(c.tagName === 'TH' ? 'th' : 'td');
      for (const a of ['scope','role','rowspan','colspan','aria-rowspan','aria-colspan','aria-colindex','headers','id']) {
        if (c.hasAttribute(a)) cell.setAttribute(a,c.getAttribute(a));
      }
      // 취소선 등 역할 표시는 별도 근거가 필요하다. 여기서는 보이는 원문을 보존한다.
      cell.textContent = c.innerText || '';
      size += cell.textContent.length + 32;
      if (size > 1000000) return {error:'table_too_large', tables:list};
      row.appendChild(cell);
    }
  }
  const scope = [];
  for (let panel = table.closest('[role="tabpanel"]'); panel; panel = panel.parentElement?.closest('[role="tabpanel"]')) {
    const ids = (panel.getAttribute('aria-labelledby') || '').trim().split(/\s+/);
    for (const id of ids) {
      const tab = document.getElementById(id);
      if (tab && visible(tab) && tab.getAttribute('role') === 'tab' &&
          tab.getAttribute('aria-selected') === 'true' &&
          (tab.getAttribute('aria-controls') || '').split(/\s+/).includes(panel.id)) {
        scope.push((tab.innerText || tab.getAttribute('aria-label') || '').trim());
      }
    }
  }
  return {html:root.outerHTML, title:title(table), scope, url:location.href, number,
    row_count:table.getAttribute('aria-rowcount'), col_count:table.getAttribute('aria-colcount'),
    role:table.getAttribute('role'), tables:list};
}"""


def _integer(value, default: int) -> int:
    return default if value is None else int(value)


def table_page(
    snapshot: dict, *, offset: int = 0, version: str = "", budget: int = 9000
) -> dict:
    """병합을 먼저 푼 뒤 줄 단위로 자른다. 바뀐 표는 이어 붙일 수 없다."""
    from lxml import etree

    if not snapshot.get("html"):
        return {
            "error": snapshot.get("error", "table_not_found"),
            "tables": snapshot.get("tables", []),
        }
    identity = [
        snapshot.get(key)
        for key in (
            "url",
            "number",
            "title",
            "scope",
            "html",
            "row_count",
            "col_count",
            "role",
        )
    ]
    stamp = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False).encode()
    ).hexdigest()
    if (offset or version) and version != stamp:
        return {"error": "table_changed", "instruction": "처음 줄부터 다시 읽어라."}
    try:
        root = etree.HTML(snapshot["html"])
        rows = root.xpath("//table/tr | //table/tbody/tr")
        grid = _expand(rows)
        headers, records = _records(grid, rows)
        indices = [
            _integer(row.get("aria-rowindex"), i) for i, row in enumerate(rows, 1)
        ]
        count = _integer(snapshot.get("row_count"), len(rows))
        width = max((len(line) for line in grid), default=0)
        cols = _integer(snapshot.get("col_count"), width)
    except (ValueError, OverflowError, TypeError):
        return {"error": "table_layout_ambiguous"}
    if not 0 <= offset <= len(records):
        return {"error": "table_offset_invalid"}
    result = {
        "url": snapshot["url"],
        "table": snapshot["number"],
        "title": snapshot["title"],
        "scope": snapshot.get("scope") or [],
        "version": stamp,
        "columns": headers,
        "rows": [],
        "offset": offset,
    }
    used = len(json.dumps(headers, ensure_ascii=False))
    for row in records[offset:]:
        cost = len(json.dumps(row, ensure_ascii=False))
        if used + cost > budget:
            if not result["rows"]:
                return {"error": "table_row_too_large", "row": row["row"]}
            break
        result["rows"].append(row)
        used += cost
    end = offset + len(result["rows"])
    if end < len(records):
        result["next_offset"] = end
    counted = (
        count == len(rows) and indices == list(range(1, count + 1)) and cols == width
    )
    if (
        snapshot.get("role") in {"grid", "treegrid"}
        and snapshot.get("row_count") is None
    ):
        counted = False
    result["all_rows_observed"] = counted and bool(records)
    result["last_page"] = end == len(records)
    return result


def _expand(rows):
    groups = {}
    for i, row in enumerate(rows):
        groups[row.get("data-group")] = i
    grid = [{} for _ in rows]
    expanded_cells = 0
    for i, row in enumerate(rows):
        column = 0
        for cell in row:
            while column in grid[i]:
                column += 1
            column = _integer(cell.get("aria-colindex"), column + 1) - 1
            height = _integer(cell.get("aria-rowspan", cell.get("rowspan")), 1)
            last = groups[row.get("data-group")]
            if height == 0:
                height = last - i + 1
            width = _integer(cell.get("aria-colspan", cell.get("colspan")), 1)
            if (
                column < 0
                or not 1 <= width
                or column + width > 256
                or not 1 <= height <= last - i + 1
            ):
                raise ValueError("span")
            expanded_cells += width * height
            if expanded_cells > 250000:
                raise ValueError("table_too_large")
            for target in grid[i : i + height]:
                for j in range(column, column + width):
                    if j in target:
                        raise ValueError("overlap")
                    target[j] = cell
            column += width
    if any(line and len(line) != max(line) + 1 for line in grid):
        raise ValueError("missing columns")
    return [[line[k] for k in range(len(line))] for line in grid]


def _records(grid, rows):
    width = max((len(line) for line in grid), default=0)
    columns = [[] for _ in range(width)]
    records = []
    labels = {
        cell.get("id"): (cell.text or "").strip()
        for row in rows
        for cell in row
        if cell.get("id")
        and (cell.tag == "th" or cell.get("role") in {"columnheader", "rowheader"})
    }
    seen = [set() for _ in range(width)]
    for index, (line, row) in enumerate(zip(grid, rows), 1):

        def is_column(cell):
            return (
                cell.get("role") == "columnheader"
                or cell.get("scope") in {"col", "colgroup"}
                or (
                    cell.tag == "th"
                    and cell.get("scope") not in {"row", "rowgroup"}
                    and cell.get("role") != "rowheader"
                    and not records
                )
            )

        if line and (row.get("data-head") or all(is_column(cell) for cell in line)):
            if records:
                raise ValueError("column headings changed")
            for j, cell in enumerate(line):
                if cell not in seen[j]:
                    columns[j].append((cell.text or "").strip())
                    seen[j].add(cell)
            continue
        values = [(cell.text or "").strip() for cell in line]
        row_heads = [
            value
            for value, cell in zip(values, line)
            if cell.get("role") == "rowheader"
            or cell.get("scope") in {"row", "rowgroup"}
            or (cell.tag == "th" and not cell.get("role") and not cell.get("scope"))
        ]
        if line:
            record = {
                "row": _integer(row.get("aria-rowindex"), index),
                "row_headers": row_heads,
                "values": values,
            }
            if any(cell.get("headers") for cell in line):
                try:
                    record["cell_headers"] = [
                        [labels[key] for key in cell.get("headers", "").split()]
                        for cell in line
                    ]
                except KeyError as exc:
                    raise ValueError("unknown header") from exc
            records.append(record)
    return columns, records
