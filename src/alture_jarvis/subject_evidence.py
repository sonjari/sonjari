"""Compare each numeric answer cell with the owners of that value in observed rows."""
from collections import defaultdict
from dataclasses import dataclass
import re

from .answer_gate import table_cells
from .form_selection import _AMBIGUOUS, _AXES, _FIELDS, _field_requests, _forms, _mention
from .price_evidence import _money_key
from .table_evidence import source_pages


_CLASS = {"등급", "종목", "종목명", "상품", "상품명", "노선", "노선명", "구분", "유형",
          "product", "product name", "item", "route", "grade", "category", "type"}
_APPLIES = {"적용 대상", "적용대상", "대상 상품", "applies to", "applicable products"}
_ROUND_HEADS = {"회차", "회별", "차수", "구분", "round"}
_ROUND = re.compile(r"(?:제\s*)?(\d+)\s*회")
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?=년|[-./]\d|\s*년도)")
_DATE = re.compile(r"(?<!\d)(?:(\d{4})[./-])?(\d{1,2})[./-](\d{1,2})(?!\d)")
_PHASE = re.compile(r"필기|실기|면접")
_ALIASES = ("정보처리기사", "정처기", "Engineer Information Processing")
_COMMON = re.compile(r"공통|공동|전\s*등급|all grades|shared", re.I)
_UNKNOWN = re.compile(r"공통|전체|미정|미상|미확인|미기재|해당\s*없음|^(?:기타|없음|unknown|n/?a|all)$", re.I)
_NAME = r"[^\W\d_][\w-]*(?:[ \t]+[A-Za-z][\w-]*){0,5}"
_EVENT = re.compile(rf"(?P<names>{_NAME}(?:\s*[·/]\s*{_NAME})*)[ \t]+(?:제\s*)?(?P<n>\d+)\s*회(?=\s|$)(?P<detail>.*)")
_LABELED = re.compile(r"\s*[-*]?\s*([\w ]{1,80}?)\s*(?:[:：]|은\s|는\s)\s*((?:제\s*)?[$₩€£]?\d[\d.,:~/ -]*(?:회|원|명|개|분|시|%|km)?)(?:입니다)?[.]?\s*", re.I)


def _forms_for(name):
    if name.casefold() in (a.casefold() for a in _ALIASES):
        return _ALIASES
    return _forms(name)


def _canon(name):
    return _forms_for(name)[0].casefold()


def _targets(text, choices, compound=False):
    choices = {name for name in choices if name}
    found = {_canon(name) for name in choices if any(
        _mention(text, a) or _mention(text, a + "의") for a in _forms_for(name))}
    if compound:
        for alias in _ALIASES:
            if _mention(text, alias):
                text += " " + _ALIASES[0]
                break
        for word in re.findall(r"[가-힣]+", text):
            stem = re.sub(r"(?:에서|으로|의|을|를|은|는|와|과|만)$", "", word)
            suffixes = [c for c in choices if len(c) >= 2 and (word.endswith(c) or stem.endswith(c))]
            if suffixes:
                found.add(_canon(max(suffixes, key=len)))
    return found


def _events(cell):
    """A bare name before a comma may share the *following* numbered event."""
    for line in cell.splitlines():
        pending = []
        leading_date = _DATE.match(line.strip())
        date = leading_date[0] if leading_date else ""
        line = line.strip()[len(date):].lstrip()
        for segment in re.split(r"[,;]", line):
            part = segment.strip()
            event = _EVENT.fullmatch(part)
            if event:
                names = re.split(r"\s*[·/]\s*", event["names"])
                # An unqualified comma list has unclear ownership. The names
                # are possible members but cannot support an exclusive verdict.
                clear = not pending or bool(_COMMON.search(event["detail"]))
                yield event["n"], (*pending, *names), event["detail"], part, clear, date
                pending = []
            elif re.fullmatch(_NAME, part):
                pending.append(part)
            else:
                pending = []


