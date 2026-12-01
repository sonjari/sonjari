"""검색엔진이 연산자를 무시해도, 실제로 관측한 후보와 도착지에는 같은 조건을 건다."""
from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from .search_provider import ascii_host, public_link

_SITE = re.compile(r"(?<!\S)site:\s*(\S+)", re.I)
_LOGIN_PATH = re.compile(r"(?:^|/)(?:log-?in|sign-?in|signin|auth|sso|member/login|account/login)(?:/|$|\.)", re.I)
_LOGIN_TITLE = re.compile(r"^\s*(?:log ?in|sign ?in|로그인)|(?:^|\W)(?:log ?in|sign ?in|로그인)\s*(?:[-|·:]|$)", re.I)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


@dataclass(frozen=True)
class SearchScope:
    domain: str
    terms: str

    @classmethod
    def parse(cls, query):
        hosts = {ascii_host(s) for s in _SITE.findall(query)}
        if not hosts:
            return None
        host = next(iter(hosts))
        if (len(hosts) != 1 or not re.fullmatch(r"[\w-]+(?:\.[\w-]+)+", host)
                or not public_link("https://" + host)):
            raise ValueError("invalid_search_domain")
        return cls(host, _SITE.sub("", query).strip())

    @classmethod
    def for_url(cls, url):
        """주소 하나의 사이트를 조건으로 삼는다 — 바깥 검색 결과의 도착지 검사용."""
        host = ascii_host(urlsplit(url).hostname)
        return cls(host[4:] if host.startswith("www.") else host, "")

    def accepts(self, url, title=""):
        if not public_link(url):
            return False
        parts = urlsplit(url)
        host = ascii_host(parts.hostname)
        if host != self.domain and not host.endswith("." + self.domain):
            return False
        wanted = set(_YEAR.findall(self.terms))
        # 제목과 주소 각각에 명시된 다른 연도는 제목만 맞아도 받아들이면 안 된다.
        date_filters = [v for k, v in parse_qsl(parts.query) if re.search(r"year|date|연도|년도", k, re.I)]
        for field in (title, unquote(parts.path), *date_filters):
            years = set(_YEAR.findall(field))
            if wanted and years and years.isdisjoint(wanted):
                return False
        return True

    def ranked(self, rows):
        terms = set(self.terms.lower().split())
        def score(row):
            text = " ".join(str(row.get(key, "")) for key in ("title", "text", "snippet", "nearby", "url")).lower()
            return sum(term in text for term in terms)
        valid = [r for r in rows if self.accepts(r.get("url"), r.get("title") or r.get("text") or "")]
        return sorted(valid, key=score, reverse=True)

    def landed(self, observed, actual, title):
        def deep(url):
            parts = urlsplit(url)
            home = re.fullmatch(r"(?:index|main|home)(?:\.[a-z0-9]+)?", parts.path.strip("/"), re.I)
            filters = [k for k, _ in parse_qsl(parts.query) if not k.lower().startswith("utm_")]
            return bool((parts.path.strip("/") and not home) or filters or parts.fragment)
        def login(url, page_title=""):
            # 상세 주소를 열었는데 로그인 화면에 닿으면 읽은 자료가 아니다(11-30 검토 #7).
            return bool(_LOGIN_PATH.search(urlsplit(url).path) or _LOGIN_TITLE.search(page_title or ""))
        if login(actual, title) and not login(observed):
            return False
        return self.accepts(actual, title) and (not deep(observed) or deep(actual))
