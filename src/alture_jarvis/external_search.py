"""바깥 검색 동의와 전송 경계. 재개·도구 직접 호출은 검색어의 출처를 잃으면 크롬으로 간다."""
from __future__ import annotations

import inspect
import json
import os
import re
import socket
import tempfile
import threading
import time
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import search_provider
from .config import setting
from .messaging.credentials import default_store
from .secret_scrub import scrub

VERSION = 2
PROVIDERS = {
    "tavily-key": ("자기 열쇠", "Tavily"),
    "exa-key": ("자기 열쇠", "Exa"),
    "brave-key": ("자기 열쇠", "Brave"),
}
NOTICE = "선택한 업체에 검색어를 보냅니다. 업체는 접속 IP를 볼 수 있습니다. 결과 페이지는 이 PC의 크롬에서 엽니다. 연결이 막히면 크롬의 검색엔진으로 검색합니다."


request_text = ContextVar("external_search_request", default="")
private_material = ContextVar("external_search_private_material", default=None)
#: 우리가 앱에 넣어 배포하는 고정 글(생각 카드 · 스킬 안내 · 팩 안내) — 여기 나오는 낱말은 사용자 비밀일 수 없다(공개 낱말 사전).
#: ★ 2026-12-01 판 1a7a4f23: 이 글들을 비공개 대조 자료에 넣어 「Mac」 · 「인기」 · 「2026」 같은 낱말이 다 비공개로 걸렸고,
#:   바깥 검색이 켜진 뒤 검색 15번 중 엑사로 간 것이 1번뿐이었다. 대화 기록 · 프로필 · 첨부의 고유한 낱말(사내 이름)은 그대로 막는다.
public_material = ContextVar("external_search_public_material", default="")
#: 검색어를 다듬을 때 흔히 붙이는 낱말 — 누구나 쓰는 말이라 비공개 자료에 있어도 새는 것이 아니다.
_SEARCH_WORDS = frozenset("""
인기 추천 순위 비교 가격 최저가 후기 리뷰 최신 공식 사이트 홈페이지 방법 정리 목록 뉴스 소식 올해 내년 작년 이번 주 요즘 최근
무료 유료 사용법 설치 다운로드 장단점 차이 종류 순서 일정 시간 날짜 주소 위치 지도
mac macos 맥 맥북 windows 윈도우 iphone 아이폰 android 안드로이드 linux 리눅스 pc 노트북 모바일 앱
best top review price free official download install guide list vs
""".split())
_YEAR_WORD = re.compile(r"20[2-3]\d(?:년)?")


@contextmanager
def search_request(text, *, private_text=None):
    token = request_text.set(text)
    material_token = private_material.set(private_text)
    try:
        yield
    finally:
        private_material.reset(material_token)
        request_text.reset(token)


_PRIVATE_HOST = re.compile(
    r"^(?:mail|webmail|drive|docs|calendar|accounts?|login|auth|sso|id|my|mypage|member|intranet|gw|groupware|"
    r"erp|admin|console|dashboard|portal|office|outlook|teams)\.", re.I)
_PRIVATE_PATH = re.compile(
    r"/(?:my|mypage|my-page|myaccount|my-account|account|accounts|order|orders|cart|basket|inbox|mail|login|signin|"
    r"member|members|settings|profile|admin|dashboard|checkout|payment|wallet|messages?)(?:[/?#.]|$)", re.I)


def public_page(url):
    """누구나 보는 공개 페이지로 보이는가 — 그 글은 비공개 대조 자료에 넣지 않는다.

    ★ 2026-12-01 CGV(판 2ffe1e76): 모든 도구 결과를 「비공개 자료」에 더해서, 손자리가 cgv.co.kr 에서 읽은 `theaterCode`
    한 낱말 때문에 다듬은 검색어가 엑사로 못 가고 크롬으로 빠졌다. 막아야 하는 것은 메일 · 로그인 화면 · 내 파일에서 읽은 글이지
    공개 웹페이지가 아니다. 모르면(주소 없음 · 사내 주소 · 로그인 · 마이페이지 꼴) 비공개로 둔다 — 보수 쪽.
    """
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return False
    host = (parts.hostname or "").casefold()
    if parts.scheme not in {"http", "https"} or "." not in host or host.endswith((".local", ".internal", ".lan", ".corp")):
        return False
    if host == "localhost" or re.fullmatch(r"[\d.]+|\[?[0-9a-f:]+\]?", host):
        return False
    if parts.username or parts.password or _PRIVATE_HOST.match(host) or _PRIVATE_PATH.search(parts.path or "/"):
        return False
    return True