def labeled_lines(text):
    if not isinstance(text, str):
        return []
    found, heading = [], ""
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        title = re.fullmatch(r"(?:#{1,6}\s+(.{1,80})|\[([^\[\]]{1,80})\])", line)
        if title:
            heading = title[1] or title[2]
            continue
        field = _LABELED.fullmatch(line) if heading and len(line) <= 160 else None
        if field:
            found.append((number, heading, field[1].strip(), field[2].strip()))
        elif len(line) <= 500 and "회" in line and any(_events(line)):
            found.append((number, heading, "", line))
        else:
            heading = ""
        if len(found) > 50:
            return []
    return found


def _pages(steps):
    yield from source_pages(steps)
    latest = {}
    for step in steps:
        if step.get("tool") not in {"browser_read", "browser_extract"} or not step.get("ok"):
            continue
        e = step.get("evidence") or {}
        key = (e.get("url"), e.get("frame"), e.get("selector"), e.get("offset", 0))
        latest[key] = e, (step.get("evidence_record") or {}).get("evidence_id")
    for e, evidence_id in latest.values():
        if not evidence_id:
            continue
        # Flattening a native table loses its date and headings. Keep its
        # structured reading, plus independent sections from the same extract.
        rows = (e.get("source_table") or {}).get("rows", [])
        native_lines = {line.strip() for r in rows for v in [*r["values"], " ".join(r["values"])]
                        for line in v.splitlines()}
        for number, heading, label, value in e.get("subject_lines", ()):
            if not heading and value in native_lines:
                continue
            yield {"title": heading, "scope": [], "columns": [[label] if label else []],
                   "rows": [{"row": number, "values": [value]}]}, evidence_id


def _key(value):
    rnd = _ROUND.fullmatch(value)
    return ("round", rnd[1]) if rnd else _money_key(value) or value


@dataclass
class Claim:
    label: str
    value: str
    fields: dict
    context: str = ""


def _claims(answer, labels):
    header = previous = []
    for line in answer.splitlines():
        if "|" not in line:
            header = previous = []
            field = _LABELED.fullmatch(line)
            if field:
                prefix, value = field[1].strip(), field[2].strip()
                # Prose may prefix the real field with its owner and a verb.
                match = next((h for h in labels if prefix.casefold().endswith(" " + h)), prefix.casefold())
                yield Claim(match, value, {match: value}, prefix)
            continue
        cells = [c.strip().strip("*").strip() for c in table_cells(line)]
        if len(cells) == len(previous) and all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
            header = previous
        elif header and len(cells) == len(header):
            fields = dict(zip(header, cells))
            for label, value in fields.items():
                if re.search(r"\d", value):
                    yield Claim(label, value, fields)
                    if _ROUND.fullmatch(label):
                        yield Claim("회차", label, fields)
        previous = [c.casefold() for c in cells]


def _axis(request, claim, choices, owners, *, compound=False, applies="", title=""):
    """None = irrelevant axis, empty pair = unresolved, equal pair = positive evidence."""
    wanted = _targets(request, choices, compound)
    if not wanted:
        return None
    stated = _targets(" ".join(v for k, v in claim.fields.items() if k in _CLASS) + " " + claim.context,
                      choices, compound)
    if stated:
        # A row explicitly named in a multi-product answer owns its price.
        # An unsolicited extra row cannot certify the user's target.
        if not stated <= wanted and not re.search(r"다른\s*상품|other\s+products", request, re.I):
            return ("", "")
        wanted = stated
    if len(wanted) != 1:
        return ("", "")
    want = next(iter(wanted))
    owners = {owner for owner in owners if owner}
    owns_row = want in {_canon(n) for n in owners}
    if applies:
        members = _targets(applies, choices, compound)
        if _AMBIGUOUS.search(applies):
            return ("", "")
        if want in members:
            return want, want
        if (owns_row and members) or _UNKNOWN.search(applies) or (_COMMON.search(applies) and not members):
            return ("", "")
    if owns_row:
        return want, want
    if len(owners) != 1:
        return ("", "")
    actual = next(iter(owners))
    parent = re.search(re.escape(actual) + r"\s*전체", title)
    if parent or _COMMON.search(title) or title.strip() == actual:
        # Only an explicitly inclusive parent can prove membership.
        if parent and _COMMON.search(title):
            return want, want
        return ("", "")
    if not re.search(r"[^\W\d_]", actual) or _UNKNOWN.search(actual) or _AMBIGUOUS.search(actual):
        return ("", "")
    if want in _targets(actual, choices):
        return want, want
    if bool(re.search("[가-힣]", want)) != bool(re.search("[가-힣]", _canon(actual))):
        return ("", "")  # No declared equivalence across scripts.
    return want, actual


