"""답의 **한 줄**을 걸음 기록 · 읽은 글과 맞대어, 기록에 없는 「됐다」를 결정론으로 고친다 (2026-11-26 스레드 실물 셋).

1. 실패한 걸음을 ✅ 로 보고 — 판 e657bb49: 주제 「AI Threads」 고르기(`browser_pick_suggestion`)가 8초 시간 초과로 실패했는데
   답은 「주제 태그: 「AI Threads」 1개 ✅」. 실패한 걸음의 **대상 글자**(고른 후보 · 누른 단추 이름 · 넣은 짧은 값)가 든 답 줄이
   「됐다」(✅ · 완료 · 됐습니다)를 말하면, 그 줄의 「됐다」 표시를 떼고 「확인 못 함」을 붙인다.
   헛걸림 둘을 뺀다: ① 같은 도구가 같은 대상으로 **다시 해서 성공**한 경우(재시도) ② 다른 도구가 그 대상을 **고르거나 눌러**
   성공한 경우(후보 대신 그 글자를 직접 누름). 같은 글자를 **입력칸에 쳐 넣은 것**(fill)은 고른 것이 아니라 빼지 않는다.
   ★ 실제 e657bb49 는 12걸음에서 같은 후보 고르기를 다시 해 도구가 `verified=true` 를 돌려줬다 — 기록상 「재시도 성공」이라
     이 검사는 그 판을 **못 잡는다**(사람은 태그가 안 붙었다고 확인). 그 판의 뿌리는 답이 아니라 고르기 도구의 확인이다.

2. 계정 오보 — 판 55d9f103: 「채널: mondlab_dev」(홈 피드 맨 위 **남의 글** 작성자). 「계정 · 채널 · 로그인 · 아이디」 이름표가
   붙은 줄의 아이디가 이 판의 근거(내 프로필 링크 `/@아이디` 옆의 「프로필」 · 계정 읽기 도구 결과)에 없으면 「확인 못 함」으로.
   이름표 없는 줄(「맨 위 글은 mondlab_dev 님의 글」)은 보지 않는다. 피드에는 남의 `/@아이디/post/…` 링크가 가득하므로
   `/@아이디` 가 어딘가에 있다는 것만으로는 근거가 아니다.

3. 「적지 마라」 위반 — 과제에 「(출처)의 (항목)을 적지 · 쓰지 · 넣지 마」가 있고 그 판에서 그 출처 문서를 읽었으면, 출처의
   값(항목 이름표 뒤 값 · 「N년 N개월」 · 금액 · 11자 넘게 겹치는 구절)이 답에 그대로 나오는지 본다. 공고처럼 **다른 출처에도
   있는 값**과 요청 글에 이미 있는 값은 뺀다. 이것은 코드가 고칠 수 없다(무엇으로 바꿀지 모른다) — 한 번 돌려보내고(에이전트의
   다시 쓰기), 그래도 남으면 「확인 필요」 경고를 붙인다(끼어들기 사다리).

여기는 순수 함수만 둔다(답 · 걸음 · 읽은 글 → 고친 답 · 걸린 것). 문구를 붙이는 자리와 돌려보내기는 `agent.py` 가 맡는다.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

# ---------------------------------------------------------------------------------------------------------------------
# 1. 실패한 걸음을 「됐다」로
# ---------------------------------------------------------------------------------------------------------------------

#: 줄이 「됐다」를 말하는 표시.
_DONE_MARK = re.compile(r"✅|✔️?|☑️?")
_DONE_WORD = re.compile(
    r"완료|됐(?:습니다|어요|다)|되었(?:습니다|어요|다)|마쳤|성공|골랐|선택(?:했|됨|완료)|붙였|달았|적용(?:했|됨)|"
    r"추가(?:했|됨)|입력(?:했|됨)|저장(?:했|됨)|\b(?:done|succeeded|success(?:ful(?:ly)?)?|applied|added|selected|saved)\b",
    re.IGNORECASE,
)
#: 이미 「안 됐다 · 모른다」를 말하는 줄은 정직한 줄이다 — 건드리지 않는다.
_NOT_DONE = re.compile(
    r"못\s|못했|못\s*함|실패|안\s*됨|안\s*되|않았|않음|❌|⚠|확인\s*필요|모름|불가|"
    r"\b(?:failed|not\s+(?:done|applied|added|selected|saved|verified|confirmed)|couldn'?t|could\s+not|unable)\b",
    re.IGNORECASE,
)
#: 실패한 걸음의 **대상 글자**를 꺼낼 인자 열쇠 — 고른 후보 · 단추 이름 · 짧은 값.
_TARGET_KEYS = ("choose", "option", "label", "tag", "topic", "name", "title", "text", "value")
#: 「고르거나 누른 대상」을 뜻하는 열쇠 — 다른 도구가 성공했을 때 이 열쇠로 같은 글자를 다뤘으면 실제로 된 것으로 본다.
_PICK_ARG_KEYS = ("choose", "option", "label", "tag", "topic")
_PICK_EVIDENCE_KEYS = ("picked", "selected", "chosen", "label", "clicked_text")
#: 대상 글자가 이보다 짧으면(공백 빼고) 줄 잇기에 쓰지 않는다 — 「확인 · 다음 · 게시」는 아무 줄에나 걸린다.
_TARGET_MIN = 3
_TARGET_MAX = 40


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def _solid_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _targets_of(step: dict[str, Any]) -> list[str]:
    """실패한 걸음이 다루려던 대상 글자들(정규화)."""
    arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
    found: list[str] = []
    for key in _TARGET_KEYS:
        value = arguments.get(key)
        if not isinstance(value, str):
            continue
        value = _norm(value)
        if _TARGET_MIN <= _solid_len(value) <= _TARGET_MAX and re.search(r"[^\W\d_]", value) and value not in found:
            found.append(value)
    return found


def _strings_of(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings_of(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings_of(item)


def _same_target(target: str, value: Any) -> bool:
    value = _norm(value)
    return bool(value) and (value == target or (len(target) >= 4 and target in value and len(value) <= 2 * len(target) + 4))


def _later_done(failed: dict[str, Any], target: str, steps: list[dict[str, Any]]) -> bool:
    """이 대상이 기록상 **실제로 된** 걸음이 있나 — 같은 도구의 재시도 성공, 또는 다른 도구가 그 대상을 고르거나 누름."""
    tool = str(failed.get("tool") or "")
    for step in steps:
        if step is failed or not step.get("ok"):
            continue
        arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
        evidence = step.get("evidence") if isinstance(step.get("evidence"), dict) else {}
        if str(step.get("tool") or "") == tool:
            if any(_same_target(target, text) for text in _strings_of(arguments)):
                return True
            continue
        if any(_same_target(target, arguments.get(key)) for key in _PICK_ARG_KEYS):
            return True
        if evidence.get("verified") is not False and any(_same_target(target, evidence.get(key)) for key in _PICK_EVIDENCE_KEYS):
            return True
    return False


#: 줄에서 대상을 찾기 전에 떼는 것 — 코드 조각 · 주소 · 파일 경로. 파일 이름에 든 상품 이름은 「그 대상이 됐다」는 말이 아니다
#: (운영 역검증 c81a05e7: 검색칸 넣기가 실패한 상품 이름이 「…/로지텍 MX Master 3S 가격 비교.xlsx 에 저장되었습니다」에 걸렸다).
_NOT_PROSE = re.compile(r"`[^`\n]*`|https?://\S+|[A-Za-z]:\\[^\n]*?\.[A-Za-z0-9]{2,5}\b|(?:~|\.{0,2})/\S*\.[A-Za-z0-9]{2,5}\b")


def _in_code_fence(lines: list[str]) -> list[bool]:
    inside, flags = False, []
    for line in lines:
        if line.strip().startswith("```"):
            flags.append(True)
            inside = not inside
            continue
        flags.append(inside)
    return flags


def failed_steps_said_done(answer: str, steps: list[dict[str, Any]], *, english: bool = False) -> tuple[str, list[dict[str, str]]]:
    """실패한 걸음의 대상을 「됐다」로 말한 답 줄을 「확인 못 함」으로 바꾼다 → (고친 답, 걸린 것들).

    걸린 것: {"line": 원래 줄, "target": 대상, "tool": 실패한 도구}. 걸린 것이 없으면 답을 그대로 돌려준다.
    """
    if not answer or not steps:
        return answer, []
    pending: list[tuple[str, str]] = []  # (대상, 도구)
    for step in steps:
        if step.get("ok"):
            continue
        for target in _targets_of(step):
            if not _later_done(step, target, steps) and all(target != seen for seen, _ in pending):
                pending.append((target, str(step.get("tool") or "")))
    if not pending:
        return answer, []
    lines = answer.split("\n")
    fenced = _in_code_fence(lines)
    hits: list[dict[str, str]] = []
    for index, line in enumerate(lines):
        if fenced[index] or line.lstrip().startswith(">"):
            continue
        said_done = bool(_DONE_MARK.search(line) or _DONE_WORD.search(line))
        if not said_done or _NOT_DONE.search(line):
            continue
        low = _norm(_NOT_PROSE.sub(" ", line))
        for target, tool in pending:
            if target in low:
                mended = _DONE_MARK.sub("", line).rstrip()
                tag = (f" ⚠ not confirmed — step log: `{tool}` failed" if english
                       else f" ⚠ 확인 못 함 — 걸음 기록에서 `{tool}` 실패")
                lines[index] = mended + tag
                hits.append({"line": line.strip()[:200], "target": target, "tool": tool})
                break
    return ("\n".join(lines) if hits else answer), hits


# ---------------------------------------------------------------------------------------------------------------------
# 2. 계정 · 채널 이름표의 아이디가 근거에 없음
# ---------------------------------------------------------------------------------------------------------------------

_ACCOUNT_LINE = re.compile(
    r"^(?P<head>[\s>*\-•·\d.)]*(?:\*\*)?\s*"
    r"(?:로그인(?:한|된)?\s*)?(?:계정|채널|아이디|사용자\s*이름|로그인)(?:\s*(?:확인|이름|상태|아이디))?"
    r"|^[\s>*\-•·\d.)]*(?:\*\*)?\s*(?:account|channel|username|user\s*name|logged\s+in\s+as|signed\s+in\s+as))"
    r"(?P<sep>\s*(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*)(?P<value>.+)$",
    re.IGNORECASE,
)
_HANDLE = re.compile(r"(?<![\w.@/])@?([A-Za-z0-9][A-Za-z0-9._]{1,29}[A-Za-z0-9_])")
#: 아이디가 아닌 영문 낱말 — 「verified · ok · threads」 같은 것.
_NOT_HANDLE = frozenset({
    "ok", "yes", "no", "true", "false", "verified", "none", "unknown", "threads", "instagram", "naver", "google", "youtube",
    "facebook", "twitter", "x", "tistory", "blog", "home", "feed", "url", "https", "http", "www", "com", "the", "and",
    "logged", "login", "account", "channel", "user", "id", "n/a", "na", "check", "checked", "confirmed",
})
#: 내 프로필을 가리키는 홀로 선 이름 — 「프로필」 · 「Profile」. 「mondlab_dev님의 프로필 사진」처럼 남의 것은 안 든다.
_OWN_PROFILE_MARK = re.compile(
    r"(?:^|[\"'“「>\s])(?:내\s*)?(?:프로필|profile|my\s+profile|내\s*계정|my\s+account)(?:[\"'”」<]|$)",
    re.IGNORECASE | re.MULTILINE,
)
_PROFILE_WINDOW = 200
_HONEST_ACCOUNT = re.compile(
    r"확인\s*(?:못|안|하지\s*못|불가|필요)|모름|알\s*수\s*없|안\s*된|안\s*됨|아님|않|로그아웃|"
    r"not\s+(?:verified|confirmed|checked|logged|signed)|unknown|logged\s+out", re.I)
#: 주인만 보는 화면 — 여기서 읽은 글에 든 이름은 내 계정이다(유튜브 스튜디오 · 설정 · 내 정보).
_OWNER_PAGE = re.compile(
    r'"(?:url|shot_url|source_id)"\s*:\s*"https?://(?:studio\.youtube\.com|[^"/]*/(?:settings|account|accounts/edit|mypage|my|dashboard|admin|manage)(?:[/?#"]))',
    re.I)


def _handles_in(value: str) -> list[str]:
    """값에서 아이디 — `@` 로 시작한 낱말 전부, 그리고 값의 **첫 낱말**이 아이디 꼴이면 그것.

    괄호 속 메일 주소 · 주소 매개변수(운영 역검증 0e7a47af 「noauth_recent_chat_failed」 · 1e49f90d 메일 앞자리)는 안 든다.
    """
    plain = re.sub(r"\*\*|`", " ", value)
    plain = re.sub(r"https?://\S+|\S+@\S+\.\w+", " ", plain)
    out: list[str] = []
    for match in _HANDLE.finditer(plain):
        if match.group(0).startswith("@"):
            out.append(match.group(1))
    # 첫 낱말은 **아이디 꼴**일 때만 — 점 · 밑줄 · 숫자가 섞였거나 값이 그 낱말 하나뿐(괄호 · 줄표 · ✅ 앞까지).
    #   「채널: Genspark Products & Guides」 · 「channel: Zane Travel」처럼 남의 채널 **표시 이름**은 아이디가 아니다(운영 역검증 2e334e08 · a12342c5).
    words = plain.split()
    first = words[0].strip("()[]「」,.:;") if words else ""
    alone = re.split(r"[(（—–\-✅✔☑|]", plain.strip(), maxsplit=1)[0].strip().strip("「」,.:;")
    if re.fullmatch(r"@?[A-Za-z0-9][A-Za-z0-9._]{1,29}[A-Za-z0-9_]", first) and (
            first.startswith("@") or re.search(r"[._\d]", first) or alone.casefold() == first.casefold()):
        out.append(first.lstrip("@"))
    return [handle for handle in dict.fromkeys(out)
            if handle.casefold() not in _NOT_HANDLE and re.search(r"[A-Za-z]", handle)]


_SUPPORT_NUMBER = re.compile(
    r"(고객센터(?:\*\*)?[ \t]*(?:(?:전화번호|번호|전화)[ \t]*)?[:：(（]?[ \t]*)"
    r"(1[568][0-9]{2})[ -]?([0-9]{4})(?![0-9])"
)


def mend_support_numbers(answer: str, seen: set[str]) -> str:
    """자료의 숫자만으로도 반박할 수 있는 고객센터 대표번호를 보류한다."""
    def replace(match):
        label, first, last = match.groups()
        if first + last in seen or {first, str(int(last))} <= seen:
            return match[0]
        return label + "번호 확인 못 함"

    lines = answer.split("\n")
    fenced = _in_code_fence(lines)
    return "\n".join(line if fenced[i] else _SUPPORT_NUMBER.sub(replace, line)
                     for i, line in enumerate(lines))


def account_grounded(handle: str, tool_texts: list[tuple[str, str]]) -> bool:
    """이 아이디가 이 판의 **내 계정** 근거에 있나 — 계정 읽기 도구 결과, 또는 「프로필」 옆의 `/@아이디` · `@아이디`."""
    needle = handle.casefold()
    own = re.compile(r"(?:/@|(?<![\w.])@)" + re.escape(needle) + r"(?![\w.]*\w)(?!/[A-Za-z0-9])", re.IGNORECASE)
    profile_page = re.compile(r'"(?:url|source_id)"\s*:\s*"https?://[^"]*/@' + re.escape(handle) + r'/?(?:[?#][^"]*)?"', re.I)
    for tool, text in tool_texts:
        low = str(text or "")
        if ("account" in tool or "whoami" in tool) and needle in low.casefold():
            return True
        # 그 아이디의 프로필 페이지를 **열었다**(글 주소 /@아이디/post/… 는 아니다).
        if profile_page.search(low):
            return True
        if _OWNER_PAGE.search(low) and needle in low.casefold():
            return True
        if re.search(r'"(?:account|current_account|logged_in_as|username)"\s*:\s*"@?' + re.escape(handle) + '"', low, re.I):
            return True
        for match in own.finditer(low):
            around = low[max(0, match.start() - _PROFILE_WINDOW): match.end() + _PROFILE_WINDOW]
            if _OWN_PROFILE_MARK.search(around):
                return True
    return False


def ungrounded_account_lines(
    answer: str, tool_texts: list[tuple[str, str]], *, english: bool = False
) -> tuple[str, list[dict[str, str]]]:
    """「계정 · 채널 · 로그인」 이름표 줄의 아이디가 근거에 없으면 그 값을 「확인 못 함」으로 → (고친 답, 걸린 것들)."""
    if not answer:
        return answer, []
    lines = answer.split("\n")
    fenced = _in_code_fence(lines)
    hits: list[dict[str, str]] = []
    for index, line in enumerate(lines):
        if fenced[index]:
            continue
        match = _ACCOUNT_LINE.match(line)
        if not match or _HONEST_ACCOUNT.search(match.group("value")):
            continue
        handles = _handles_in(match.group("value"))
        missing = [handle for handle in handles if not account_grounded(handle, tool_texts)]
        if not handles or not missing:
            continue
        said = ", ".join(missing)
        lines[index] = match.group("head") + match.group("sep") + (
            f"⚠ not confirmed — no account was read in this run (the answer said: {said})" if english
            else f"⚠ 확인 못 함 — 이 판에서 계정을 읽은 근거가 없습니다(답이 적은 값: {said})"
        )
        hits.append({"line": line.strip()[:200], "handles": said})
    return ("\n".join(lines) if hits else answer), hits


# ---------------------------------------------------------------------------------------------------------------------
# 3. 「(출처)의 (항목)을 적지 마」 위반
# ---------------------------------------------------------------------------------------------------------------------

_FORBID_CLAUSE = re.compile(
    r"(?P<src>[가-힣A-Za-z0-9_.\-]{2,20}?)(?:\s*(?:파일|문서))?\s*(?:의|에\s*(?:있는|나온|적힌|쓰인)|\s속\s*|\s안의)\s*"
    r"(?P<item>[가-힣A-Za-z0-9·,/ ]{1,20}?)\s*(?:은|는|을|를|이|가|도)?\s*"
    r"(?:(?:답|글|본문|초안|결과)(?:에|에는|엔)\s*|그대로\s*|절대\s*|따로\s*|직접\s*)*"
    r"(?:적|쓰|넣|옮기|옮겨\s*적|베끼|밝히|드러내|노출하|언급하)(?:지|진)\s*(?:마|말|않)"
)
_DURATION = re.compile(r"\d{1,2}\s*년\s*\d{1,2}\s*개월")
_MONEY = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:억\s*\d[\d,]*\s*만\s*원?|억\s*원?|만\s*원|천\s*원|원)")
_LABEL_VALUE = re.compile(r"^[\s*\-•·|]*(?P<label>[^:：|\n]{1,20}?)\s*(?:[:：]|\|)\s*(?P<value>[^|\n]{2,60}?)\s*\|?\s*$", re.M)
_OVERLAP = 11


#: 문서가 아닌 「출처」 — 운영 과제 역검증(2026-11-26): 「페이지에 적힌 숫자만 쓰고 짐작한 숫자는 넣지 마」(904a9893) ·
#: 「사람의 닉네임은 적지 않」(871ed607) 이 규칙으로 잡혔다. 앞의 것은 오히려 **그 페이지 값을 쓰라**는 말이다.
_NOT_A_SOURCE = frozenset({
    "답", "글", "본문", "결과", "초안", "사람", "작성자", "댓글", "남", "다른", "화면", "페이지", "사이트", "웹", "인터넷", "검색",
})
#: 항목에 다른 동작이 끼면(「숫자만 쓰고 짐작한 숫자」) 한 항목이 아니다.
_NOT_AN_ITEM = re.compile(r"(?:고|며|면서|지만|는데)\s|만\s")


def forbidden_copy_rules(prompt: str) -> list[dict[str, str]]:
    """과제 글의 「(출처)의 (항목)을 적지 마」 → [{"source", "item", "quote"}]."""
    rules: list[dict[str, str]] = []
    for match in _FORBID_CLAUSE.finditer(str(prompt or "")):
        source, item = match.group("src").strip(), match.group("item").strip(" ,·/")
        if not source or not item or source in _NOT_A_SOURCE or _NOT_AN_ITEM.search(item):
            continue
        rules.append({"source": source, "item": item, "quote": match.group(0).strip()[:120]})
    return rules


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _values_of(source_text: str, item: str) -> list[str]:
    """출처 글에서 「그대로 옮기면 안 되는 값」 후보 — 항목 이름표 뒤 값 · N년 N개월 · 금액."""
    values: list[str] = []
    item_words = [word for word in re.split(r"[\s,·/]+", item) if len(word) >= 2]
    for match in _LABEL_VALUE.finditer(source_text):
        label, value = match.group("label").strip(), match.group("value").strip()
        if any(word in label for word in item_words) and _solid_len(value) >= 2:
            values.append(value)
    values += [_squash(found) for found in _DURATION.findall(source_text)]
    values += [_squash(found) for found in _MONEY.findall(source_text) if re.search(r"\d{3}|만|억", found)]
    return list(dict.fromkeys(values))


def _loose_in(value: str, text: str) -> bool:
    return re.sub(r"\s+", "", value) in re.sub(r"\s+", "", text)


def _shared_runs(answer: str, source: str, *, size: int = _OVERLAP) -> list[str]:
    """답과 출처가 공백을 빼고 `size` 자 넘게 그대로 겹치는 구절들(겹치는 조각을 이어 붙인 가장 긴 꼴)."""
    flat_answer, flat_source = re.sub(r"\s+", "", answer), re.sub(r"\s+", "", source)
    runs: list[str] = []
    index = 0
    while index + size <= len(flat_answer):
        piece = flat_answer[index: index + size]
        if len(re.findall(r"[가-힣A-Za-z0-9]", piece)) >= size - 2 and piece in flat_source:
            end = index + size
            while end < len(flat_answer) and flat_answer[index: end + 1] in flat_source:
                end += 1
            runs.append(flat_answer[index:end])
            index = end
            continue
        index += 1
    return runs


def forbidden_copies(
    prompt: str, answer: str, documents: list[tuple[str, str]]
) -> list[dict[str, str]]:
    """「적지 마」라고 한 출처의 값이 답에 그대로 나온 것 → [{"source", "item", "value"}].

    `documents`: 이 판에서 읽은 글 (이름표 — 경로 · 주소 · 제목, 본문). 출처 이름이 이름표나 본문 첫머리에 든 글이 그 출처다.
    다른 글(공고 등)에도 있는 값과 요청 글에 이미 있는 값은 뺀다 — 그것은 그 출처에서만 온 값이 아니다.
    """
    rules = forbidden_copy_rules(prompt)
    if not rules or not answer or not documents:
        return []
    found: list[dict[str, str]] = []
    for rule in rules:
        # 출처는 **이름표**(경로 · 주소 · 제목)로만 가른다 — 본문 첫머리로 가르면 「이력서」라는 낱말이 든 공고가 출처가 된다.
        mine = [text for label, text in documents if rule["source"] in label]
        others = "\n".join(text for label, text in documents if rule["source"] not in label)
        if not mine:
            continue
        source_text = "\n".join(mine)
        elsewhere = others + "\n" + str(prompt or "")
        candidates = [value for value in _values_of(source_text, rule["item"]) if _loose_in(value, answer)]
        candidates += [run for run in _shared_runs(answer, source_text) if not any(_loose_in(run, value) or _loose_in(value, run) for value in candidates)]
        for value in candidates:
            if _loose_in(value, elsewhere):
                continue
            if all(value != hit["value"] for hit in found):
                found.append({"source": rule["source"], "item": rule["item"], "value": value[:80]})
    return found


def tool_texts_of(messages: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """대화의 도구 결과 글 — (도구 이름, 글). 우리가 돌려보내며 적은 안내는 근거가 아니므로 결과 글만."""
    return [
        (str(item.get("tool_name") or ""), str(item.get("content") or ""))
        for item in messages or []
        if item.get("role") == "tool"
    ]


#: 문서 · 페이지를 읽는 도구 — 「적지 마」 출처를 찾을 자리.
_DOC_READ_TOOLS = frozenset({
    "local_read_text_file", "local_read_document", "google_drive_read", "hwp_read",
    "browser_read", "browser_extract", "browser_open", "browser_open_result", "browser_read_pdf",
})


def documents_of(messages: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """읽은 글 — (이름표, 본문). 이름표는 결과 JSON 의 경로 · 주소 · 제목을 잇는다."""
    out: list[tuple[str, str]] = []
    for tool, text in tool_texts_of(messages):
        if tool not in _DOC_READ_TOOLS:
            continue
        label = ""
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            inner = data.get("result") if isinstance(data.get("result"), dict) else data
            label = " ".join(str(inner.get(key) or data.get(key) or "") for key in ("path", "url", "title", "name"))
        out.append((label, text))
    return out