def extend_private_material(*parts):
    """모델이 새로 읽은 글을 이 판의 대조 자료에만 더한다. 누락되거나 너무 크면 크롬으로 간다."""
    previous = private_material.get()
    if previous is None or not request_text.get():
        return
    if any(not isinstance(part, str) for part in parts) or len(previous) + sum(map(len, parts)) > 1_000_000:
        private_material.set(None)
        return
    private_material.set("\n".join((previous, *parts)))


_PRIVATE_SHAPE = re.compile(
    r"[@/\\~]|(?<![a-z])[a-z]:(?=\S)|[.。]\w"  # 메일·경로·도메인·IPv4·파일
    r"|(?a:\b(?:localhost|intranet)\b)|(?<!\S)site:"
    r"|[a-z]\d{3}[a-z]\d{5}|\d{2,3}\s*[가-힣]\s*\d{4}"  # 여권·차량
    r"|[가-힣\d]+(?:로|길|동|리)[\s,(]*(?:산\s*)?\d"
    r"|[가-힣\d]+가[\s,(]*(?:산\s*)?(?!\d{1,4}[년월일회차](?!\w))\d"
    r"|[\[({]\s*(?:at|dot|골뱅이|닷)\s*[\])}]|\bat\b.+\bdot\b", re.I,
)
_NUMBER_RUN = re.compile(r"\d(?:[^\w]*\d)*")
_YEAR_RANGE = re.compile(r"(?:19|20)\d\d-(?:19|20)\d\d")
_YEAR_CONTEXT = re.compile(r"연도|학년도|수능|시험|일정|기간|통계|계절|시즌|\b(?:years?|exam|schedule|season)\b", re.I)
_IDENTIFIER_CONTEXT = re.compile(r"계좌|계정|인증|연락처|전화|여권|주민|카드|비번|비밀번호|\b(?:account|passport|phone|otp|pin)\b", re.I)
# 모델 표기가 붙은 독립된 짧은 품번만 예외로 한다. 전화·계좌의 일부나 여권은 예외가 아니다.
_PRODUCT_MODEL = re.compile(
    r"(?<!\w)(?:모델(?:명)?|(?i:model))\s+(?=[A-Z0-9-]*\d)([A-Z][A-Z0-9-]{1,15})(?![\w-])"
)
# 서비스/환경과 설비 역할이 결합된 점 없는 호스트. 일반 제품명과 영문 약어는 허용한다.
_INTERNAL_NAME = re.compile(
    r"(?<![a-z0-9])(?:(?:corp|internal)[-_][a-z0-9_-]+"
    r"|(?:qa|dev|prod|staging|build|test)[-_](?:[a-z0-9]+[-_])*"
    r"(?:lab|box|server|host|db|nas|vpn|node|srv)(?:[-_]?\d+)?"
    r"|(?:db|vpn|nas|srv|git)[-_](?:prod|prd|dev|qa|corp|internal)(?:[-_]?[0-9]+)?"
    r"|(?:build|dev|qa|ci)(?:box|server|host)\d*)(?![a-z0-9])", re.I,
)
_CREDENTIAL_VALUE = re.compile(
    r"(?<![a-z0-9])(?:비밀번호|비번|인증값|인증코드|인증번호|토큰|api[ _-]?key|password|secret|token|otp|pin)\s+"
    r"(?=[a-z0-9_-]*\d)[a-z0-9_-]{4,}(?![a-z0-9_-])", re.I,
)
_ENGLISH_ADDRESS = re.compile(
    r"\b\d{1,6}\s+(?:[a-z][a-z'-]*\s+){1,4}(?:street|avenue|road|lane|drive|boulevard|st|ave|rd|ln|dr|blvd)\b", re.I,
)
_PARTICLE = re.compile(r"(?<=[가-힣a-z0-9])(?:에서|으로|에게|은|는|이|가|을|를|의|에|와|과|로)(?:도|만)?$")
_COUNT_UNIT = re.compile(r"(\d{1,4})[년월일회차]")


