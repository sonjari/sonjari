"""날짜·지점·시작 시각을 함께 지정한 일정표를 같은 원문 행과 대조한다."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from itertools import chain

from .table_evidence import _label, _row_index, source_pages, xlsx_read_errors

_DATE = re.compile(r"(?<!\d)(?:(\d{4})\s*(?:년|[-./])\s*)?(\d{1,2})\s*(?:월|[-./])\s*(\d{1,2})(?:일|(?!\d))")
_BRANCH = re.compile(r"([가-힣A-Za-z0-9]+(?:지점|점))(?=에서|의|\s|$)")
# '점'만으로 장소를 정할 수 없다. 요청에서는 장소를 지목하는 구문까지 본다.
_BRANCH_REQUEST = re.compile(r"([가-힣A-Za-z0-9]+(?:지점|점))(?=에서|의\s|\s+(?=\d{1,4}(?:년|월|[-./]))|\s*(?:지점|매장)\b)")
_COMMON_NOUNS = {"장점", "단점", "관점", "시점", "백화점"}


def _branches(text, *, request=False):
    pattern = _BRANCH_REQUEST if request else _BRANCH
    return {word for word in pattern.findall(text) if word not in _COMMON_NOUNS
            and not word.endswith("백화점")}


_CLOCK = re.compile(r"(오전|오후|저녁|아침)?\s*(\d{1,2})\s*(?:시(?!간)(?:\s*(\d{1,2})분)?|:(\d{2}))")
_BOUNDARY = r"이후|이전|부터|까지|초과|미만"
_LIMIT = re.compile(_CLOCK.pattern + rf"\s*({_BOUNDARY})")
_NEGATION = re.compile(r"제외|빼|뺀|말고|아닌|아니|않|제하")
_COUNT = re.compile(r"(?<!\d)(\d+)\s*(?:편|건|개)(?=[을를의만\s,.]|$)")
_FIELDS = {
    "제목": {"영화제목", "영화명", "제목", "작품명", "공연명", "행사명"},
    "시작": {"시작", "시작시간", "시작시각", "상영시작", "시작일시"},
    "공간명": {"장소명", "상영관", "상영관명", "공연장", "강의실", "행사장"},
}


def _field(value):
    name = "".join(_label(value).split())
    return next((k for k, names in _FIELDS.items() if name in names), name)


def _dates(text):
    return {(int(y) if y else None, int(m), int(d)) for y, m, d in _DATE.findall(text)}


@dataclass(frozen=True)
class Schedule:
    dates: set
    branches: set
    minute: int
    boundary: str
    count: int

    @classmethod
    def requested(cls, request):
        compact = "".join(request.split())
        if not all(any(word in compact for word in choices) for choices in _FIELDS.values()):
            return None
        clocks = list(_CLOCK.finditer(request))
        limit = list(_LIMIT.finditer(request))
        counts = _COUNT.findall(request)
        dates, branches = _dates(request), _branches(request, request=True)
        if not (dates and branches and clocks and counts and re.search(r"엑셀|xlsx|스프레드시트", request, re.I)):
            return None
        if not limit:
            return cls(dates, branches, 0, "", int(counts[0]))
        part, hour, minute, colon, boundary = limit[0].groups()
        h = int(hour)
        clock_valid = (1 <= h <= 12 if part else 0 <= h <= 23) and int(minute or colon or 0) < 60
        if part:
            h = h % 12 + (12 if part in {"오후", "저녁"} else 0)
        # 겹치는 조건을 하나로 축약하면 엉뚱한 일정이 통과한다.
        # 부정한 조건이나 대안 중 어느 쪽인지 정할 수 없으면 기간·지점도 삭제 근거로 쓰지 않는다.
        single_clock = len(clocks) == 1 and len(re.findall(r"오전|오후|저녁|아침", request)) <= 1
        outside = request[:limit[0].start()] + " " + request[limit[0].end():]
        other_bound = re.search(rf"(?<![가-힣])(?:{_BOUNDARY})", outside)
        other_hour = re.search(r"\d+\s*(?:또는|혹은|내지|이나|와|과|[~/–-])\s*$", request[:limit[0].start()])
        valid = (clock_valid and (part or colon or not 1 <= h <= 12) and single_clock and not other_bound and not other_hour
                 and not _NEGATION.search(request) and int(counts[0]) > 0
                 and len(limit) == len(counts) == 1 and len(dates) == len(branches) == 1)
        return cls(dates, branches, h * 60 + int(minute or colon or 0), boundary if valid else "", int(counts[0]))

    def verdict(self, table, source_row, start):
        if not self.boundary:
            return "unknown"
        scope = [table["title"], *table["scope"]]
        for path, value in zip(table["columns"], source_row["values"]):
            if path and _field(path[-1]) in {"날짜", "일자", "상영일", "지점", "지점명", "행사일"}:
                scope.append(value)
        dates, branches = set(), set()
        for literal in scope:
            # 설명 속의 발매일·종료일은 행의 날짜가 아니다. 범위 표지만 받아들인다.
            remainder = _BRANCH.sub(" ", _DATE.sub(" ", literal))
            if re.fullmatch(r"[\s,·|:/()\[\]-]*(?:(?:상영시간표|시간표|일정표|일정|날짜|지점)[\s,·|:/()\[\]-]*)*", remainder):
                dates.update(_dates(literal))
                branches.update(_branches(literal))
        wanted_year, month, day = next(iter(self.dates))
        date_ok = False
        if len(dates) == 1:
            year, m, d = next(iter(dates))
            if (m, d) != (month, day) or (wanted_year and year and year != wanted_year):
                return "contradicted"
            date_ok = not wanted_year or year == wanted_year
        if len(branches) == 1 and branches != self.branches:
            return "contradicted"
        time = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", start)
        if not time:
            return "unknown"
        minutes = int(time[1]) * 60 + int(time[2])
        within = {"이후": minutes >= self.minute, "부터": minutes >= self.minute,
                  "이전": minutes <= self.minute, "까지": minutes <= self.minute,
                  "초과": minutes > self.minute, "미만": minutes < self.minute}[self.boundary]
        if not within:
            return "contradicted"
        return "verified" if date_ok and branches == self.branches else "unknown"


_BODY_HEAD = ["제목", "시작", "공간명", "지점", "날짜"]


def labeled_schedule_rows(text):
    """줄 경계와 다섯 값의 이름을 모두 읽은 경우만 한 행으로 삼는다."""
    rows = []
    for number, line in enumerate(text.splitlines(), 1):
        if not (":" in line or "：" in line) or len(line) > 500:
            continue
        parts = re.split(r"[|\t]", line.strip().strip("|"))
        if len(parts) != len(_BODY_HEAD):
            continue
        fields = {}
        for part in parts:
            item = re.fullmatch(r"\s*([^:：]{1,20})[:：]\s*(.+?)\s*", part)
            if item:
                fields[_field(item[1])] = item[2]
        if fields.keys() == set(_BODY_HEAD):
            rows.append({"row": number, "values": [fields[k] for k in _BODY_HEAD], "row_headers": []})
    return rows


def schedule_pages(steps):
    pages = source_pages(steps)
    readings = {}
    for step in steps:
        if not step.get("ok") or step.get("tool") != "browser_read":
            continue
        evidence = step.get("evidence") or {}
        if evidence.get("offset"):
            continue
        source = evidence.get("url")
        readings.pop(source, None)
        rows = evidence.get("schedule_rows")
        record = step.get("evidence_record") or {}
        if rows and record.get("evidence_id"):
            readings[source] = ({"title": "", "scope": [], "columns": [[h] for h in _BODY_HEAD],
                                 "rows": rows, "version": record.get("content_hash") or record["evidence_id"]},
                                record["evidence_id"])
    return [*pages, *readings.values()]


_OK, _UNKNOWN = "확인", "원문 대조 못 함"


def checked_grid(rule, pages, grid):
    if not grid:
        return [], []
    width = max(map(len, grid))
    rows = [list(row) + [""] * (width - len(row)) for row in grid]
    # 다시 저장할 때 우리 표시를 값 근거로 쓰지 않는다. 사용자의 다른 열은 제자리에 둔다.
    status_col = next((i for i in reversed(range(width)) if rows[0][i] == "확인" and
                       all(row[i] in (_OK, _UNKNOWN, "", None) for row in rows[1:])), None)
    if status_col is None:
        status_col = width
        for row in rows:
            row.append("")
        rows[0][-1] = "확인"
    head = tuple(_field(v) for i, v in enumerate(rows[0]) if i != status_col)
    index = {}
    if set(_FIELDS) <= set(head) and len(set(head)) == len(head):
        index = _row_index(head, pages, normalize=_field)
    keep, bindings = [rows[0]], []
    for number, row in enumerate(rows[1:], 2):
        values = tuple(_label(v) for i, v in enumerate(row) if i != status_col)
        matches = index.get(values, []) if all(values) and not any(v.startswith("=") for v in values) else []
        verdicts = [rule.verdict(m[1], m[2], values[head.index("시작")]) for m in matches]
        if verdicts and all(v == "contradicted" for v in verdicts):
            continue
        row[status_col] = _UNKNOWN
        if "verified" in verdicts:
            evidence_id, table, source_row, positions = matches[verdicts.index("verified")]
            row[status_col] = _OK
            bindings.append({"title": values[head.index("제목")], "saved_row": number, "evidence_id": evidence_id,
                             "version": table["version"], "source_row": source_row["row"],
                             "source_columns": [position + 1 for position in positions]})
        keep.append(row)
    return keep, bindings


def saved_schedule_status(request, steps):
    rule = Schedule.requested(request)
    if rule is None:
        return None
    from openpyxl import load_workbook

    pages = schedule_pages(steps)
    paths = {p for step in steps if step.get("ok") and step.get("tool") == "local_write_document"
             if (p := (step.get("evidence") or {}).get("output_path")) and Path(p).suffix.lower() == ".xlsx"}
    verified, unknown, contradicted, unread = [], 0, 0, 0
    schedule_paths = []
    unreadable = xlsx_read_errors()
    bindings = []
    for path in sorted(paths):
        titles = set()
        found = False
        file_bindings = []
        file_unknown = file_contradicted = 0
        try:
            book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
            try:
                for sheet in book.worksheets:
                    rows = iter(sheet.values)
                    header = next(rows, ())
                    if not _FIELDS.keys() <= {_field(v) for v in header}:
                        continue
                    found = True
                    if (sheet.max_column or 0) * (sheet.max_row or 0) > 250000:
                        unread += 1
                        continue
                    grid = list(chain((header,), rows))
                    kept, matches = checked_grid(rule, pages, grid)
                    titles.update(match["title"] for match in matches)
                    file_unknown += max(len(kept) - 1, 0) - len(matches)
                    file_contradicted += len(grid) - len(kept)
                    file_bindings.extend({**match, "path": path, "sheet": sheet.title} for match in matches)
            finally:
                book.close()
        except unreadable:
            unread += 1
            continue
        if found:
            schedule_paths.append(path)
            verified.append(len(titles))
            bindings.extend(file_bindings)
            unknown += file_unknown
            contradicted += file_contradicted
    count = min(verified, default=0)
    return {"requested": rule.count, "verified_titles": count, "bindings": bindings, "unverified_rows": unknown,
            "contradicted_rows": contradicted,
            "unread_files_or_sheets": unread, "paths": schedule_paths,
            "partial": not schedule_paths or not rule.boundary or count < rule.count or bool(contradicted or unread)}