def _scope(request, claim, labels):
    for _, options in _AXES.values():
        if not _targets(request, options):
            continue
        readings = [(_targets(label, options), label) for label in labels]
        readings = [(owners, label) for owners, label in readings if owners]
        if readings:
            shared = set.intersection(*(owners for owners, _ in readings))
            if not shared or any(_AMBIGUOUS.search(label) or (len(owners) > 1 and not _COMMON.search(label))
                                 for owners, label in readings):
                yield "", ""
            else:
                yield _axis(request, claim, options, shared)
        else:
            yield "", ""


def _route(fields):
    return tuple(next((fields[k] for k in _FIELDS[axis] if k in fields), "") for axis in ("origin", "destination"))


def _verdict(pairs):
    pairs = {p for p in pairs if p is not None}
    if not pairs or ("", "") in pairs:
        return "", ""
    differences = {p for p in pairs if _canon(p[0]) != _canon(p[1])}
    if len(differences) == 1:
        return differences.pop()
    return ("", "") if differences else next(iter(pairs))


def _years(text):
    return set(_YEAR.findall(text))


def _observations(table, evidence_id, request, route, claims, by_field, by_round):
    paths, rows = table["columns"], table["rows"]
    heads = [p[-1].casefold() if p else "" for p in paths]
    title = " ".join([table["title"], *table["scope"]])
    classes = {i: {r["values"][i] for r in rows if i < len(r["values"])}
               for i, h in enumerate(heads) if h in _CLASS}
    groups = defaultdict(set)
    for p in paths:
        if len(p) >= 2:
            groups[(*p[:-2], p[-1])].add(p[-2])
    events = defaultdict(list)
    owners = defaultdict(set)
    for r in rows:
        for col, cell in enumerate(r["values"]):
            if "회" in cell:
                for event in _events(cell):
                    events[r["row"]].append((col, event))
                    owners[col].update(event[1])
    for r in rows:
        values = r["values"]
        fields = dict(zip(heads, values))
        dates = [v for h, v in zip(heads, values) if h in {"날짜", "일자", "연도", "년도", "date", "year"}
                 or (not h and _DATE.fullmatch(v))]
        years = _years(" ".join(dates))
        years.update(v for v in dates if re.fullmatch(r"\d{4}", v))
        years = years or _years(title)
        applies = " ".join(v for h, v in fields.items() if h in _APPLIES)
        indexes = set()
        for h, v in zip(heads, values):
            indexes.update(by_field.get((h, _key(v)), ()))
        for _, event in events[r["row"]]:
            indexes.update(by_round.get(event[0], ()))
        for index in sorted(indexes):
            claim = claims[index]
            wanted_years = _years(" ".join(claim.fields.values())) or _years(request)
            if years and wanted_years and years.isdisjoint(wanted_years):
                continue
            for col, (number, names, detail, literal, clear, event_date) in events[r["row"]]:
                if event_date and wanted_years and _years(event_date) and _years(event_date).isdisjoint(wanted_years):
                    continue
                observed_dates = [event_date] if event_date else dates
                rnd = _ROUND.fullmatch(claim.value)
                round_claim = claim.label in _ROUND_HEADS and rnd and rnd[1] == number
                # A calendar date is evidence for a measured field only when
                # the event in this row names that phase and the same round.
                answer_rounds = {m[1] for h, v in claim.fields.items() if h in _ROUND_HEADS and (m := _ROUND.fullmatch(v))}
                date_claim = (claim.value in observed_dates and number in answer_rounds
                              and bool(set(_PHASE.findall(claim.label)) & set(_PHASE.findall(detail))))
                if not round_claim and not date_claim:
                    continue
                pair = _axis(request, claim, owners[col], names, compound=True) if clear else None
                phases = set(_PHASE.findall(" ".join(claim.fields))) or set(_PHASE.findall(request))
                if round_claim and pair and pair[0] == pair[1] and phases and not phases.intersection(_PHASE.findall(detail)):
                    pair = None
                # A date for the same phase that disagrees with the answer
                # identifies a different reading; its number alone cannot bind it.
                phase_dates = [v for h, v in claim.fields.items() if _DATE.fullmatch(v)
                               and set(_PHASE.findall(h)) & set(_PHASE.findall(detail))]
                if round_claim and phase_dates and observed_dates and not set(phase_dates).intersection(observed_dates):
                    pair = None
                yield index, pair or ("", ""), evidence_id, table, r, col, literal

            for col, (path, value) in enumerate(zip(paths, values)):
                if not path or heads[col] != claim.label or _key(value) != _key(claim.value):
                    continue
                others = [(h, v) for p, h, v in zip(paths, heads, values) if p and p[:-1] == path[:-1]]
                if any(h in claim.fields and h not in _CLASS and re.search(r"\d", claim.fields[h])
                       and _key(claim.fields[h]) != _key(v) for h, v in others):
                    continue
                explicit = (r.get("cell_headers") or [[] for _ in paths])[col]
                labels = [title, *path, *r.get("row_headers", []), *explicit, *(values[i] for i in classes if i < len(values))]
                pairs = list(_scope(request, claim, labels))
                for i, choices in classes.items():
                    if i < len(values):
                        pairs.append(_axis(request, claim, choices, [values[i]], compound=heads[i] == "등급",
                                           applies=applies, title=title))
                if len(path) >= 2:
                    pairs.append(_axis(request, claim, groups[(*path[:-2], path[-1])], [path[-2]], title=title))
                actual_route = _route(fields)
                if route:
                    # 출발/도착 can also denote times. Only bind the two
                    # requested endpoints, with direction preserved.
                    if actual_route in (route, route[::-1]):
                        pairs.append((" → ".join(route), " → ".join(actual_route)))
                    else:
                        pairs.append(("", ""))
                verdict = _verdict(pairs) if not explicit or path[-1] in explicit else ("", "")
                yield index, verdict, evidence_id, table, r, col, value