def _request_terms(text):
    terms = set()
    for raw in re.split(r"[\s,·「」『』()]+", unicodedata.normalize("NFKC", text).casefold()):
        word = raw.strip("()[]「」『』‘’“”\"',!?")
        if re.fullmatch(r"[\w-]+", word):
            stem = _PARTICLE.sub("", word)
            terms.update((word, stem))
            if unit := _COUNT_UNIT.fullmatch(stem):
                terms.add(unit[1])
    return terms


def _public_query(query, user_text, private_text=None, public_text=""):
    if not isinstance(private_text, str) or not isinstance(query, str) or not query.strip() or len(query) > 140:
        return False
    text = unicodedata.normalize("NFKC", query)
    # 한 줄 일반 검색에 쓰는 문장부호만 허용한다. IPv6의 콜론과 경로·주소 구분자도 여기서 걸린다.
    if len(text) > 140 or not re.fullmatch(r"[\w ()'\",?!-]+", text) or _PRIVATE_SHAPE.search(text):
        return False
    if _INTERNAL_NAME.search(text) or _ENGLISH_ADDRESS.search(text) or _CREDENTIAL_VALUE.search(text):
        return False
    source_text = unicodedata.normalize("NFKC", user_text)
    ambiguous_id = _IDENTIFIER_CONTEXT.search(text) or _IDENTIFIER_CONTEXT.search(source_text)
    supplied_models = {m[1] for m in _PRODUCT_MODEL.finditer(source_text)} if not ambiguous_id else set()
    model_matches = [m for m in _PRODUCT_MODEL.finditer(text) if m[1] in supplied_models]
    # 예외 숫자열이 더 긴 식별번호 일부면 전체를 검사한다.
    for run in _NUMBER_RUN.finditer(text):
        number = run[0]
        if len(re.sub(r"\D", "", number)) <= 6 and not re.search(r"\d{5}", number):
            continue
        if ambiguous_id:
            return False
        if _YEAR_RANGE.fullmatch(number) and (_YEAR_CONTEXT.search(text) or _YEAR_CONTEXT.search(source_text)):
            continue
        if number.isdecimal() and len(number) <= 6 and any(
            m.start(1) <= run.start() and run.end() <= m.end(1) for m in model_matches
        ):
            continue
        return False
    host = socket.gethostname().partition(".")[0].casefold()
    if host and re.search(r"(?<![a-z0-9])" + re.escape(host) + r"(?![a-z0-9])", text.casefold()):
        return False
    words = re.findall(r"[\w-]+", text.casefold())
    if not words:
        return False
    source = _request_terms(user_text)
    # 공개 낱말: 우리 고정 글 · 검색 다듬기 낱말 · 연도 — 비공개 자료에 있어도 막지 않는다(위 `public_material` 머리말).
    source = source | _request_terms(public_text or "") | _SEARCH_WORDS
    private = unicodedata.normalize("NFKC", private_text).casefold()
    for word in words:
        if _YEAR_WORD.fullmatch(word):
            continue
        # 영문 이름 뒤의 한국어 조사, 하이픈으로 붙인 비공개 낱말도 대조한다.
        stem = _PARTICLE.sub("", word)
        if word in source or stem in source:
            continue
        # 구분자나 한국어를 붙여 다시 쓴 경우에도 자료에서 읽은 영문 낱말을 놓치지 않는다.
        parts = re.split(r"[-_]+|(?<=[a-z])(?=[가-힣])|(?<=[가-힣])(?=[a-z])", word)
        for term in [word, *parts]:
            stem = _PARTICLE.sub("", term)
            if term and term not in source and stem not in source and (term in private or stem in private):
                return False
    return True


