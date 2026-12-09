"""16GB급 맥 로컬 9B의 고정 도구 앞부분과 잠 깸 조건."""
from __future__ import annotations

import platform
import re
import sys
from urllib.parse import urlsplit

from .config import setting
from .tool_roster import _compact_tool_descriptions

MORE = "more_local_tools"
MORE_SCHEMA = {"type": "function", "function": {
    "name": MORE, "description": "지금 보이지 않는 도구가 필요할 때 인수나 다른 도구 호출 없이 한 번만 전체 목록을 엽니다.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}}
_CHAT = re.compile(r"(?:안녕(?:하세요)?|고마워(?:요)?|감사합니다|반가워(?:요)?|hello|hi|thanks|thank you)[!.?~ ]*", re.I)
_WEB = re.compile(
    r"웹|브라우저|사이트|인터넷|링크|https?://|찾아|알아\s*봐|조사|검색|가격|공고|뉴스|리뷰|베스트셀러|최신|"
    r"사람인|네이버|알라딘|쿠팡|잡코리아|구글|유튜브|다나와|레딧|"
    r"google\s+drive|onedrive|dropbox|"
    r"\b(?:browser|search|website|online|look\s+up|research|price|news|reviews?|bestsellers?|latest)\b", re.I,
)
_FILE_WORK = re.compile(
    r"파일|문서|워드|엑셀|한글|파워포인트|폴더|스프레드시트|마크다운|보고서|표\s*(?:로|를|형태|작성|정리|만들)|"
    r"(?:^|\s)표(?=$|[\s.,!?])|"
    r"\b(?:file|document|folder|spreadsheet|report|table|excel|word)\b|"
    r"(?<![a-z0-9])(?:pdf|docx|xlsx|pptx|csv)(?![a-z0-9])", re.I,
)
_LOCAL_FILE = re.compile(
    r"내\s*(?:문서|파일|폴더)|(?:이|해당|로컬)\s*(?:파일|폴더)|첨부|폴더|"
    r"\b[a-z]:[\\/]|~[\\/]|\.\.?[\\/]|/(?:Users|home|Volumes|tmp|private|var)/|"
    r"\b(?:my|this|local|attached)\s+(?:file|document|folder)\b", re.I,
)
_CODE = re.compile(r"코드|스크립트|터미널|저장소|컴파일|코딩|테스트|리팩터|code|git\b|script|terminal|repository|compile", re.I)
_COMMON = frozenset({"ask_user", "ask_user_choice", "memory_search", "local_list_directory"})
_PREFIXES = {
    "browser": ("browser_", "web_", "site_"),
    "files": ("local_", "hwp_", "image_look", "file_", "mac_", "spreadsheet_"),
    "code": ("local_", "sandbox_", "github_", "mcp_"),
}
_CODE_PREVIEW = frozenset({"browser_open", "browser_snapshot", "browser_read", "browser_screenshot",
                           "browser_click", "browser_type"})
_FILES_EXCLUDED = frozenset({"local_run_project_command", "local_run_shell", "local_shell"})
# 2026-12-06 PC 대조에서 전체·측정 표시 없는 표본 양쪽의 누락률이 5% 이하인 작업만 남겼다.
# 짧은 인사는 따로 검증했다. 다른 종류와 조합은 기존 목록을 쓴다.
_NARROW_KINDS = frozenset({("chat",), ("files", "code"), ("browser", "files", "code")})


def small_apple_silicon() -> bool:
    if sys.platform != "darwin" or platform.machine().casefold() not in {"arm64", "aarch64"}:
        return False
    import psutil

    return 0 < psutil.virtual_memory().total <= 16 * 1024**3


def _small_model_family(model: str) -> bool:
    tag = model.casefold()
    return bool(re.search(r"(?:ornith|qwen3[.]5)[^ \n]*(?<!\d)9b(?:\b|[_-])", tag))


def slow_page_default(config, model: str) -> bool:
    """실측이 없는 첫 판의 기준. 본체 중계·엔진 다리는 루프백이어도 따로 가른다."""
    if not _small_model_family(model) or re.search(r"[:_-]cloud\b", model, re.I):
        return False
    try:
        url = urlsplit(str(getattr(config, "ollama_base_url", "")))
        local = (
            url.scheme == "http" and url.hostname in {"127.0.0.1", "::1", "localhost"}
            and url.port == 11434 and url.path in {"", "/"}
            and not (url.username or url.query or url.fragment)
        )
    except ValueError:
        return False
    return local and small_apple_silicon()


def enabled(config, role="chat") -> bool:
    if setting("JARVIS_MAC_COMPACT_FRONT", "1") == "0" or not small_apple_silicon():
        return False
    url = urlsplit(str(getattr(config, "ollama_base_url", "")))
    if url.hostname not in {"127.0.0.1", "::1", "localhost"}:
        return False
    model_for = getattr(config, "model_for", None)
    return _small_model_family(str(model_for(role) if model_for else ""))


def kind_for(prompt: str, *, role="chat", attached=False) -> tuple[str, ...]:
    text = prompt.strip()
    if not attached and role != "code" and _CHAT.fullmatch(text):
        return ("chat",)
    local = attached or bool(_LOCAL_FILE.search(text))
    files = local or bool(_FILE_WORK.search(text))
    # 산출물만 지목한 말은 자료가 이 PC에 있다는 근거가 없다.
    browser = bool(_WEB.search(text)) or (files and not local)
    code = role == "code" or bool(_CODE.search(text))
    return tuple(kind for kind, needed in (("browser", browser), ("files", files), ("code", code)) if needed)


def tool_names(tools):
    return {str(tool["function"]["name"]) for tool in tools}


def can_narrow(kinds: tuple[str, ...]) -> bool:
    return kinds in _NARROW_KINDS


def surface(tools, kinds, keep=(), *, expanded=False):
    if expanded or not can_narrow(kinds):
        return tools
    return _candidate_surface(tools, kinds, keep)


def _candidate_surface(tools, kinds, keep=()):
    if not kinds:
        return tools
    if kinds == ("chat",) and not keep:
        return []
    names = set(keep) | _COMMON
    if "code" in kinds:
        names |= _CODE_PREVIEW
    prefixes = tuple(prefix for kind in kinds if kind != "chat" for prefix in _PREFIXES[kind])
    chosen = [tool for tool in tools if (name := tool["function"]["name"]) in names
              or (name.startswith(prefixes) and ("code" in kinds or name not in _FILES_EXCLUDED))]
    if len(chosen) == len(tools):
        return tools
    return [*_compact_tool_descriptions(chosen), MORE_SCHEMA]


def wake_gap(before: float, after: float) -> bool:
    return after - before >= 45
