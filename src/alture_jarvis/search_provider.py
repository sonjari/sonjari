"""검색 전용 전송. 호스트·도구·인자는 고정하고 업체의 응답에서는 링크 후보만 꺼낸다."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx


class ProviderRefused(Exception):
    """업체가 거절했다. `seconds` 동안 그 업체를 부르지 않는다(최대 하루)."""

    def __init__(self, seconds=86400):
        super().__init__(seconds)
        self.seconds = max(60, min(86400, int(seconds)))


def _retry_after(value):
    # 초로 준 값만 믿는다. 날짜 꼴이나 이상한 값은 하루로 본다(11-30 검토 #5: 503 + Retry-After 를 무시하고 바로 다시 불렀다).
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 86400


def ascii_host(host):
    """한글 도메인과 퓨니코드를 같은 이름으로 본다(11-30 검토 #8)."""
    host = (host or "").rstrip(".").lower()
    try:
        return host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return host


def _response(client, method, url, **options):
    deadline = time.monotonic() + 12
    with client.stream(method, url, **options) as response:
        if response.is_redirect or response.status_code in {400, 401, 402, 403, 404, 405, 410, 422, 429, 451}:
            raise ProviderRefused(86400)  # 거절 · 429 는 하루 쉰다(11-30 대표 결정)
        if response.status_code in {500, 502, 503, 504} and response.headers.get("retry-after") is not None:
            raise ProviderRefused(_retry_after(response.headers.get("retry-after")))
        response.raise_for_status()
        body = bytearray()
        received = 0
        sse = response.headers.get("content-type", "").partition(";")[0].strip() == "text/event-stream"
        for chunk in response.iter_bytes():
            received += len(chunk)
            if received > 1_000_000 or time.monotonic() >= deadline:
                raise ValueError("search_response_limit")
            body.extend(chunk)
            # 열린 연결은 응답 뒤에도 살아 있다. 완성된 사건을 받는 즉시 반환한다.
            while sse and (end := re.search(rb"\r?\n\r?\n", body)):
                event = body[:end.start()].decode("utf-8")
                del body[:end.end()]
                fields = [line[5:].lstrip(" ") for line in event.splitlines() if line.startswith("data:")]
                if fields:
                    message = json.loads("\n".join(fields))
                    if isinstance(message, dict) and message.get("id") == 1:
                        return message
        if sse:
            raise ValueError("search_response_missing")
        return json.loads(body)


def _mcp(client, provider, query, limit):
    if provider == "parallel-free":
        endpoint = "https://search.parallel.ai/mcp"
        tool = "web_search"
        args = {"objective": query, "search_queries": [query]}
    else:
        endpoint = "https://mcp.exa.ai/mcp"
        tool = "web_search_exa"
        args = {"query": query, "numResults": limit}
    message = _response(client, "POST", endpoint, headers={"Accept": "application/json, text/event-stream"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": tool, "arguments": args}})
    if message.get("id") != 1:
        raise ValueError("search_response_id")
    if message.get("error") or message.get("result", {}).get("isError"):
        raise ProviderRefused
    rows = []
    for part in message["result"]["content"]:
        if part.get("type") != "text":
            continue
        block = part["text"]
        if provider == "parallel-free":
            rows.extend(json.loads(block)["results"])
        else:
            for record in re.split(r"(?m)^(?=Title:\s)", block):
                url = re.search(r"(?m)^URL:[ \t]*(https?://\S+)", record)
                if url and record.startswith("Title:"):
                    rows.append({"url": url[1], "title": record.splitlines()[0][6:].strip()})
    return rows


def public_link(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\s\\\x00-\x1f]", value):
        return False
    try:
        parts = urlsplit(value)
        host = ascii_host(parts.hostname)
        tld = host.split(".")[-1]
        return (parts.scheme in {"http", "https"} and parts.username is None and parts.password is None
                and parts.port in {None, 80, 443} and "." in host and (tld.isalpha() or tld.startswith("xn--"))
                and not host.endswith((".localhost", ".internal", ".local", ".lan", ".corp", ".home.arpa")))
    except ValueError:
        return False


def search(provider, query, limit, key, *, tab=None, period=None, transport=None):
    if provider not in {"tavily-key", "exa-key", "brave-key"} or not isinstance(key, str) or not key.strip():
        raise ValueError("search_provider_key_required")
    with httpx.Client(timeout=6, follow_redirects=False, trust_env=False, transport=transport) as client:
        if provider == "tavily-key":
            data = _response(client, "POST", "https://api.tavily.com/search",
                             headers={"Authorization": "Bearer " + key},
                             json={"query": query, "max_results": limit, "search_depth": "basic"})
            rows = data["results"]
        elif provider == "brave-key":
            data = _response(client, "GET", "https://api.search.brave.com/res/v1/web/search",
                             headers={"X-Subscription-Token": key}, params={"q": query, "count": limit})
            rows = data.get("web", {}).get("results", [])
        elif provider == "exa-key":
            filters = {}
            if tab == "news":
                filters["category"] = "news"
            days = {"day": 1, "week": 7, "month": 30, "year": 365}.get(period)
            if days:
                filters["startPublishedDate"] = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            data = _response(client, "POST", "https://api.exa.ai/search", headers={"x-api-key": key},
                             json={"query": query, "numResults": limit, "contents": {"highlights": True}, **filters})
            rows = data["results"]
        else:
            raise ValueError("unknown_search_provider")
    found = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not public_link(row.get("url")) or row["url"] in seen:
            continue
        seen.add(row["url"])
        found.append({"rank": len(found) + 1, "title": str(row.get("title") or "")[:240], "url": row["url"]})
        summary = row.get("content" if provider == "tavily-key" else "description")
        if provider == "exa-key" and isinstance(row.get("highlights"), list):
            summary = " ".join(item for item in row["highlights"] if isinstance(item, str))
        if isinstance(summary, str) and summary.strip():
            found[-1]["검색 결과 요약"] = summary.strip()[:400]
        if len(found) == limit:
            break
    return found