_ENGINE_NAMES = {"네이버": "naver", "구글": "google", "빙": "bing"}
_ENGINE = r"(?<!\w)(naver|google|bing|네이버|구글|빙)"
_ENGINE_MENTION = re.compile(
    _ENGINE + r"(?=(?:에서|으로|로)(?:도|만|는)?(?!\w)|\s*검색(?!\w))"
    r"|\b(?:use|search(?:\s+(?:on|via|with))?)\s+" + _ENGINE + r"(?!\w)", re.I,
)


def requested_engine(user_text, preferred):
    """여럿을 직접 적었으면 그 안에서만 모델의 선호를 따른다."""
    names = (left or right for left, right in _ENGINE_MENTION.findall(user_text.lower()))
    engines = [_ENGINE_NAMES.get(name, name) for name in names]
    if not engines:
        return None
    return preferred if preferred in engines else engines[0]


def private_query(query, known):
    """등록값 또는 토큰 꼴이면 어느 검색창에도 보내지 않는다."""
    if not isinstance(query, str):
        return "invalid_query"
    normalized = unicodedata.normalize("NFKC", query)
    for value in {query, normalized}:
        if known is not None and known.hide(" " + value)[1]:
            return "known_secret"
    if scrub(normalized)["secrets"] or any(
        re.search("[a-zA-Z]", token) and (len(token) >= 32 or re.search("[0-9]", token))
        for token in re.findall(r"[a-zA-Z0-9_-]{24,}", normalized)
    ):
        return "suspected_token"
    return ""


class SearchSecretError(ValueError):
    def __init__(self):
        super().__init__("search_query_has_secret — 비밀 값이 의심되어 검색을 중단했습니다.")


def _managed():
    # 관리자가 서비스 환경에 둔다. 화면의 개인 동의로 덮어쓸 수 없다.
    return setting("JARVIS_EXTERNAL_SEARCH_POLICY", "personal").lower() != "personal"