def subject_conflicts(request, answer, steps, unverified=None):
    """Only unanimous contradictions penalize completion. Missing support never verifies it."""
    if not any(str(step.get("tool", "")).startswith("browser_") for step in steps):
        return []
    pages = list(_pages(steps))
    labels = {p[-1].casefold() for table, _ in pages for p in table["columns"] if p}
    claims = list(_claims(answer, sorted(labels, key=len, reverse=True)))
    if not claims or not request:
        return []
    route_fields = _field_requests(request)
    route = (route_fields["origin"], route_fields["destination"]) if {"origin", "destination"} <= route_fields.keys() else ()
    candidates = defaultdict(list)
    by_field, by_round = defaultdict(list), defaultdict(list)
    for i, claim in enumerate(claims):
        by_field[claim.label, _key(claim.value)].append(i)
        for h, v in claim.fields.items():
            if h in _ROUND_HEADS and (number := _ROUND.fullmatch(v)):
                by_round[number[1]].append(i)
    # Comparisons can have one explicit owner per output row. Negated and
    # alternative requests still cannot establish an exclusive target.
    if not _AMBIGUOUS.search(re.sub(r"비교|각각|\bcompare\b", "", request, flags=re.I)):
        for table, evidence_id in pages:
            for i, pair, eid, page, row, col, source in _observations(table, evidence_id, request, route, claims, by_field, by_round):
                candidates[i].append((pair, eid, page, row, col, source))
    scoped_request = route or any(_targets(request, opts) for _, opts in _AXES.values())
    conflicts = []
    for i, claim in enumerate(claims):
        matches = candidates[i]
        if any(w and _canon(w) == _canon(a) for (w, a), *_ in matches):
            continue
        pairs = {m[0] for m in matches}
        if len(pairs) == 1 and ("", "") not in pairs:
            (want, actual), eid, page, row, col, source = matches[0]
            conflicts.append({"requested": want, "actual": actual, "label": claim.label, "value": claim.value,
                              "source": source, "evidence_id": eid, "table": page.get("table"),
                              "title": page["title"], "scope": page["scope"], "headers": page["columns"][col],
                              "row": row["row"], "column": col + 1})
        elif unverified is not None and (candidates or scoped_request or claim.label in labels or claim.label in _ROUND_HEADS):
            unverified.append({"label": claim.label, "value": claim.value})
    return conflicts
