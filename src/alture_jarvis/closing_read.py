"""산출물 차례에 사용자가 요구한 빈 칸 하나만 따라 읽는다."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from .table_evidence import source_pages


class ObservedNavigation(dict):
    """관문이 원기록과 맞춘 대상. 저장하거나 JSON으로 다시 받으면 일반 사전이 된다."""


def listed_fields(request):
    """열거한 열만 꺼낸다. 앞의 조사 대상·뒤의 파일 지시는 열 이름에서 뺀다."""
    fields = []
    for part in re.split(r"[,·，]", request):
        if part == request:
            return []
        label = re.split(
            r"(?:별로|의\s+|항목은|columns?\s*[:=])", part, flags=re.IGNORECASE
        )[-1]
        label = re.split(
            r"(?:까지|을\s|를\s|으로\s|로\s|\s+in\s+(?:a|an|the)\s)",
            label,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        label = label.strip(" '\"\t\n")
        if 1 < len(label) <= 32 and len(label.split()) <= 4 and label in request:
            fields.append(label)
    return fields


def _column_seen(field, subject, steps):
    versions = {}
    for table, _ in source_pages(steps):
        versions.setdefault(table["version"], []).append(table)
    for chunks in versions.values():
        end = 0
        relevant = []
        for table in sorted(chunks, key=lambda item: item["offset"]):
            columns = [j for j, path in enumerate(table["columns"]) if field in path]
            if (
                len(columns) != 1
                or not table["all_rows_observed"]
                or table["offset"] != end
            ):
                break
            j = columns[0]
            for row in table["rows"]:
                if (
                    subject in row["values"]
                    or subject in table["scope"]
                    or subject in table["title"].split()
                ):
                    relevant.append(
                        j < len(row["values"]) and bool(row["values"][j].strip())
                    )
            end += len(table["rows"])
            if table["last_page"] and relevant and all(relevant):
                return True
    return False


def _same_origin(url, other):
    try:
        a, b = urlsplit(url), urlsplit(other)
        return (
            bool(a.hostname)
            and a.scheme in {"https", "http"}
            and (a.scheme, a.netloc) == (b.scheme, b.netloc)
            and not b.username
        )
    except ValueError:
        return False


def navigation_targets(result, subject):
    targets = []
    for match in result.get("matches", []):
        if (
            not isinstance(match, dict)
            or match.get("disabled")
            or subject not in str(match.get("name") or "")
        ):
            continue
        href = str(match.get("href") or "")
        if match.get("role") == "tab" or (
            match.get("tag") == "a" and _same_origin(result.get("url", ""), href)
        ):
            targets.append(
                {
                    key: match.get(key, "")
                    for key in ("ref", "name", "href", "role", "tag")
                }
            )
    return targets


def _bare(text):
    return "".join(str(text).split())


def closing_read(request, name, args, steps):
    """걸음 기록이 예산이다. 실패와 재개가 남은 횟수를 바꾸지 않는다."""
    used = [s for s in steps if s.get("closing_read")]
    if len(used) >= 3:
        return None
    here = next(
        (
            s
            for s in reversed(steps)
            if str(s.get("tool", "")).startswith("browser_") and s.get("ok")
        ),
        {},
    )
    url = (here.get("evidence") or {}).get("url") or ""
    if not url or not _same_origin(url, url):
        return None
    previous = here.get("closing_read") or {}
    if name == "browser_find":
        subject = str(args.get("query") or "").strip()
        # 한국어 띄어쓰기는 흔들린다(「시험일정」 · 「시험 일정」) — 빈칸을 빼고 대조한다(11-30 큐넷 원기록 재생).
        if len(subject) < 2 or _bare(subject) not in _bare(request) or args.get("regex"):
            return None
        fields = listed_fields(request)
        explicit = str(args.get("for_field") or "")
        if explicit:
            fields = (
                [explicit]
                if 1 < len(explicit) <= 32
                and explicit in request
                and (not fields or explicit in fields)
                else []
            )
        field = next((f for f in fields if not _column_seen(f, subject, steps)), "")
        if not field or any(
            s["closing_read"]["subject"] == subject and s["closing_read"]["url"] == url
            for s in used
        ):
            return None
        return {"field": field, "subject": subject, "url": url}
    if (
        not previous
        or not _same_origin(previous["url"], url)
        or here.get("step") != (used[-1].get("step") if used else None)
    ):
        return None
    if _column_seen(previous["field"], previous["subject"], steps):
        return None
    marker = {key: previous[key] for key in ("field", "subject", "url")}
    if here["tool"] == "browser_find" and name in {"browser_click", "browser_open"}:
        matches = [
            t
            for t in previous.get("targets", [])
            if (name == "browser_click" and t["ref"] == args.get("ref"))
            or (
                name == "browser_open"
                and t.get("tag") == "a"
                and t["href"] == args.get("url")
                and _same_origin(url, t["href"])
            )
        ]
        if len(matches) == 1 and not any(
            s["tool"] == name and s["closing_read"]["url"] == url for s in used
        ):
            return ObservedNavigation(marker, target=matches[0])
    if (
        here["tool"] in {"browser_click", "browser_open", "browser_find"}
        and name in {"browser_extract", "browser_read"}
        and not any(
            s["tool"] == name and s["closing_read"]["subject"] == marker["subject"]
            for s in used
        )
    ):
        return marker
    return None