class ExternalSearch:
    def __init__(self, data_dir, known, *, credentials=None, send=search_provider.search,
                 clock=time.time, managed=_managed):
        self.path = Path(data_dir) / "external_search.json"
        self.known = known
        self.credentials = credentials if credentials is not None else default_store()
        self.send = send
        self.clock = clock
        self.managed = managed
        self.lock = threading.RLock()
        self.blocked = {}

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or not isinstance(data.get("cooldowns", {}), dict):
            raise ValueError("invalid_search_settings")
        if "provider" in data and not self._consented(data):
            reset = {"cooldowns": data.get("cooldowns", {})}
            if data.get("consent_version") == 1:
                try:
                    self._save(reset)
                except OSError:
                    pass
            return reset
        return data

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        out = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8")
        temp = Path(out.name)
        try:
            with out:
                json.dump(data, out)
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def _consented(data):
        return (data.get("provider") in PROVIDERS and type(data.get("consent_version")) is int
                and data["consent_version"] == VERSION and type(data.get("consented_at")) in (float, int)
                and data["consented_at"] > 0)

    def _cooldown(self, data, provider):
        vendor = PROVIDERS[provider][1]
        return max(self.blocked.get(vendor, 0), float(data.get("cooldowns", {}).get(vendor, 0)))

    def _key(self, provider):
        key = self.credentials.read("Sonjari/search/" + provider) if provider.endswith("-key") else ""
        if key:
            self.known.learn(key, "SEARCH_API_KEY")
        return key

    def check_secrets(self, query):
        """선택 해제한 업체의 저장 키도 재시작 첫 검색부터 보호한다."""
        with self.lock:
            if not isinstance(query, str):
                raise ValueError("query_required")
            normalized = unicodedata.normalize("NFKC", query)
            for provider in PROVIDERS:
                if provider.endswith("-key"):
                    try:
                        key = self._key(provider)
                    except Exception:
                        raise ValueError("search_credentials_unavailable — 저장 키를 확인할 수 없습니다.") from None
                    if key and (key in query or key in normalized):
                        raise SearchSecretError()
            if private_query(query, self.known):
                raise SearchSecretError()

    def status(self):
        with self.lock:
            hidden = self.managed()
            state = "off"
            data = {}
            provider = None
            until = 0
            if not hidden:
                try:
                    data = self._read()
                    provider = data.get("provider")
                    if self._consented(data):
                        until = self._cooldown(data, provider)
                        state = "cooldown" if until > self.clock() else "ready"
                        if provider.endswith("-key") and not self._key(provider):
                            state = "needs_setup"
                except Exception:
                    state = "needs_setup"
            return {"state": state, "hidden": hidden, "provider": provider, "notice": NOTICE,
                    "version": VERSION, "consented_at": data.get("consented_at"),
                    "consent_version": data.get("consent_version"), "blocked_until": until or None,
                    "recommended_provider": None if hidden else "tavily-key",
                    "providers": [] if hidden else [
                        {"id": p, "group": group, "name": name} for p, (group, name) in PROVIDERS.items()]}

    def configure(self, body):
        with self.lock:
            data = self._read()
            if body.get("enabled") is False:
                self._save({"cooldowns": data.get("cooldowns", {})})
                return self.status()
            if self.managed():
                raise PermissionError("managed_search_disabled")
            provider = body.get("provider")
            if (body.get("enabled") is not True or body.get("consent") is not True
                    or type(body.get("version")) is not int or body["version"] != VERSION
                    or not isinstance(provider, str) or provider not in PROVIDERS):
                raise ValueError("search_consent_required")
            if "key" in body:
                key = body["key"]
                if not provider.endswith("-key") or not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key):
                    raise ValueError("invalid_search_key")
                self.credentials.write("Sonjari/search/" + provider, key)
            self._save({"provider": provider, "consent_version": VERSION, "consented_at": self.clock(),
                        "cooldowns": data.get("cooldowns", {})})
            return self.status()

    def lookup(self, arguments, *, user_text="", private_text=None, public_text=""):
        """(업체, 후보, 경로). 후보가 없으면 기존 크롬 검색이 맡는다."""
        with self.lock:
            query = arguments.get("query")
            self.check_secrets(query)
            provider = None
            try:
                if self.managed():
                    return None, [], "chrome"
                data = self._read()
                provider = data.get("provider")
                if not self._consented(data):
                    return None, [], "chrome"
                if (not user_text.strip() or not _public_query(query, user_text, private_text, public_text)
                        or requested_engine(user_text, arguments.get("engine"))):
                    return None, [], "chrome_private_or_scoped"
                if self._cooldown(data, provider) > self.clock():
                    return provider, [], "chrome_blocked"
                key = self._key(provider)
                if provider.endswith("-key") and not key:
                    return provider, [], "chrome_needs_key"
                if key and key in query:
                    raise SearchSecretError()
                limit = max(1, min(int(arguments.get("limit") or 12), 20))
                scope = {}
                if provider == "exa-key" and arguments.get("tab") == "news":
                    scope["tab"] = "news"
                if provider == "exa-key" and arguments.get("period") in ("day", "week", "month", "year"):
                    scope["period"] = arguments["period"]
                # 기존 4인자 전송기도 공개 검색을 받는다. 실제 호출 실패는 재전송하지 않는다.
                if scope and self.send is not search_provider.search:
                    try:
                        inspect.signature(self.send).bind(provider, query, limit, key, **scope)
                    except (TypeError, ValueError):
                        scope = {}
                rows = self.send(provider, query, limit, key, **scope)
                return provider, rows, "external" if rows else "chrome_empty"
            except SearchSecretError:
                raise
            except search_provider.ProviderRefused as refused:
                vendor = PROVIDERS[provider][1]
                until = self.clock() + refused.seconds
                self.blocked[vendor] = until
                data.setdefault("cooldowns", {})[vendor] = until
                try:
                    self._save(data)
                except OSError:
                    # 이번 실행에서는 계속 차단한다. 저장이 안 되면 다시 켠 뒤 첫 호출에서 한 번 더 거절받고 그때부터 쉰다
                    #   (11-30 검토 #6 — 디스크에 못 쓰는 상태에서 더 할 수 있는 것이 없어 이 정도로 둔다).
                    pass
                return provider, [], "chrome_blocked"
            except Exception:
                return provider, [], "chrome_unavailable"
