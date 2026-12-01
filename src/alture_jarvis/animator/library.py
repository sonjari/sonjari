# -*- coding: utf-8 -*-
"""모션 창고 — 애니메이터 요청 「여러 개를 저장해 두고 필요한 모션을 말로 꺼내 적용」(11-03) (2026-11-03).

창고 한 칸 = 폴더 하나:  <root>/library/<id>/ { entry.json · motion.bip · shots/s0~s3.jpg · max.txt }
- entry.json 은 손자리가 먼저 쓴다(이름 · 꼬리표 · 출처). 맥스는 .bip · 사진 · max.txt(구간 · 루프 여부)만 쓴다.
- motion.bip 이 생겨야 「찾기」에 나온다(맥스 스크립트가 아직 안 돌았거나 실패한 칸은 pending).
- 출처(origin)는 넷: company(회사 작업물) · own(내가 만든 것) · bip_file(받아 온 .bip, 예: 퀵매직) · video_draft(영상에서 뽑은 초안).
  video_draft 는 찾기 결과 · 입히기 결과에 늘 「초안」 경고가 붙는다(철칙: 출처를 숨기지 않는다).

맥스는 손자리가 띄우지 않는다. 열린 맥스에는 클로드가 3dsmax-mcp 로 한 줄을 보내고, 폴더 일괄은 사람이 3dsmaxbatch 로 돌린다.
"""
from __future__ import annotations

import functools
import json
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

ORIGINS = {
    "company": "회사 작업물",
    "own": "직접 만든 것",
    "bip_file": "받아 온 .bip",
    "video_draft": "영상 변환 초안",
}

# 동작 이름 조각 → 한국어 꼬리표(검색용). 게임 애니 파일 이름 관례(idle · run · hit …)에서.
NAME_TAGS: dict[str, tuple[str, ...]] = {
    "idle": ("대기", "숨쉬기", "서있기"), "stand": ("대기", "서있기"), "astand": ("전투대기", "대기"),
    "run": ("달리기", "이동"), "sprint": ("전력질주", "달리기", "이동"), "walk": ("걷기", "이동"), "dash": ("대시", "돌진", "이동"),
    "jump": ("점프",), "hit": ("공격",), "attack": ("공격",), "atk": ("공격",), "skill": ("스킬", "공격"),
    "active": ("스킬",), "auto": ("기본공격", "평타"), "base": ("기본공격", "콤보"), "combo": ("콤보", "공격"),
    "awakening": ("각성", "필살기", "궁극기"), "ult": ("궁극기", "필살기"), "cutscene": ("컷신", "연출"),
    "airborne": ("공중", "띄워짐", "피격"), "down": ("다운", "쓰러짐"), "recover": ("기상", "일어나기"),
    "die": ("사망", "죽음"), "death": ("사망", "죽음"), "stun": ("기절", "스턴"), "rigor": ("경직", "피격"),
    "damage": ("피격",), "victory": ("승리", "세리머니"), "win": ("승리",), "entry": ("등장",), "intro": ("등장",),
    "loop": ("루프", "반복"), "common": ("공용", "기본"), "possession": ("빙의", "변신"), "expire": ("종료", "해제"),
    "finish": ("멈춤", "정지"), "turn": ("돌기", "회전"), "guard": ("방어", "막기"), "kick": ("발차기", "공격"),
    "punch": ("주먹", "공격"), "slash": ("베기", "공격"), "shoot": ("사격", "공격"), "cast": ("시전", "마법"),
}

# 사람이 말하는 낱말 → 같은 뜻 꼬리표(찾기에서 넓혀 본다)
SYNONYMS: dict[str, tuple[str, ...]] = {
    "공격": ("공격", "스킬", "평타", "기본공격", "콤보", "베기", "발차기", "주먹", "사격"),
    "때리기": ("공격",), "치기": ("공격",), "필살기": ("필살기", "궁극기", "각성"), "궁극기": ("궁극기", "필살기", "각성"),
    "대기": ("대기", "서있기", "숨쉬기", "전투대기"), "서있기": ("서있기", "대기"),
    "달리기": ("달리기", "전력질주"), "뛰기": ("달리기", "전력질주"), "이동": ("이동", "걷기", "달리기"),
    "맞기": ("피격", "경직"), "피격": ("피격", "경직", "띄워짐", "다운"), "죽기": ("사망", "죽음"),
    "승리": ("승리", "세리머니"), "등장": ("등장",), "점프": ("점프", "공중"),
}

_ID_SAFE = re.compile(r"[^0-9A-Za-z가-힣_-]+")

# ★ 2026-11-04: 회사 .max 폴더에는 동작이 아닌 모델 파일(「Hero_X_Mesh_…_스킨수정」 같은 모델링 · 스킨 · UV 수정본)이
#   섞여 있다. 바이페드 기본 자세가 「600프레임 루프 동작」으로 들어가 말로 찾기에 섞였다(창고 532개 중 23개 · 23개 모두
#   이름에 「Mesh」 마디 · 거꾸로 동작 이름 509개에는 그 마디가 0). 지우지 않고 「모델 파일」로 표시해 찾기에서만 뺀다.
_MODEL_FILE = re.compile(r"(?:^|[_\s-])mesh(?:[_\s-]|$)", re.I)
#: 찾는 말에 이 낱말이 있으면 모델 파일도 보여 준다(「메쉬 수정본 찾아 줘」).
_MODEL_WORDS = ("mesh", "메쉬", "메시", "모델", "모델링", "스킨")

# ── 꼬리표 칸(2026-11-13 · 시험 중) ─────────────────────────────────────────
# ★ 까닭: 현업 애니메이터가 검색 문장 12개(「무거운 양손검 평타」 · 「창으로 빠르게 찌르는 공격하는 모션」 …)를 창고 86개에 넣었더니
#   5개는 결과 없음 · 7개는 내용과 상관없이 거의 같은 5개(11-12 · 작업장 PR #9). 코드로 확인: 낱말을 띄어쓰기로만 자르고 「공격」은
#   같은 뜻 꼬리표가 9개라 공격 칸 전부가 2점씩 받아, 나머지 낱말이 안 맞으면 공격 칸끼리 이름순 5개가 나왔다.
#   그 사람이 정한 기준은 네 칸 — 무기 · 캐릭터 컨셉 · 무게감 · 속도감. 칸 낱말은 **사람이 단다**(이름 · 사진으로 무기를 짐작하지 않는다).
#: 칸 → 값 → 찾는 말에서 알아볼 조각(조사 · 붙여 쓰기와 상관없이 글자 조각으로 찾는다 · 긴 조각이 먼저).
FACETS: dict[str, dict[str, tuple[str, ...]]] = {
    "무기": {
        "한손검": ("한손검", "한손 검", "외손검", "한 손 검"), "양손검": ("양손검", "양손 검", "대검", "투핸드"),
        "검": ("검", "칼", "sword"), "창": ("창", "spear", "랜스"), "도끼": ("도끼", "axe"), "총": ("총", "권총", "라이플", "gun"),
        "표창": ("표창", "수리검"), "활": ("활", "석궁", "bow"), "맨손": ("맨손", "주먹", "권법", "격투"),
        # ★ 11-18 현업 사용기: 지팡이 · 투사체 · 떠 있는(부유) 무기를 모두 「마법」 한 갈래로 읽어 달라.
        #   「부유」 · 「떠 있는」은 혼자서는 무기가 아니다(「공중에 떠 있는 대기」 · 「부유한 귀족」) → 「무기」와 붙은 꼴만.
        #   「투사」(투사 = 싸움꾼)는 넣지 않고 「투사체」부터.
        "마법": ("마법", "지팡이", "스태프", "magic", "투사체", "부유무기", "부유 무기", "부유하는 무기", "떠다니는 무기",
                 "떠 있는 무기", "떠있는 무기"),
        "늘어나는 무기": ("늘어나는", "채찍", "사슬", "체인"),
        "둔기": ("둔기", "망치", "해머", "메이스"),
    },
    "컨셉": {
        "귀여운": ("귀여", "귀엽", "깜찍"), "스타일리쉬": ("스타일리쉬", "스타일리시", "세련"), "근엄": ("근엄", "위엄"),
        "도도": ("도도",), "코믹": ("코믹", "익살"),
        # 11-18 현업 말: 「정직한」 = 과장 없이 곧은 동작(몸의 결이라 컨셉 칸)
        "정직한": ("정직",),
    },
    "무게감": {"무거운": ("무거", "무겁", "묵직", "육중"), "가벼운": ("가벼", "가볍", "경쾌")},
    "속도감": {
        "빠른": ("빠르", "빠른", "재빠", "날렵"), "느린": ("느리", "느린", "천천"), "부드러운": ("부드럽", "부드러"),
        "연타": ("연타", "난타", "연속"),
        # 11-18 현업 말: 「가감속이 확실한」 = 빨라지고 느려짐이 또렷한(속도의 결이라 속도감 칸)
        "가감속": ("가감속", "완급"),
    },
}
#: 값의 윗값 — 「검」으로 찾으면 한손검 · 양손검도 나온다.
FACET_PARENT = {"한손검": "검", "양손검": "검"}
#: 한 글자 조각(창 · 총 · 활 · 검 · 칼)이 다른 낱말 속에서 헛걸리지 않게 먼저 지우는 낱말.
_FACET_DENY = ("창고", "창문", "창작", "창의", "독창", "총합", "총괄", "총무", "총장", "활동", "활용", "활발", "활성", "생활", "활짝",
               "검색", "검사", "검토", "검증", "검은", "검정", "칼로리", "정직원")
#: 무기 칸 — 찾는 말의 무기가 창고에 하나도 없으면 다른 칸만 맞은 동작을 내밀지 않는다(11-18 현업 사용기 · find 주석).
_HARD_FACET = "무기"
#: 뭉뚱그린 낱말 — 혼자서는 순위를 만들지 못한다(공격 칸 5개를 아무렇게나 내놓지 않게).
_GENERIC = ("공격", "모션", "동작", "느낌", "캐릭터", "애니", "찾아", "보여", "좋음", "좋겠", "있는", "하는", "같은")


def _compact(s: str) -> str:
    """띄어쓰기 · 괄호 · 문장부호를 뺀 꼴 — 「투사체 공격」 ↔ 「투사체공격」 · 「마법(투사체)」를 같은 글자로 대 본다(11-18)."""
    return re.sub(r"[\s()\[\]{}<>「」『』·,./!?~_-]+", "", (s or "").lower())


# ★ 사전 조회는 같은 낱말을 창고 칸마다 다시 하므로 캐시한다(11-18 코드 검토: 500칸 창고에서 찾기 한 번 1.5~1.8초 + 까닭 보고 1.7~2.8초).
#   FACETS 는 모듈 상수다 — 실행 중에 바꾸지 않는다(바꾸면 _facet_lookup.cache_clear() · _read_query_cached.cache_clear()).
@functools.lru_cache(maxsize=8192)
def _facet_lookup(facet: str, value: str) -> str | None:
    v = value.strip().lower()
    vc = _compact(v)
    for canon, aliases in FACETS.get(facet, {}).items():
        if v == canon.lower() or v in (a.lower() for a in aliases):
            return canon
        # 띄어쓰기만 다른 꼴(「부유 무기」 ↔ 「부유무기」)도 같은 값 — 사람이 단 값이 사전 값과 띄어쓰기만 달라 안 맞던 것(11-18)
        if len(vc) >= 2 and (vc == _compact(canon) or vc in (_compact(a) for a in aliases)):
            return canon
    return None


@functools.lru_cache(maxsize=8192)
def _facet_lookup_any(facet: str, value: str) -> str | None:
    """제 칸에서 못 찾으면 다른 칸에서도 — 「가감속이 확실한」을 컨셉 칸에 달아 둬도 속도감 「가감속」으로 센다(11-18)."""
    got = _facet_lookup(facet, value)
    if got:
        return got
    for other in FACETS:
        if other != facet:
            got = _facet_lookup(other, value)
            if got:
                return got
    return None


def read_query(query: str) -> dict[str, Any]:
    """찾는 말 → 꼬리표 칸 낱말(조각으로) + 남은 낱말. 칸 낱말로 쓴 글자 자리는 비워 남은 낱말에 다시 안 걸리게 한다."""
    facets, words = _read_query_cached(query or "")
    return {"facets": list(facets), "words": list(words)}


@functools.lru_cache(maxsize=1)
def _pieces() -> tuple[tuple[int, str, str, str], ...]:
    # 띄어 쓴 조각(「부유 무기」)은 붙여 쓴 꼴(「부유무기」)도 같이 본다(11-18) — 긴 조각부터
    return tuple(sorted({(len(v), f, canon, v) for f, vals in FACETS.items() for canon, al in vals.items() for a in al
                         for v in {a.lower(), a.lower().replace(" ", "")}},
                        key=lambda x: (-x[0], x[1], x[2], x[3])))


@functools.lru_cache(maxsize=4096)
def _read_query_cached(query: str) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    text = " " + query.lower() + " "
    for d in _FACET_DENY:                                  # 「창고에서 찾아」의 「창」이 무기로 잡히지 않게
        text = text.replace(d, " " * len(d)) if d in text else text
    terms: list[tuple[str, str]] = []
    for _n, facet, canon, alias in _pieces():
        while alias in text:
            i = text.index(alias)
            text = text[:i] + " " * len(alias) + text[i + len(alias):]
            if (facet, canon) not in terms:
                terms.append((facet, canon))
    # 칸 낱말을 뺀 자리를 다시 띄어 자르고, 남은 조사 조각(「으로」 · 「한」)은 한 글자면 버린다
    rest = [w for w in _words(text) if len(w) > 1 and w not in ("으로", "에서", "하는", "하면서", "해서")]
    return tuple(terms), tuple(rest)


def is_generic(word: str) -> bool:
    return any(word.startswith(g) for g in _GENERIC)


def entry_facets(e: dict[str, Any]) -> set[str]:
    """동작에 붙은 칸 값(윗값 포함). 칸 없이 꼬리표로만 「한손검」을 달아 둔 옛 칸도 센다."""
    vals: set[str] = set()
    for facet, got in (e.get("facets") or {}).items():
        for v in got or []:
            c = _facet_lookup_any(facet, str(v))
            if c:
                vals.add(c)
                continue
            vals.add(str(v).strip())
            # 사전 밖 말이라도 사전 조각이 들어 있으면 그 값으로도 센다(11-18): 「투사체공격」 · 「지팡이공격」 → 마법.
            #   말 자체는 그대로 둔다 — 「투사체 공격」으로 찾으면 그 말이 붙은 동작이 먼저 나오게.
            vals |= {canon for _f, canon in read_query(str(v))["facets"]}
    for t in e.get("tags") or []:
        for facet in FACETS:
            c = _facet_lookup(facet, str(t))
            if c:
                vals.add(c)
    vals |= {FACET_PARENT[v] for v in list(vals) if v in FACET_PARENT}
    return vals


def template_words(entry: dict[str, Any]) -> list[str]:
    from .template import words

    return words(entry)


def is_model_file(name: str) -> bool:
    return bool(_MODEL_FILE.search(name or ""))


def lib_dir(root: Path) -> Path:
    return root / "library"


# ── 작업 습관(사람마다 다르다 — 첫 현업 애니메이터의 답을 기준점으로) ───────────────
#: 11-05 현업 애니메이터 답이 기본값이다. 애니메이터마다 다르므로 규칙이 아니라 **기준점** —
#: 처음 쓰는 사람은 창고(회사 맥스 폴더)에서 짐작한 숫자를 들고 짧게 확인받아 이 파일에 남긴다.
PREFS_DEFAULT: dict[str, Any] = {
    "bookend": True,             # 「첫 번째, 마지막 포즈가 무조건 내가 지금 작업하는 캐릭터의 포즈」 — 입히기 전 자세를 첫 · 끝 키에
    "blend": 0.5,                # 섞는 비율은 사람이 고른다 — 안 정했을 때만 쓰는 값
    # 8등신 → 2~3등신 「보정 B」(11-04 · 보폭 0.5 · 팔 35°)였다. ★ 11-12 현업 판정 「원본 그대로가 훨씬 낫다」 · 재현에서 보폭 0.5 가
    #   붙은 발 미끄러짐을 7배로 → 대표 결정으로 **보폭은 기본에서 끈다**(1.0). 팔 벌림은 그대로. 등신 차가 클 때만 사람이 켠다.
    "body_fit": {"stride": 1.0, "arm_spread": 35.0},
    "reference_query": "무기 + 무게감 + 성별 + 동작 (예: 한손검 여자 캐릭터 공격모션 · 무거운 양손검 남자 캐릭터 모션) 또는 정확한 캐릭터 이름",
    "source": "기준점(첫 현업 애니메이터 11-05) — 이 사람에게 아직 확인 안 함",
}


def prefs_path(root: Path) -> Path:
    return root / "animator_prefs.json"


def prefs(root: Path) -> dict[str, Any]:
    out = dict(PREFS_DEFAULT)
    p = prefs_path(root)
    if p.is_file():
        try:
            out.update(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            pass
    out["confirmed"] = p.is_file()
    return out


def loop_share(root: Path) -> dict[str, Any]:
    """창고에서 짐작: 동작 중 처음 = 끝(루프)인 몫. 콜드 스타트에 「이 팀은 끝을 닫나」를 숫자로 묻기 위해."""
    motions = [e for e in entries(root) if e.get("kind") == "motion" and "loop" in e]
    looped = sum(1 for e in motions if str(e["loop"]).lower() == "true")
    return {"motions": len(motions), "looped": looped,
            "share": round(looped / len(motions), 2) if motions else None}


def tags_from_name(name: str) -> list[str]:
    low = name.lower()
    out: list[str] = []
    for key, words in NAME_TAGS.items():
        if re.search(rf"(^|[^a-z]){key}", low):
            out += [w for w in words if w not in out]
    return out


# ── 고정 번호(11-18 현업 사용기: 「번호가 없어 꼬리표 달 동작을 말하기 어려웠다」) ─────────────────
#: 번호는 한 번 붙으면 안 바뀐다 — 넣은 순서 · 이름순으로 다시 매기지 않는다. 지운 칸의 번호도 다시 쓰지 않는다(카운터 파일).
_COUNTER = "_next_no.txt"


def ensure_numbers(root: Path) -> int:
    """번호 없는 옛 칸에 번호를 단다(만든 시각 → id 순) · 다음 번호를 돌려준다. 이미 붙은 번호는 건드리지 않는다."""
    base = lib_dir(root)
    if not base.is_dir():
        return 1
    have: list[tuple[str, str, Path, dict[str, Any]]] = []
    top = 0
    for ej in base.glob("*/entry.json"):
        try:
            e = json.loads(ej.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(e.get("no"), int):
            top = max(top, e["no"])
        else:
            have.append((str(e.get("created") or ""), str(e.get("id") or ej.parent.name), ej, e))
    try:
        top = max(top, int((base / _COUNTER).read_text(encoding="utf-8").strip()) - 1)
    except (OSError, ValueError):
        pass
    for _c, _i, ej, e in sorted(have, key=lambda x: (x[0], x[1])):
        top += 1
        e["no"] = top
        ej.write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")
    (base / _COUNTER).write_text(str(top + 1), encoding="utf-8")
    return top + 1


def _take_number(root: Path) -> int:
    base = lib_dir(root)
    try:
        nxt = int((base / _COUNTER).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        nxt = ensure_numbers(root)          # 카운터가 없으면(첫 칸 · 옛 창고) 한 번 훑어 옛 칸부터 번호를 단다
    base.mkdir(parents=True, exist_ok=True)
    (base / _COUNTER).write_text(str(nxt + 1), encoding="utf-8")
    return nxt


def new_entry(root: Path, *, name: str, origin: str, character: str = "", tags: Sequence[str] = (),
              source: str = "", note: str = "") -> dict[str, Any]:
    if origin not in ORIGINS:
        raise ValueError(f"origin 은 {list(ORIGINS)} 중 하나 — 이 동작이 어디서 왔는지 사람에게 물어라")
    name = name.strip() or "이름없음"
    slug = _ID_SAFE.sub("_", f"{character}_{name}" if character else name).strip("_")[:60] or "motion"
    eid = f"{slug}_{uuid.uuid4().hex[:6]}"
    no = _take_number(root)
    folder = lib_dir(root) / eid
    (folder / "shots").mkdir(parents=True, exist_ok=True)
    auto = tags_from_name(name)
    entry = {
        "id": eid, "no": no, "name": name, "character": character.strip(), "origin": origin, "origin_label": ORIGINS[origin],
        "draft": origin == "video_draft", "tags": list(dict.fromkeys([*(t.strip() for t in tags if t.strip()), *auto])),
        "source": source, "note": note, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (folder / "entry.json").write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**entry, "folder": folder}


def import_bip(root: Path, bip: Path, **kw: Any) -> dict[str, Any]:
    if bip.suffix.lower() != ".bip" or not bip.is_file():
        raise FileNotFoundError(f".bip 파일이 아니거나 없다: {bip}")
    entry = new_entry(root, name=kw.pop("name", "") or bip.stem, source=kw.pop("source", "") or str(bip), **kw)
    shutil.copyfile(bip, entry["folder"] / "motion.bip")
    return entry


def _read_max_meta(folder: Path) -> dict[str, Any]:
    p = folder / "max.txt"
    if not p.is_file():
        return {}
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return {}
    meta: dict[str, Any] = {}
    for part in text.split():
        k, _, v = part.partition("=")
        if k in ("start", "end", "fps"):
            try:
                meta[k] = int(float(v))
            except ValueError:
                pass
        elif k == "loop":
            meta["loop"] = v.lower() == "true"
        elif k == "loopgap":
            try:
                meta["loopgap"] = round(float(v), 4)   # 처음 · 끝 손발 차이 ÷ 키(11-05)
            except ValueError:
                pass
        elif k == "biped":
            meta["biped"] = v
    if "start" in meta and "end" in meta:
        meta["frames"] = meta["end"] - meta["start"]
    return meta


NOBIPED_MARK = "nobiped.txt"


def nobiped_logged(root: Path) -> tuple[set[str], set[str]]:
    """일괄 기록(_batch_*_log.txt)의 「nobiped …」 줄 → (전체 경로들, 이름만 남은 것들).
    11-18 전 기록은 파일 이름만 남겼다 — 그 이름은 다른 폴더의 같은 이름 파일에도 걸릴 수 있어 옛 기록에만 쓴다."""
    paths: set[str] = set()
    names: set[str] = set()
    base = lib_dir(root)
    if not base.is_dir():
        return paths, names
    for log in base.glob("_batch_*_log.txt"):
        raw = log.read_bytes()
        for enc in ("utf-8-sig", "cp949"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            continue
        for line in text.splitlines():
            if line.startswith("nobiped "):
                v = line[len("nobiped "):].strip()
                if v:
                    (paths if ("\\" in v or "/" in v) else names).add(v)
    return paths, names


def _is_nobiped(folder: Path, e: dict[str, Any], logged: tuple[set[str], set[str]]) -> bool:
    if (folder / NOBIPED_MARK).is_file():
        return True
    src = str(e.get("source") or "")
    return bool(src) and (src in logged[0] or Path(src.replace("\\", "/")).name in logged[1])


def entries(root: Path, include_pending: bool = False) -> list[dict[str, Any]]:
    """창고 칸들. 기본은 .bip 가 있는 칸만. include_pending 이면 빈 칸도 — 빈 칸 중 바이페드 없는 .max 에서 온 것은 no_biped=True(11-18)."""
    out = []
    base = lib_dir(root)
    if not base.is_dir():
        return out
    logged: tuple[set[str], set[str]] | None = None
    for folder in sorted(base.iterdir()):
        ej = folder / "entry.json"
        if not ej.is_file():
            continue
        try:
            e = json.loads(ej.read_text(encoding="utf-8"))
        except ValueError:
            continue
        ready = (folder / "motion.bip").is_file()
        if not ready and not include_pending:
            continue
        if not ready:
            logged = logged if logged is not None else nobiped_logged(root)
            e["no_biped"] = _is_nobiped(folder, e, logged)
        e.update(_read_max_meta(folder))
        e["ready"] = ready
        e["kind"] = "model" if is_model_file(e.get("name", "")) else "motion"
        e["bip"] = str(folder / "motion.bip") if ready else None
        e["shots"] = [str(p) for p in sorted((folder / "shots").glob("s*.jpg"))]
        out.append(e)
    return out


def _words(query: str) -> list[str]:
    # 괄호도 끊는다(11-18): 「마법(투사체)」의 괄호 안 말이 「(투사체)」 한 덩어리로 남아 모르는 말이 됐다
    return [w for w in re.split(r"[\s,·/.!?()\[\]{}<>「」『』]+", query.strip().lower()) if w]


def find(root: Path, query: str, k: int = 5, character: str = "", origin: str = "") -> list[dict[str, Any]]:
    """꼬리표 칸 낱말(무기 · 컨셉 · 무게감 · 속도감)이 맞으면 4점. 남은 낱말마다: 꼬리표에 그대로(또는 꼬리표로 시작 — 「돌진하면서」)
    3점 · 같은 뜻 꼬리표면 2점 · 이름 · 캐릭터 · 메모에 들어 있으면 1점.

    ★ 11-13: 찾는 말에 뭉뚱그린 낱말(공격 · 모션 …) 말고 다른 것이 있으면, 그것이 하나도 안 맞는 동작은 내놓지 않는다 —
    「공격」 하나로 아무 공격 5개를 채우던 것을 막는다(그때는 비어 있는 결과와 `query_report` 가 까닭을 말한다).
    결과마다 무엇이 맞았는지 `matched` 가 붙는다.
    """
    q = read_query(query)
    words = q["words"]
    want_models = any(m in w for w in _words(query) for m in _MODEL_WORDS)
    specific_query = bool(q["facets"]) or any(not is_generic(w) for w in words)
    every = entries(root)
    # ★ 11-18 현업 사용기: 「창으로 빠르게 찌르는」(창 동작은 창고에 없음)에 「무기:창 없음」을 알리면서 속도감만 맞은 5개를 내밀었다.
    #   무기는 동작 자체가 다르다(창 동작을 한손검 동작으로 갈음하지 못한다) → 찾는 말의 무기가 창고 동작 어디에도 없으면 빈 결과.
    #   컨셉 · 무게감 · 속도감은 결이라 그것만 빠졌으면 결과를 낸다(빠진 것은 query_report 의 missing_facets 가 알린다).
    asked_weapons = [v for f, v in q["facets"] if f == _HARD_FACET]
    if asked_weapons:
        have_all = set().union(*(entry_facets(e) for e in every if e.get("kind") == "motion")) if every else set()
        if not any(v in have_all for v in asked_weapons):
            return []
    compact_q = _compact(query)
    scored = []
    for e in every:
        if e.get("kind") == "model" and not want_models:
            continue
        if character and character.strip() and character.strip() not in e.get("character", ""):
            continue
        if origin and e.get("origin") != origin:
            continue
        # 회사 템플릿 칸(목록 · 상태 · 클립명 · 변형 — template.py)도 꼬리표로 친다: 「다운」 · 「기본 공격」 · 「Lobby_Get」 같은 클립명
        tags = {t.lower() for t in e.get("tags", [])} | set(template_words(e))
        hay = " ".join([e.get("name", ""), e.get("character", ""), e.get("note", ""), *tags]).lower()
        # 사전 밖 칸 값도 낱말이 통째로 같으면 걸리게 — 글자 더미(hay)에는 안 넣는다(「양손 다 사용」이 양손검에 걸렸다 · 11-13 손 시험)
        tags |= {str(v).lower() for vals in (e.get("facets") or {}).values() for v in vals or []}
        score = 2 if (want_models and e.get("kind") == "model") else 0
        specific = score           # 「메쉬 수정본」처럼 모델 파일을 찾는 말이면 모델 파일이라는 것 자체가 맞은 것
        matched: list[str] = []
        have = entry_facets(e)
        for facet, val in q["facets"]:
            if val in have:
                score += 4
                specific += 4
                matched.append(f"{facet}:{val}")
        # 붙여 쓴 꼬리표(「투사체공격」)가 찾는 말에 띄어쓰기 · 괄호만 달리 들어 있으면(「투사체 공격」 · 「마법(투사체 공격)」) 그대로 맞은 것(11-18)
        # 사전 값 그대로인 꼬리표(양손검 · 무거운 …)는 칸 맞춤이 이미 센다 — 아래 붙여 쓰기 · 부분 말 규칙에서 빼서 두 번 세지 않고,
        # 「양손 다 사용」의 「양손」이 「양손검」에 붙지 않게 한다(11-13 반례)
        loose = {t for t in tags if _facet_lookup_any("", t) != t}
        for t in sorted(loose):
            tc = _compact(t)
            if len(tc) >= 3 and tc in compact_q and tc not in {_compact(w) for w in words}:
                score += 3
                specific += 3
                matched.append(t)
        # 그 꼬리표 안의 낱말(「공격」)도 따로 센다 — 다른 꼬리표(「공격」)에 맞은 것이라 두 번 세는 게 아니다.
        #   (11-18 처음엔 건너뛰었더니 「투사체공격」이 붙은 동작이 「공격」 점수를 잃어 붙지 않은 동작과 동점이 됐다)
        for w in words:
            pts = 0
            if w in tags or (len(w) >= 3 and any(len(t) >= 2 and w.startswith(t) for t in tags)):
                pts = 3
            elif any(s in tags for s in SYNONYMS.get(w, ())):
                pts = 2
            elif len(w) >= 2 and not is_generic(w) and any(t.startswith(w) for t in loose):
                pts = 2            # 부분 말: 「투사체」 → 꼬리표 「투사체공격」(11-18 · 뭉뚱그린 말은 빼서 「공격」이 「공격력」에 붙지 않게)
            elif w in hay:
                pts = 1
            if pts:
                score += pts
                matched.append(w)
                if not is_generic(w):
                    specific += pts
        if specific_query and not specific:
            continue
        if score or not (words or q["facets"]):
            scored.append((score, {**e, "matched": matched}))
    scored.sort(key=lambda x: (-x[0], x[1].get("draft", False), x[1].get("name", "")))
    return [e for _s, e in scored[:max(1, k)]]


def query_report(root: Path, query: str) -> dict[str, Any]:
    """찾기가 비거나 모자랄 때 까닭: 찾는 말에서 읽은 칸 낱말 중 창고에 하나도 안 붙은 것 · 아무 데도 안 맞은 낱말 · 뭉뚱그린 낱말로만 맞는 동작 수."""
    q = read_query(query)
    every = [e for e in entries(root) if e.get("kind") == "motion"]
    have = set().union(*(entry_facets(e) for e in every)) if every else set()
    tagged = sum(1 for e in every if entry_facets(e))
    missing = [f"{f}:{v}" for f, v in q["facets"] if v not in have]
    unknown = []
    for w in q["words"]:
        if is_generic(w):
            continue
        hit = False
        for e in every:
            tags = {t.lower() for t in e.get("tags", [])} | set(template_words(e))
            hay = " ".join([e.get("name", ""), e.get("character", ""), e.get("note", ""), *tags]).lower()
            tags |= {str(v).lower() for vals in (e.get("facets") or {}).values() for v in vals or []}
            if (w in tags or w in hay or any(len(t) >= 2 and w.startswith(t) for t in tags) or any(s in tags for s in SYNONYMS.get(w, ()))
                    or (len(w) >= 2 and any(_compact(t).startswith(_compact(w)) for t in tags if _facet_lookup_any("", t) != t))):
                hit = True
                break
        if not hit:
            unknown.append(w)
    generic_hits = 0
    gw = [w for w in q["words"] if is_generic(w)]
    if gw:
        generic_hits = len(find(root, " ".join(gw), k=10_000))
    return {"read": [f"{f}:{v}" for f, v in q["facets"]], "missing_facets": missing, "unknown_words": unknown,
            "tagged_motions": tagged, "motions": len(every), "generic_only_matches": generic_hits}


def tag(root: Path, eid: str, facets: dict[str, Sequence[str]], who: str = "") -> dict[str, Any]:
    """꼬리표 칸 달기 · 고치기(사람이 말한 것만). 칸마다 통째로 바꾼다 — 빈 목록이면 그 칸을 지운다. 누가 · 언제를 남긴다."""
    ej = lib_dir(root) / eid / "entry.json"
    if not ej.is_file():
        raise KeyError(f"창고에 {eid} 가 없다 — anim_library_find 로 id 를 받아라")
    bad = [f for f in facets if f not in FACETS]
    if bad:
        raise ValueError(f"칸 이름은 {list(FACETS)} 중 하나 — 받은 것: {bad}")
    e = json.loads(ej.read_text(encoding="utf-8"))
    cur: dict[str, list[str]] = dict(e.get("facets") or {})
    outside: list[str] = []
    for f, vals in facets.items():
        canon = []
        for v in vals or []:
            v = str(v).strip()
            if not v:
                continue
            c = _facet_lookup(f, v)
            if c is None and not read_query(v)["facets"]:
                outside.append(f"{f}:{v}")      # 사전 조각도 없는 말만(「투사체공격」은 마법으로 읽히니 알리지 않는다)
            canon.append(c or v)
        if canon:
            cur[f] = list(dict.fromkeys(canon))
        else:
            cur.pop(f, None)
    e["facets"] = cur
    e.setdefault("facets_log", []).append({"when": time.strftime("%Y-%m-%d %H:%M:%S"), "set": {f: list(v or []) for f, v in facets.items()},
                                          "by": who or "사람 말"})
    ej.write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")
    out: dict[str, Any] = {"id": eid, "facets": cur}
    if outside:
        out["not_in_dictionary"] = outside
        out["note"] = ("사전에 없는 값은 그대로 저장했다 — 찾는 말에 그 글자가 그대로 있어야만 걸린다. "
                       "자주 쓰는 말이면 사전(library.FACETS)에 넣자고 사람에게 말해라.")
    return out


def get(root: Path, eid: str) -> dict[str, Any]:
    for e in entries(root, include_pending=True):
        if e["id"] == eid:
            return e
    raise KeyError(f"창고에 {eid} 가 없다 — anim_library_find 로 id 를 받아라")


def id_of_number(root: Path, no: int) -> str:
    """고정 번호 → id(11-18). 번호 없는 옛 칸이 있으면 먼저 번호를 단다."""
    ensure_numbers(root)
    for e in entries(root, include_pending=True):
        if e.get("no") == int(no):
            return e["id"]
    raise KeyError(f"창고에 {no}번이 없다 — anim_library_find(list=true) 로 번호를 봐라")


def _group(e: dict[str, Any]) -> str:
    """묶음(캐릭터): 넣을 때 준 캐릭터 이름 → 없으면 원본 .max 가 든 폴더 이름(애니 · backup 같은 칸 폴더는 한 칸 위로)."""
    if str(e.get("character") or "").strip():
        return str(e["character"]).strip()
    src = str(e.get("source") or "")
    if not src or src == "열린 맥스 장면":
        return ""
    skip = re.compile(r"^(animation|animations|anim|ani|motion|motions|max|애니|애니메이션|모션|backup|old)$", re.I)
    for part in reversed(Path(src.replace("\\", "/")).parts[:-1]):
        if part and not skip.match(part) and ":" not in part and part not in ("/", "\\"):   # 드라이브(D:/) · 뿌리는 묶음이 아니다
            return part
    return ""


def listing(root: Path) -> dict[str, Any]:
    """창고 목록 한 장(11-18): 고정 번호 · 이름 · 프레임 수 · 묶음 · 꼬리표 칸 · 상태. 빈 칸(바이페드 없음 · 아직 안 돈 것)도 따로 센다."""
    ensure_numbers(root)
    rows = []
    counts = {"ready": 0, "no_biped": 0, "pending": 0, "model_files": 0}
    for e in sorted(entries(root, include_pending=True), key=lambda x: (x.get("no") or 0, x["id"])):
        state = "ready" if e.get("ready") else ("no_biped" if e.get("no_biped") else "pending")
        counts[state] += 1
        if e.get("ready") and e.get("kind") == "model":
            counts["model_files"] += 1
        facets = " · ".join(f"{f}:{'/'.join(v)}" for f, v in (e.get("facets") or {}).items() if v)
        row: dict[str, Any] = {"no": e.get("no"), "name": e.get("name"), "frames": e.get("frames"), "group": _group(e),
                               "facets": facets, "id": e["id"]}
        if state != "ready":
            row["state"] = {"no_biped": "바이페드 없음(빈 칸)", "pending": "빈 칸(.bip 아직 없음)"}[state]
        elif e.get("kind") == "model":
            row["state"] = "모델 파일(찾기에서 뺌)"
        rows.append(row)
    return {"rows": rows, "counts": counts, "folders": len(rows)}


# ── 맥스 스크립트 ────────────────────────────────────────────────────────────

def _q(path: Path | str) -> str:
    return '@"' + str(path).replace('"', "") + '"'


_FIND_BIPED = r'''
fn sjFindBiped want = (
  local n = undefined
  if want != "" do n = getNodeByName want exact:true
  if n == undefined do (
    for o in objects while n == undefined do
      if classof o.controller == Vertical_Horizontal_Turn do n = o
  )
  if n != undefined and classof n.controller != Vertical_Horizontal_Turn do n = undefined
  n
)
'''

_SAVE_ONE = r'''
fn sjSaveMotion com folder batch = (
  local bip = folder + "\\motion.bip"
  biped.saveBipFile com.controller bip
  local S = animationRange.start.frame as integer
  local E = animationRange.end.frame as integer
  -- 루프 여부: 손 · 발 · 머리가 몸통(COM) 기준으로 처음과 끝이 같은 자리면 루프
  -- 11-05: 기준이 장면 단위 1.0 으로 박혀 있었다 — 키 2.9 짜리 쿠키와 키 큰 캐릭터에 같은 잣대라 창고 511개 중 50% 만 루프로 나왔다
  --   (현업 애니메이터는 「첫 · 끝은 무조건 캐릭터 포즈」). 키(바이페드 height)의 2% 로 바꾸고, 잰 값(키 대비)도 남긴다.
  local tips = for o in objects where (classof o.controller == BipSlave_Control) and \
      (matchPattern o.name pattern:"*Hand" or matchPattern o.name pattern:"*Foot" or matchPattern o.name pattern:"*Head") collect o
  local gap = 0.0
  for t in tips do (
    local a = at time S (t.transform.pos - com.transform.pos)
    local b = at time E (t.transform.pos - com.transform.pos)
    gap = amax gap (distance a b)
  )
  local bh = try (com.controller.height) catch (0.0)
  if bh < 0.001 do bh = 100.0
  local loopGap = gap / bh
  local loopOK = loopGap <= 0.02
  -- 대표 장면 4장(처음 · 1/3 · 2/3 · 끝): 임시 카메라로 작게 렌더하고 카메라는 지운다
  -- 11-03 열린 맥스 시험: 뷰포트 찍기는 지금 고른 좁은 뷰포트 귀퉁이만 찍혀 못 쓴다 → 렌더로 통일.
  -- 장면 렌더러(Arnold 등)는 무거울 수 있어 찍는 동안만 기본 Scanline 으로 바꿨다가 되돌린다.
  local keep = sliderTime
  local keepR = renderers.current
  try (renderers.current = Default_Scanline_Renderer()) catch ()
  -- 11-05 현업 파일 시험: 텍스처가 회색 — .max 는 회사 PC 경로를 가리키고 그림은 캐릭터 폴더(…\PNG)에 있다.
  --   이 세션만 그림 찾는 자리에 캐릭터 폴더 아래를 더한다(sessionPaths — 맥스 설정에 남지 않는다).
  if maxFilePath != "" do try (
    local top = pathConfig.removePathLeaf (pathConfig.removeTrailingBackslash maxFilePath)
    local dirs = #(top)
    for d in getDirectories (top + "\\*") do (append dirs d; for d2 in getDirectories (d + "*") do append dirs d2)
    for d in dirs do sessionPaths.add #map d
    -- 찾는 자리를 더해도 맥스는 열 때 정한 「없음」을 다시 찾지 않았다(현업 파일: 원래 작업자 바탕화면 경로). 일괄(저장 안 함)일 때만
    -- 없는 그림을 같은 이름으로 캐릭터 폴더에서 찾아 바꿔 끼운다 — 사람이 연 장면은 건드리지 않는다.
    if batch do for b in (getClassInstances BitmapTexture) where b.filename != undefined and not (doesFileExist b.filename) do (
      local nm = filenameFromPath b.filename
      for d in dirs while not (doesFileExist b.filename) do (
        local p = (pathConfig.appendPath d nm)
        if doesFileExist p do b.filename = p
      )
    )
  ) catch ()
  local tgt = Targetobject pos:[0, 0, 72]
  local cam = Targetcamera pos:[70, -240, 110] target:tgt fov:40
  -- 11-05 현업 파일 시험: 카메라가 늘 같은 거리(240)라 작은 캐릭터는 작게 찍혔다 → 프레임마다 몸(스킨 메쉬 · 없으면 뼈) 크기에 맞춘다
  local body = for o in geometry where not o.isHidden and (o.modifiers[#Skin] != undefined or o.modifiers[#Physique] != undefined) collect o
  if body.count == 0 do body = for o in objects where classof o.controller == BipSlave_Control collect o
  local dir = normalize [70, -240, 38]
  try (
    for k = 0 to 3 do (
      local f = S + ((E - S) * k / 3)
      at time f (
        local lo = [1e9, 1e9, 1e9]
        local hi = [-1e9, -1e9, -1e9]
        for o in body do (
          lo = [amin lo.x o.min.x, amin lo.y o.min.y, amin lo.z o.min.z]
          hi = [amax hi.x o.max.x, amax hi.y o.max.y, amax hi.z o.max.z]
        )
        local c = if lo.x < 1e8 then (lo + hi) / 2 else com.transform.pos
        local h = if lo.x < 1e8 then (hi.z - lo.z) else 72.0
        local w = if lo.x < 1e8 then (amax (hi.x - lo.x) (hi.y - lo.y)) else 40.0
        -- 가로 화각 40° · 320x400(세로가 길다): 세로 화각 ≈ 48.9°. 키와 폭 중 더 먼 쪽에 맞추고 1.2배 여유
        local d = 1.2 * (amax ((h / 2) / (tan 24.45)) ((w / 2) / (tan 20.0)))
        d = amax d 10.0
        tgt.pos = c
        cam.pos = c + dir * d
      )
      render camera:cam frame:(f * 1f) outputSize:[320,400] vfb:false quiet:true outputfile:(folder + "\\shots\\s" + (k as string) + ".jpg")
    )
  ) catch ()
  delete #(cam, tgt)
  try (renderers.current = keepR) catch ()
  sliderTime = keep
  (dotNetClass "System.IO.File").WriteAllText (folder + "\\max.txt") \
    ("start=" + (S as string) + " end=" + (E as string) + " fps=" + (frameRate as string) + " loop=" + (loopOK as string) + " loopgap=" + (loopGap as string) + " biped=" + com.name)
  "ok"
)
'''


def add_scene_script(folder: Path, biped: str = "") -> str:
    """열린 맥스의 지금 장면에서 한 동작을 창고에 넣는다. 키는 바꾸지 않는다(임시 카메라만 만들었다 지운다)."""
    return (
        "-- 손자리 애니메이터 팩: 모션 창고에 넣기(지금 장면 · 키를 바꾸지 않는다)\n(\n" + _FIND_BIPED + _SAVE_ONE +
        f'local com = sjFindBiped "{biped}"\n'
        f'if com == undefined then "sonjari: no biped — 바이페드(COM)를 못 찾았다" else (\n'
        f'  sjSaveMotion com {_q(folder)} false\n'
        f'  "sonjari: added " + com.name + " → {folder.name}"\n)\n)\n'
    )


BATCH_CHUNK = 20  # 맥스 하나가 여는 파일 수. 11-04 한 맥스로 수백 개를 열다 60개 언저리에서 연달아 죽었다 → 조각마다 새 맥스


def add_folder_batch_script(jobs: Sequence[tuple[Path, Path]], biped: str = "", log_path: Path | None = None) -> str:
    """3dsmaxbatch 용: .max 파일마다 열어 창고 칸 하나씩. 열린 맥스는 건드리지 않는다(따로 도는 맥스).

    기록은 파일마다 **바로** 덧붙인다(11-04: 끝에 한 번 쓰던 기록은 맥스가 죽으면 통째로 사라졌다).
    「start」 다음 줄이 없으면 그 파일에서 맥스가 죽은 것이다.
    """
    log = _q(log_path or (jobs[0][1].parent / "_batch_log.txt"))
    lines = ["-- 손자리 애니메이터 팩: .max 폴더를 모션 창고로(3dsmaxbatch 전용)", "(", _FIND_BIPED, _SAVE_ONE,
             f'fn sjLog s = (dotNetClass "System.IO.File").AppendAllText {log} (s + "\\r\\n")',
             # ★ 11-18 현업 사용기: 바이페드 없는 .max 2개가 빈 칸(.bip · 사진 없음)으로 남아 창고 폴더 88 · 손자리 셈 86 이 어긋났다.
             #   → 바이페드가 없으면 손자리가 미리 만든 빈 칸 폴더를 지우고 기록에 전체 경로를 남긴다(다음 넣기는 기록을 보고 건너뛴다).
             #   지우기가 안 되면 칸에 표시 파일(nobiped.txt)을 남겨 찾기 · 셈에서 빈 칸으로 알린다.
             'fn sjDropEmpty folder = (try ((dotNetClass "System.IO.Directory").Delete folder true) catch '
             f'(try ((dotNetClass "System.IO.File").WriteAllText (folder + "\\\\{NOBIPED_MARK}") "nobiped") catch ()))']
    for src, folder in jobs:
        lines.append(f'sjLog ("start " + {_q(src.name)})')
        lines.append(
            f'try (loadMaxFile {_q(src)} quiet:true useFileUnits:true; local com = sjFindBiped "{biped}"; '
            f'if com == undefined then (sjLog ("nobiped " + {_q(src)}); sjDropEmpty {_q(folder)}) '
            f'else (sjSaveMotion com {_q(folder)} true; sjLog ("ok " + {_q(src.name)}))) '
            f'catch (sjLog ("error " + {_q(src.name)} + " " + (getCurrentException() as string)))'
        )
        lines.append("resetMaxFile #noPrompt")
        lines.append("gc light:true")
    lines.append(")")
    return "\n".join(lines) + "\n"


COM_MATCH = r'''
-- ★ 11-04 현업 애니메이터: 「모션 들고 올 때 알아서 COM 위치를 기존 mesh 파일에 맞춰서」.
--   불러오기 전 COM 자리(앞뒤 · 좌우)와 발 높이를 적어 두고, 불러온 동작의 첫 프레임을 거기에 맞춘다.
--   높이는 COM 이 아니라 발로 맞춘다 — 첫 프레임이 웅크린 자세여도 몸이 뜨지 않게.
--   옮기기는 바이페드 Move All(키 전체를 한 번에) → 접기. 키를 새로 찍지 않는다. 안 되면 첫 프레임 키만 민다.
fn sjFootZ com t = (
  local z = 1e9
  for s in #(" L Foot", " R Foot") do (
    local n = getNodeByName (com.name + s) exact:true
    if n != undefined do z = amin z (at time t n.transform.pos.z)
  )
  if z > 1e8 then undefined else z
)
fn sjComMatch com S keepPos keepFoot = (
  local p = at time S com.transform.pos
  local fz = sjFootZ com S
  local dz = if keepFoot != undefined and fz != undefined then keepFoot - fz else 0.0
  local d = [keepPos.x - p.x, keepPos.y - p.y, dz]
  if (length d) < 0.0001 do return "COM 맞춤: 이미 맞음"
  local how = "Move All"
  try (
    -- 11-04 시험: 바이페드 COM 은 .position 이 없다(Unknown property) → move. Move All 켠 채 옮기면 0 · 50프레임이 똑같이 움직였다.
    -- ★ 그런데 동작을 입히고 구간을 바꾼 장면에서는 **두 배로** 옮겨졌다(2.06 을 옮기라 했는데 4.12). 까닭은 아직 모른다 —
    --   그래서 결과를 재서 맞춘다: 옮긴 뒤 실제로 간 만큼을 재고, 그 비율(얼마나 더 가나)로 남은 만큼을 다시 옮긴다. 세 번까지.
    local want = p + d
    local step = d
    for k = 1 to 3 while (length (want - (at time S com.transform.pos))) > 0.001 do (
      local before = at time S com.transform.pos
      com.controller.moveAllMode = true
      at time S (move com step)
      biped.collapseMoveAllMode com.controller
      com.controller.moveAllMode = false
      local got = (at time S com.transform.pos) - before
      local gain = if (length step) > 0.000001 then (dot got step) / (dot step step) else 1.0
      if gain < 0.1 do gain = 1.0
      step = (want - (at time S com.transform.pos)) / gain
    )
  ) catch (
    how = "첫 프레임 키"
    try (com.controller.moveAllMode = false) catch ()
    with animate on (at time S (biped.setTransform com #pos (p + d) true))
  )
  local p2 = at time S com.transform.pos
  local fz2 = sjFootZ com S
  "COM 맞춤(" + how + "): 수평 어긋남 " + ((distance [p2.x, p2.y, 0] [keepPos.x, keepPos.y, 0]) as string) + \
    " · 발 높이 어긋남 " + (if keepFoot != undefined and fz2 != undefined then (abs (fz2 - keepFoot)) as string else "-") + \
    " · 옮긴 거리 " + ((length d) as string)
)
'''


BODY_FIT = r'''
-- ★ 11-04 체형 보정(8등신 동작 → 3등신 캐릭터). 맥스 기본 키 맞춤(#retargetHeight · #retargetLimbSizes)은 각도를 그대로 둬서
--   2.1등신 캐릭터에서 팔이 큰 머리 뒤로 숨었다. 현업 애니메이터가 고른 판: 다리 보폭 0.5 · 위팔 벌림 35° · COM 맞춤(한 동작).
fn sjRotToward n target ang = (
  -- 위팔 길이 방향(row1)을 target 쪽으로 ang 도. 돌린 뒤 target 과의 내적이 커졌는지 재고, 아니면 반대로(회전 부호를 믿지 않는다).
  local cur = normalize n.transform.row1
  local t = normalize target
  local ax = cross cur t
  if (length ax) < 0.00001 do return 0
  ax = normalize ax
  local base = n.transform
  local d0 = dot cur t
  for sgn in #(1, -1) do (
    local r = (angleaxis (ang * sgn) ax) as matrix3
    local tm = copy base
    tm.row1 = base.row1 * r; tm.row2 = base.row2 * r; tm.row3 = base.row3 * r
    biped.setTransform n #rotation tm.rotation true
    if (dot (normalize n.transform.row1) t) > d0 then return sgn
    biped.setTransform n #rotation base.rotation true
  )
  0
)
fn sjKeyTimes ctrls S E = (
  -- 애니메이터가 찍은 키 자리만(구간 안). 11-04: 2프레임마다 찍던 초안은 키가 너무 촘촘해 받아서 다듬기 어렵다.
  local r = #()
  for c in ctrls where c != undefined do try (
    for i = 1 to c.keys.count do (local f = c.keys[i].time.frame as integer; if f >= S and f <= E do appendIfUnique r f)
  ) catch ()
  if r.count == 0 do r = #(S, E)
  sort r
)
fn sjBodyFit com S E stride spread = (
  -- 기존 키 자리에서만 고친다(키 개수 그대로). stride: 시작 자리 기준 몸통 이동 배율 · spread: 위팔을 몸 바깥쪽(골반 좌우 선)으로 벌리는 도.
  local pre = com.name
  local lua = getNodeByName (pre + " L UpperArm") exact:true
  local rua = getNodeByName (pre + " R UpperArm") exact:true
  local lt = getNodeByName (pre + " L Thigh") exact:true
  local rt = getNodeByName (pre + " R Thigh") exact:true
  local p0 = at time S com.transform.pos
  local nCom = 0
  local nArm = 0
  if stride != 1.0 do (
    local ts = sjKeyTimes #(com.controller.horizontal.controller, com.controller.vertical.controller) S E
    local pts = for f in ts collect (at time f com.transform.pos)
    with animate on (for i = 1 to ts.count do at time ts[i] (biped.setTransform com #pos (p0 + (pts[i] - p0) * stride) true))
    nCom = ts.count
  )
  if spread > 0 and lua != undefined and rua != undefined and lt != undefined and rt != undefined do (
    local ts = sjKeyTimes #(lua.controller, rua.controller) S E
    with animate on (for f in ts do at time f (
      local side = normalize (rt.transform.pos - lt.transform.pos)
      sjRotToward lua (-side) spread
      sjRotToward rua side spread
    ))
    nArm = ts.count
  )
  "체형 보정: 다리 보폭 " + (stride as string) + "배 · 위팔 벌림 " + (spread as string) + "° (원래 키 자리만 · 몸통 " + (nCom as string) + " · 팔 " + (nArm as string) + "곳)"
)
'''


FOOT_LOCK = r'''
-- ★ 11-12 현업 판정(발이 뜨고 앞뒤로 밀림 · 보폭 보정이 미끄러짐 21→49) · 공개 CMU 걷기 재현으로 뿌리 확인:
--   게임 모션의 발은 「땅에 고정」이 아니라 다리 각도로 받쳐 붙어 있다. 보폭 보정(몸통 이동만 줄임)과 첫끝 덮기(서 있는 자세를
--   발까지 통째로)가 그 균형을 깨 붙은 발을 끌었다(재현: 보폭 0.5 → 밀림 1.3 → 9.5 · 첫끝 → 시작 · 끝 2프레임에 한 걸음 11).
--   → 입힌 직후(보정 · 덮기 전) 발이 붙은 구간을 적어 두고, 다 고친 뒤 그 구간의 **원래 키 자리**에서 발을 그 자리로 되돌려
--     고정한다(스텝 키와 같은 효과 · 자유 키 그대로). 키를 새로 촘촘히 찍지 않는다(구간 처음 · 끝만 더할 수 있다).
fn sjFootSpans com S E = (
  -- 붙은 구간: 프레임 사이 수평 속도 < 키의 1% 이고 높이가 (그 발 최저 + 키의 3.2%) 아래인 프레임이 4개 이상 이어진 곳
  --   (11-12 맥스 · CMU 02_01 걷기 · 키 158 에서 다섯 구간을 정확히 잡은 값)
  local h = try (com.controller.height) catch (100.0)
  local spd = 0.01 * h
  local up = 0.032 * h
  local spans = #()
  for sfx in #(" L Foot", " R Foot") do (
    local n = getNodeByName (com.name + sfx) exact:true
    if n != undefined do (
      local zmin = 1e9
      for f = S to E do zmin = amin zmin (at time f n.transform.pos.z)
      local st = -1
      for f = S to E do (
        local p = at time f n.transform.pos
        local q = at time (if f < E then f + 1 else f - 1) n.transform.pos
        local ok = (distance [p.x, p.y, 0] [q.x, q.y, 0]) < spd and p.z < zmin + up
        if ok and st < 0 do st = f
        if (not ok or f == E) and st >= 0 do (
          local en = if ok then f else f - 1
          if en - st + 1 >= 4 do (
            local ts = sjKeyTimes #(n.controller) st en
            appendIfUnique ts st; appendIfUnique ts en; sort ts
            local zs = for t in ts collect (at time t n.transform.pos.z)
            local cx = 0.0; local cy = 0.0
            for t = st to en do (local pp = at time t n.transform.pos; cx += pp.x; cy += pp.y)
            local k = (en - st + 1) as float
            append spans #(n, st, en, ts, zs, [cx / k, cy / k, 0])
          )
          st = -1
        )
      )
    )
  )
  spans
)
fn sjFootLock com spans p0 stride = (
  local nKey = 0
  local keepT = sliderTime
  for sp in spans do (
    local tgt = [p0.x, p0.y, 0] + (sp[6] - [p0.x, p0.y, 0]) * stride
    for i = 1 to sp[4].count do (
      sliderTime = sp[4][i]
      with animate on (biped.setTransform sp[1] #pos [tgt.x, tgt.y, sp[5][i]] true)
      -- ★ 바이페드 「심은 키(setPlantedKey)」는 쓰지 않는다 — 11-12 맥스 실측에서 그 명령이 발을 다시 옮겨 고정 뒤 밀림이
      --   0.07 → 3.57, 뜸 2.3 → 5.7 로 나빠졌다. 원래 키 자리에서 발 위치만 되돌린다(자유 키 그대로 · 다듬기 쉽게).
      nKey += 1
    )
  )
  sliderTime = keepT
  local worst = 0.0
  for sp in spans do (
    local a = at time sp[2] sp[1].transform.pos
    for f = sp[2] to sp[3] do (local p = at time f sp[1].transform.pos; worst = amax worst (distance [p.x, p.y, 0] [a.x, a.y, 0]))
  )
  "발 고정: 붙은 구간 " + (spans.count as string) + " · 키 " + (nKey as string) + "곳 · 고정 뒤 밀림 최대 " + (formattedPrint worst format:".2f")
)
'''


POSE_FN = r'''
fn sjBones com = (
  -- 부모가 먼저 오게(부모 회전을 먼저 고쳐야 자식이 그 위에서 계산된다)
  local out = #()
  local q = #(com)
  while q.count > 0 do (
    local n = q[1]; deleteItem q 1
    if n != com and classof n.controller == BipSlave_Control do append out n
    for c in n.children do append q c
  )
  out
)
fn sjLocalQ n = (
  local tm = n.transform
  if n.parent != undefined do tm = tm * (inverse n.parent.transform)
  tm.rotation
)
fn sjQDot a b = a.x*b.x + a.y*b.y + a.z*b.z + a.w*b.w
fn sjCapture com = (
  -- 지금 시각의 자세: 뼈마다 부모 기준 회전 + COM 변환
  local bones = sjBones com
  #(bones, (for n in bones collect (sjLocalQ n)), com.transform)
)
fn sjBookend com cap S E = (
  -- ★ 11-05 현업 애니메이터: 「첫 번째, 마지막 포즈가 무조건 내가 지금 작업하는 캐릭터의 포즈」 — 찾은 모션을
  --   이식하는 캐릭터의 첫 포즈와 이어 준다. 입히기 전에 적어 둔 이 캐릭터의 자세를 첫 키 · 끝 키에 박는다.
  --   COM: 회전과 높이는 그 자세로, 수평은 첫 키는 원래 자리 · 끝 키는 동작이 간 곳 그대로.
  local bones = cap[1]
  local gap = 0.0
  with animate on (
    for f in #(S, E) do at time f (
      local pe = com.transform.pos
      local c0 = cap[3]
      biped.setTransform com #rotation c0.rotation true
      biped.setTransform com #pos (if f == S then c0.pos else [pe.x, pe.y, c0.pos.z]) true
      for i = 1 to bones.count where isValidNode bones[i] do (
        local n = bones[i]
        local tm = cap[2][i] as matrix3
        if n.parent != undefined do tm = tm * n.parent.transform
        biped.setTransform n #rotation tm.rotation true
      )
    )
  )
  for f in #(S, E) do for i = 1 to bones.count where isValidNode bones[i] do (
    local q = at time f (sjLocalQ bones[i])
    gap = amax gap (1.0 - abs (sjQDot q cap[2][i]))
  )
  "첫 · 끝 = 이 캐릭터 포즈(어긋남 " + (gap as string) + ")"
)
'''

BLEND = r'''
-- ★ 11-05 섞기(현업 애니메이터 흐름: 비슷한 것 찾기 → 섞기, 비율은 사람). A 를 입힌 뒤 B 를 w 만큼 섞는다.
--   시간은 길이 비율로 맞춘다(A 의 u 지점 = B 의 u 지점). 팔다리는 부모 기준 회전을 slerp, COM 은 시작 자리 기준 이동량을 섞는다.
--   키는 A 의 원래 키 자리에서만 고친다(키 개수 그대로 — 받아서 다듬기 쉽게).
fn sjSample com bones S E = (
  -- 정수 프레임마다 COM 위치 · 회전과 뼈마다 부모 기준 회전
  local fr = #()
  for f = S to E do at time f (
    append fr #(com.transform.pos, com.transform.rotation, (for b in bones collect (sjLocalQ b)))
  )
  fr
)
fn sjBlend com bipB w SB EB = (
  local bones = sjBones com
  local S = animationRange.start.frame as integer
  local E = animationRange.end.frame as integer
  biped.saveBipFile com.controller (sysInfo.tempdir + "sonjari_blend_A.bip")
  -- B 를 읽어 표본을 뜬다. loadBipFile 은 재생 구간을 안 바꾼다(11-03) → B 의 구간은 창고 기록에서 받는다(없으면 COM 키 처음~끝)
  biped.loadBipFile com.controller bipB
  if SB < 0 or EB <= SB do (
    local kt = sjKeyTimes #(com.controller.horizontal.controller, com.controller.vertical.controller) -100000 100000
    SB = kt[1]; EB = kt[kt.count]
    if EB <= SB do EB = SB + 1
  )
  local smB = sjSample com bones SB EB
  -- A 를 다시 입히고 같은 구간으로
  biped.loadBipFile com.controller (sysInfo.tempdir + "sonjari_blend_A.bip")
  animationRange = interval S E
  local pA0 = at time S com.transform.pos
  local pB0 = smB[1][1]
  -- ★ 11-06 현업 애니메이터 판정: 반반 섞기에서 73프레임부터 COM 이 180° 돌아 몸 전체가 뒤돌았다(맥스 2026).
  --   위치는 시작 자리를 빼고 섞었는데 회전은 월드 방향 그대로 slerp 했다 — A · B 가 처음부터 다른 쪽을 보면 「한가운데」가 엉뚱하고,
  --   반대에 가까우면 부호 보정이 키마다 다른 쪽을 골라 튄다. → B 동작 전체를 「B 시작 방향 → A 시작 방향」(Y)만큼 돌려 맞춘 뒤 섞는다.
  --   Y = inverse(B 시작) * A 시작(행 벡터: 방향 * Y 는 월드에서 돌림). B 의 이동량도 같은 Y 로 돌린다.
  local Y = inverse ((smB[1][2]) as matrix3) * ((at time S com.transform.rotation) as matrix3)
  local span = amax 1 (E - S)
  local nB = smB.count
  fn pick sm u n = sm[amax 1 (amin n ((1 + (u * (n - 1))) as integer))]
  local nCom = 0
  local nBone = 0
  local rotNote = ""
  with animate on (
    -- COM: 이동량 · 회전
    local ts = sjKeyTimes #(com.controller.horizontal.controller, com.controller.vertical.controller, com.controller.turning.controller) S E
    -- ★ 11-06 맥스 실측(현업 판정 재현): A · B 둘 다 몸을 여러 바퀴 도는 공격이라 프레임마다 「가까운 쪽 slerp」를 하면
    --   두 방향 차가 180° 를 넘는 순간 가까운 쪽이 반대편으로 바뀌어 몸이 홱 뒤돈다(반반 판 69~73프레임).
    --   → A 에서 B 까지 돌 각(축 · 각)을 키마다 **이어서** 따라간다(축이 뒤집히면 둘 다 뒤집고, 각은 앞 키에서 ±180° 안으로 펼친다).
    --   ★ 따라가기는 **프레임마다** 한다 — 키 자리에서만 하면 키 사이에 180° 넘게 돌아(이 동작은 한 프레임 86° 까지) 방향을 헷갈려
    --     한 바퀴를 잘못 세고, 그 절반(180°)만큼 몸이 돌았다(11-06 맥스 재현 · 32~36프레임). 키 자리 값은 그 표에서 꺼낸다.
    local prevAx = undefined
    local prevAng = 0.0
    local dAng = #()
    local dAx = #()
    for f = S to E do (
      local u = (f - S) as float / span
      local b = pick smB u nB
      local Ra = (at time f com.transform.rotation) as matrix3
      local Rb = (b[2] as matrix3) * Y
      local aa = ((inverse Ra) * Rb).rotation as angleaxis
      local ax = aa.axis
      local ang = aa.angle
      if prevAx != undefined and (dot ax prevAx) < 0 do (ax = -ax; ang = -ang)
      if prevAx != undefined do (
        while ang - prevAng > 180.0 do ang -= 360.0
        while ang - prevAng < -180.0 do ang += 360.0
      )
      prevAx = ax
      prevAng = ang
      append dAng ang
      append dAx ax
    )
    -- ★ 두 동작의 몸 방향 차가 끝까지 120° 안이면 섞고, 넘으면 **몸 방향은 A 그대로**(팔다리 · 이동만 섞는다). 서로 다르게 도는
    --   두 공격의 방향을 반반 섞는 데는 정답이 없다 — 짧은 쪽을 따르면 홱 뒤돌고(현업 판정), 이어서 따르면 반 바퀴 돌아간 채로 간다(11-06 재현).
    local maxGap = 0.0
    for a in dAng do maxGap = amax maxGap (abs a)
    local fullB = w >= 0.999                       -- 100% 는 「B 그대로」 — 헷갈릴 것이 없다
    local rotW = if maxGap <= 120.0 or fullB then w else 0.0
    rotNote = if rotW == 0.0 and w > 0 then (" · 몸 방향은 A 그대로(두 동작 방향 차 최대 " + ((maxGap as integer) as string) + "°)") else ""
    local plan = for f in ts collect (
      local u = (f - S) as float / span
      local b = pick smB u nB
      local pa = at time f com.transform.pos
      local Ra = (at time f com.transform.rotation) as matrix3
      local k = f - S + 1
      local Rw = if fullB then ((b[2] as matrix3) * Y) else (Ra * ((angleaxis (dAng[k] * rotW) dAx[k]) as matrix3))
      #(f, pA0 + ((pa - pA0) * (1 - w)) + (((b[1] - pB0) * Y) * w), Rw.rotation)
    )
    for p in plan do at time p[1] (biped.setTransform com #pos p[2] true; biped.setTransform com #rotation p[3] true)
    nCom = plan.count
    -- 뼈: 부모 기준 회전
    for i = 1 to bones.count do (
      local n = bones[i]
      local kt = sjKeyTimes #(n.controller) S E
      for f in kt do at time f (
        local u = (f - S) as float / span
        local qb = (pick smB u nB)[3][i]
        local qa = sjLocalQ n
        if (sjQDot qa qb) < 0 do qb = quat -qb.x -qb.y -qb.z -qb.w
        local q = slerp qa qb w
        local tm = q as matrix3
        if n.parent != undefined do tm = tm * n.parent.transform
        biped.setTransform n #rotation tm.rotation true
        nBone += 1
      )
    )
  )
  -- ★ 11-05 현업 애니메이터: 「마지막 포즈는 항상 맨 첫 번째 포즈여야 해」 — 섞으면 끝이 처음과 어긋나 다음 동작으로 이을 때 튄다.
  --   끝 프레임에 첫 프레임 자세를 그대로 박는다: 뼈는 부모 기준 회전, COM 은 회전과 높이(수평 자리는 그 동작이 간 곳 그대로).
  "섞기: B " + ((w * 100) as integer) as string + "% (원래 키 자리만 · 몸통 " + (nCom as string) + " · 뼈 " + (nBone as string) + "곳)" + rotNote
)
'''


# ── 메인 키포즈만 남기기(11-18 현업 사용기 요청 1) ───────────────────────────────────────
# ★ 까닭: 입힌 동작은 프레임마다 키가 찍혀 와서 「첫 · 끝 키를 맞췄는데도 이어지는 포즈가 부자연스럽다 — 메인 키포즈만 남겨야 자연스럽다」.
#   그날은 클로드가 맥스 스크립트로 손수 26프레임 중 0 · 4 · 6 · 13 · 18 · 23 · 26 만 남겼다(24줄 27키 → 7키).
#   (a) 사람이 프레임 목록을 주면 그 자리만 남기고 나머지 키를 지운다(첫 · 끝은 늘 남긴다 — 첫끝 = 이 캐릭터 포즈).
#   (b) 목록이 없으면 지우지 않는다. 맥스가 프레임별 움직임 양 표를 쓰고, 손자리가 「움직임이 멈추는」 프레임을 후보로 고른다 — 사람이 고른다.

def keep_frames(keep: Sequence[Any], start: int | None = None, end: int | None = None) -> dict[str, Any]:
    """남길 키 프레임 정리: 정수로 · 겹친 것 빼고 · 차례로. 구간을 알면 구간 밖은 빼서 알리고 첫 · 끝을 더한다."""
    frames: list[int] = []
    bad: list[str] = []
    for v in keep or []:
        try:
            f = int(round(float(v)))
        except (TypeError, ValueError):
            bad.append(str(v))
            continue
        frames.append(f)
    out_of_range: list[int] = []
    added: list[int] = []
    if start is not None and end is not None and end > start:
        out_of_range = sorted({f for f in frames if f < start or f > end})
        frames = [f for f in frames if start <= f <= end]
        for f in (start, end):
            if f not in frames:
                frames.append(f)
                added.append(f)
    return {"keep": sorted(set(frames)), "out_of_range": out_of_range, "added_ends": added, "not_numbers": bad}


def read_motion_amount(path: Path) -> list[tuple[int, float]]:
    """맥스가 쓴 움직임 양 표(줄마다 「프레임 양」) → [(프레임, 양)]. 못 읽는 줄은 건너뛴다."""
    rows: list[tuple[int, float]] = []
    if not path.is_file():
        return rows
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return rows
    for line in text.splitlines():
        parts_ = line.split()
        if len(parts_) != 2:
            continue
        try:
            rows.append((int(float(parts_[0])), float(parts_[1])))
        except ValueError:
            continue
    rows.sort()
    return rows


def keypose_candidates(rows: Sequence[tuple[int, float]], *, below: float = 1.0) -> dict[str, Any]:
    """움직임이 멈추는 프레임 후보: 첫 · 끝 + 앞뒤보다 움직임이 작은 프레임(골짜기) 중 중앙값 × below 이하.

    멈춘 구간이 여러 프레임이면(같은 값이 이어지면) 그 구간의 처음과 끝이 후보다 — 애니메이터는 멈춤의 시작 · 끝을 다 키로 둔다.
    고르기는 사람이 한다(자동으로 지우지 않는다). 값은 바이페드 키(높이)로 나눈 상대 양이다.
    """
    rows = sorted((int(f), float(a)) for f, a in rows)
    if not rows:
        return {"candidates": [], "threshold": None}
    amounts = sorted(a for _f, a in rows)
    mid = len(amounts) // 2
    median = amounts[mid] if len(amounts) % 2 else (amounts[mid - 1] + amounts[mid]) / 2
    thr = median * below
    cands = {rows[0][0], rows[-1][0]}
    for i in range(1, len(rows) - 1):
        a = rows[i][1]
        p, n = rows[i - 1][1], rows[i + 1][1]
        if a <= p and a <= n and (a < p or a < n) and a <= thr:
            cands.add(rows[i][0])
    return {"candidates": sorted(cands), "threshold": round(thr, 5), "median": round(median, 5)}


KEY_TRIM = r'''
-- ★ 11-18 메인 키포즈만 남기기. 바이페드 키 자리는 sjKeyTimes 와 같은 꼴(c.keys[i].time)로 읽고, 지우기는 엇박자 쓰기(maxscript.py)처럼
--   뒤에서부터 deleteKey. ★ 바이페드 하위 컨트롤러에서 deleteKey 가 먹는지는 실제 맥스로 확인 전 — 그래서 지운 뒤 키 수를 다시 세어 결과에 쓴다.
fn sjBipCtrls com = (
  local cs = #(com.controller.horizontal.controller, com.controller.vertical.controller, com.controller.turning.controller)
  for n in (sjBones com) do append cs n.controller
  cs
)
fn sjCountKeys cs = (
  local k = 0
  for c in cs where c != undefined do try (k += c.keys.count) catch ()
  k
)
fn sjTrimKeys com keep S E = (
  appendIfUnique keep S; appendIfUnique keep E
  local cs = sjBipCtrls com
  local before = sjCountKeys cs
  local failed = 0
  for c in cs where c != undefined do try (
    for i = c.keys.count to 1 by -1 do (
      local f = c.keys[i].time.frame as integer
      if f >= S and f <= E and (findItem keep f) == 0 do deleteKey c i
    )
  ) catch (failed += 1)
  local after = sjCountKeys cs
  local empty = #()
  for f in keep do (
    local has = false
    for c in cs where c != undefined and not has do try (for i = 1 to c.keys.count while not has do if (c.keys[i].time.frame as integer) == f do has = true) catch ()
    if not has do append empty f
  )
  sort keep
  "키포즈만 남김: " + (keep as string) + " · 키 " + (before as string) + " → " + (after as string) + \
    (if empty.count > 0 then (" · 키가 없던 자리 " + (empty as string)) else "") + \
    (if failed > 0 then (" · 못 지운 컨트롤러 " + (failed as string) + "개 — 맥스에서 확인") else "") + \
    (if after >= before and before > keep.count then " · ★ 키 수가 안 줄었다 — 지우기가 안 먹은 것 같다(확인 필요)" else "")
)
fn sjMotionAmount com S E outPath = (
  -- 프레임마다 손 · 발 · 머리 · COM 의 빠르기(앞뒤 프레임 사이 거리 ÷ 프레임 수)의 합 ÷ 바이페드 키(height).
  -- 사람이 키포즈를 고를 표다(장면은 안 바뀐다 · 위치만 읽는다).
  local tips = for o in objects where (classof o.controller == BipSlave_Control) and \
      (matchPattern o.name pattern:"*Hand" or matchPattern o.name pattern:"*Foot" or matchPattern o.name pattern:"*Head") collect o
  append tips com
  local bh = try (com.controller.height) catch (0.0)
  if bh < 0.001 do bh = 100.0
  local ss = stringStream ""
  for f = S to E do (
    local a = amax S (f - 1)
    local b = amin E (f + 1)
    local d = 0.0
    if b > a do for t in tips do d += (distance (at time a t.transform.pos) (at time b t.transform.pos)) / (b - a)
    format "% %\n" f (d / bh) to:ss
  )
  (dotNetClass "System.IO.File").WriteAllText outPath (ss as string)
  "움직임 양 표: " + ((E - S + 1) as string) + "프레임"
)
'''


# ── 발 구간 고정 · 몸만 옮기기 · COM 앞섬 표(11-20 현업 사용기 덧붙임 ①②③) ──────────────────────────
# ★ 까닭(11-20): 입힌 26프레임 동작의 4프레임에서 COM 이 두 발 중간보다 약 24 앞으로 쏠려 보였다.
#   COM 키만 뒤로 10 밀었더니 발이 같이 끌려와 쏠림 그대로 → COM 16 뒤로 + 두 발 4프레임 원위치로 약 8 →
#   **두 발을 0프레임 위치 · 회전 그대로 0~4프레임에 유지**하니 약 1 이 되어 사람이 「맞다」고 판정했다.
#   ① hold_feet: 구간 [a, b] 동안 두 발을 a 프레임의 월드 위치 · 회전으로 고정(그 구간의 원래 키 자리 + a · b).
#   ② com_shift: 구간의 COM 키만 옮기고, 옮기기 전에 적어 둔 두 발의 월드 위치 · 회전으로 되돌린다(발이 끌려오지 않게).
#      「뒤로」는 발뒤꿈치 → 발끝(Foot → Toe0) 방향의 반대 — 균형 점검(balance_check ①)과 같은 앞 방향.
#   ③ COM 앞섬: 프레임마다 COM 이 두 발 중간보다 앞 방향으로 얼마나 나가 있나(+앞 · -뒤). 읽기만 한다.
#   ★ 바이페드 발에 월드 회전을 박는 것(biped.setTransform #rotation)이 사람이 손으로 한 「회전 그대로」와 같은지는 실제 맥스 확인 전 —
#     그래서 고친 뒤 발이 기준에서 얼마나 어긋나는지를 다시 재어 결과에 쓴다.

def frame_spans(raw: Any, start: int | None = None, end: int | None = None, *, name: str = "hold_feet") -> list[tuple[int, int]]:
    """[[a, b], …] → [(a, b)] · 정수로 · a ≤ b · 구간을 알면 그 안이어야 한다. 틀리면 ValueError(일부만 하지 않는다)."""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{name} 는 [[시작, 끝], …] 목록으로(예: [[0, 4]])")
    if len(raw) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw):
        raw = [raw]                                           # [0, 4] 하나만 준 것도 받는다
    out: list[tuple[int, int]] = []
    for sp in raw:
        if not isinstance(sp, (list, tuple)) or len(sp) != 2 or any(isinstance(v, bool) for v in sp):
            raise ValueError(f"{name} 의 구간은 [시작, 끝] 두 숫자로 — 받은 것: {sp!r}")
        try:
            a, b = (int(round(float(v))) for v in sp)
        except (TypeError, ValueError):
            raise ValueError(f"{name} 에 숫자가 아닌 것: {sp!r}") from None
        if a > b:
            raise ValueError(f"{name} 구간 {a}~{b}: 시작이 끝보다 크다")
        if start is not None and end is not None and (a < start or b > end):
            raise ValueError(f"{name} 구간 {a}~{b} 가 동작 구간 {start}~{end} 밖이다")
        out.append((a, b))
    return out


def com_shifts(raw: Any, start: int | None = None, end: int | None = None) -> list[dict[str, Any]]:
    """[{from, to, back?, move?}, …] → 정리한 목록. back = 발 앞 방향의 반대로 옮길 거리(음수면 앞으로) · move = 월드 [x, y, z]."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError('com_shift 는 [{from, to, back 또는 move}, …] 로(예: [{"from": 4, "to": 4, "back": 16}])')
    out: list[dict[str, Any]] = []
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError(f"com_shift 의 한 칸은 from · to · back(또는 move) 로 — 받은 것: {it!r}")
        a = it.get("from")
        b = it.get("to", a)
        (span,) = frame_spans([[a, b]], start, end, name="com_shift")
        try:
            back = float(it.get("back") or 0.0)
            mv = [float(v) for v in (it.get("move") or [0, 0, 0])]
        except (TypeError, ValueError):
            raise ValueError(f"com_shift 의 back · move 는 숫자로 — 받은 것: {it!r}") from None
        if len(mv) != 3:
            raise ValueError("com_shift 의 move 는 [x, y, z] 세 숫자")
        if back == 0.0 and not any(mv):
            raise ValueError(f"com_shift {span[0]}~{span[1]}: 옮길 거리(back 또는 move)가 없다")
        out.append({"from": span[0], "to": span[1], "back": back, "move": mv})
    return out


FEET_HOLD = r'''
-- ★ 11-20 발 구간 고정 · 몸만 옮기기 · COM 앞섬 표(현업 사용기 덧붙임 ①②③)
fn sjFootNodes com = (
  local r = #()
  for s in #(" L Foot", " R Foot") do (local n = getNodeByName (com.name + s) exact:true; if n != undefined do append r n)
  r
)
fn sjSetWorld n tm = (
  biped.setTransform n #rotation tm.rotation true
  biped.setTransform n #pos tm.pos true
)
fn sjSpanTimes ctrls a b = (
  local ts = sjKeyTimes ctrls a b
  appendIfUnique ts a; appendIfUnique ts b
  sort ts
)
fn sjFootDir com t = (
  -- 앞 방향: 두 발의 발뒤꿈치 → 발끝(Foot → Toe0) 수평 방향 평균(balance_check ① 과 같은 기준). 못 구하면 undefined
  local ax = [0, 0, 0]
  for s in #(" L", " R") do (
    local f = getNodeByName (com.name + s + " Foot") exact:true
    local o = getNodeByName (com.name + s + " Toe0") exact:true
    if f != undefined and o != undefined do (
      local d = at time t (o.transform.pos - f.transform.pos)
      d = [d.x, d.y, 0]
      if (length d) > 0.0001 do ax += normalize d
    )
  )
  if (length ax) < 0.0001 then undefined else normalize ax
)
fn sjFeetDrift feet ts refs = (
  local w = 0.0
  for k = 1 to ts.count do for i = 1 to feet.count do w = amax w (distance (at time ts[k] feet[i].transform.pos) refs[k][i].pos)
  w
)
fn sjHoldFeet com a b = (
  local feet = sjFootNodes com
  if feet.count == 0 do return ("발 구간 고정 " + (a as string) + "~" + (b as string) + ": 발을 못 찾음 — 안 함")
  -- ★ 11-23 맥스 실측(CMU 걷기 · 0~10): 원래 키 자리에만 박으니 키 사이에서 오른발이 6.73 샜다 → 구간의 모든 프레임에 박는다
  --   (고정 구간은 짧다 — 키가 촘촘해지면 keep_keys 로 다시 줄인다)
  local ts = for f = a to b collect f
  local ref = for n in feet collect (at time a n.transform)
  local keepT = sliderTime
  for t in ts do (
    sliderTime = t
    with animate on (for i = 1 to feet.count do sjSetWorld feet[i] ref[i])
  )
  sliderTime = keepT
  local allF = for f = a to b collect f
  local refs = for f in allF collect ref
  -- ★ 11-23 맥스 실측: 걷는 동작에 0~10 고정 → 오른발 6.73 밀림 = 엉덩이 → 발 자리(35.6)가 다리 길이(28.9)를 넘은 양.
  --   키는 다 박혔는데 다리가 안 닿는 것이다 → 결과에 그 까닭을 같이 적는다(사람이 「고정이 안 먹었다」로 읽지 않게).
  local short = 0.0
  for i = 1 to feet.count do (
    local th = getNodeByName (substituteString feet[i].name " Foot" " Thigh") exact:true
    local ca = getNodeByName (substituteString feet[i].name " Foot" " Calf") exact:true
    if th != undefined and ca != undefined do (
      local leg = at time a ((distance th.transform.pos ca.transform.pos) + (distance ca.transform.pos feet[i].transform.pos))
      for f in allF do short = amax short ((at time f (distance th.transform.pos ref[i].pos)) - leg)
    )
  )
  "발 구간 고정 " + (a as string) + "~" + (b as string) + "(" + (a as string) + "프레임 위치 · 회전): 키 " + (ts.count as string) + \
    "곳 · 기준에서 어긋남 최대 " + (formattedPrint (sjFeetDrift feet allF refs) format:".2f") + \
    (if short > 0.05 then (" · ★ 다리가 발 자리에 안 닿음(최대 " + (formattedPrint short format:".2f") + \
      " 모자람) — 이 구간에 몸이 너무 멀리 간다. 구간을 줄이거나 com_shift 로 몸을 당겨라") else "")
)
fn sjComShift com a b mv back = (
  local feet = sjFootNodes com
  local cc = #(com.controller.horizontal.controller, com.controller.vertical.controller)
  local cts = sjSpanTimes cc a b
  local ts = for f = a to b collect f       -- 발은 구간 모든 프레임에서 되돌린다(키 사이로 새지 않게 · 11-23 실측)
  local saved = for t in ts collect (for n in feet collect (at time t n.transform))
  local keepT = sliderTime
  local noDir = 0
  for t in cts do (
    sliderTime = t
    local d = mv
    if back != 0.0 do (
      local ax = sjFootDir com t
      if ax == undefined then noDir += 1 else d = d + ax * (0.0 - back)
    )
    with animate on (biped.setTransform com #pos (com.transform.pos + d) true)
  )
  for k = 1 to ts.count do (
    sliderTime = ts[k]
    with animate on (for i = 1 to feet.count do sjSetWorld feet[i] saved[k][i])
  )
  sliderTime = keepT
  "COM 옮김 " + (a as string) + "~" + (b as string) + "(뒤로 " + (back as string) + " · 더한 " + (mv as string) + "): COM 키 " + \
    (cts.count as string) + "곳 · 발 되돌린 자리 " + (ts.count as string) + " · 발 어긋남 최대 " + \
    (formattedPrint (sjFeetDrift feet ts saved) format:".2f") + \
    (if noDir > 0 then (" · ★ 앞 방향(발끝)을 못 구해 뒤로 옮기기를 건너뛴 키 " + (noDir as string) + "곳") else "")
)
fn sjComLead com S E = (
  -- 읽기만: 프레임마다 COM 이 두 발 중간보다 앞 방향(+) · 뒤(-)로 얼마나 나가 있나
  local feet = sjFootNodes com
  if feet.count < 2 do return "COM 앞섬: 두 발을 못 찾음"
  local ss = stringStream ""
  local worst = 0.0
  local wf = S
  local n = 0
  for f = S to E do (
    local ax = sjFootDir com f
    if ax != undefined do (
      local mid = at time f ((feet[1].transform.pos + feet[2].transform.pos) / 2)
      local c = at time f com.transform.pos
      local v = dot [c.x - mid.x, c.y - mid.y, 0] ax
      n += 1
      if (abs v) > (abs worst) do (worst = v; wf = f)
      if (E - S) <= 60 do format " %:%" f (formattedPrint v format:".1f") to:ss
    )
  )
  if n == 0 do return "COM 앞섬: 발끝(Toe0)을 못 찾아 앞 방향을 모름"
  "COM 앞섬(두 발 중간 기준 · +앞 -뒤): 최대 " + (formattedPrint worst format:".1f") + "(" + (wf as string) + "프레임)" + \
    (if (E - S) <= 60 then (" · 프레임별" + (ss as string)) else " · 프레임이 많아 표는 생략(anim_balance_check 로)")
)
'''


OUT_KEYS = r'''
-- ★ 11-26 창고 80번(현업 판정 11-25): 원본 장면의 구간 밖 키(−30 프레임)가 .bip 에 같이 담겨, 입히고 구간을 맞춘 뒤에도 남았다.
--   입히기는 원본 그대로가 원칙이라 지우지 않는다 — COM(수직 · 수평 · 회전)과 Spine~Head 의 구간 밖 키를 세어 알리기만 한다.
fn sjOutKeys com S E = (
  local cs = #(#("COM 수직", com.controller.vertical.controller), #("COM 수평", com.controller.horizontal.controller), \
               #("COM 회전", com.controller.turning.controller))
  for nm in #("Spine", "Spine1", "Neck", "Head") do (
    local n = getNodeByName (com.name + " " + nm) exact:true
    if n != undefined do append cs #(nm, n.controller)
  )
  local total = 0
  local parts = ""
  for c in cs do (
    local fr = #()
    try (for k in c[2].keys do (local f = k.time.frame as integer; if f < S or f > E do append fr f)) catch ()
    if fr.count > 0 do (total += fr.count; parts += " " + c[1] + (fr as string))
  )
  if total == 0 then "구간 밖 키 없음" else \
    ("참고: 구간(" + (S as string) + "~" + (E as string) + ") 밖 키 " + (total as string) + "개 —" + parts + \
     " · 원본 장면에서 온 키(지우지 않았다 · 키 정렬 · 점검은 구간 안만 본다)")
)
'''


def apply_script(bip: Path, biped: str = "", label: str = "", frames: tuple[int, int] | None = None,
                 *, match_height: bool = True, stride: float = 1.0, arm_spread: float = 0.0,
                 blend_bip: Path | None = None, blend: float = 0.0,
                 blend_frames: tuple[int, int] | None = None, bookend: bool = True, foot_lock: bool = True,
                 keep_keys: Sequence[int] | None = None, amount_path: Path | None = None, raw: bool = False,
                 backup: Path | None = None, hold_feet: Sequence[tuple[int, int]] | None = None,
                 com_shift: Sequence[dict[str, Any]] | None = None, com_report: bool = False) -> str:
    """지금 장면의 바이페드에 .bip 를 입힌다. 입히기 전에 holdMaxFile — 맘에 안 들면 편집 › 가져오기(Fetch)로 되돌린다.

    11-03 시험: loadBipFile 은 시간 구간을 바꾸지 않는다(78프레임 공격을 120프레임 대기 장면에 입히니 0~120 그대로) →
    창고에 적힌 구간으로 맞춘다. 그리고 키가 정말 바뀌었는지 손 · 발 위치를 입히기 전후로 대 본 결과를 같이 돌려준다.

    11-19 raw: 현업 원칙 「원본 .bip 를 그대로 입힌다 — 무게중심 맞춤 · 첫끝 덮기가 발을 틀어지게 했다」(lab 11-12 · 11-19 시험).
    raw=True 면 무게중심 맞춤 · 첫끝 덮기 · 발 고정 · 체형 보정을 모두 건너뛴다(키 높이 맞춤 #retargetHeight 만 남김).

    11-18: keep_keys(프레임 목록)를 주면 다 입힌 뒤(첫끝 · 발 고정까지) 그 자리 키만 남긴다. amount_path 를 주면 지우기 전에
    프레임별 움직임 양 표를 쓴다(키포즈 후보 고르기용 — keypose_candidates).

    11-20: com_shift(몸만 옮기고 발은 되돌림) → hold_feet(구간 동안 두 발 고정)는 발 고정 뒤 · 키 남기기 전에,
    com_report(COM 앞섬 표)는 맨 끝(키를 지운 뒤 모양)에. 앞의 둘은 사람이 콕 집어 준 손질이라 raw 여도 한다.
    """
    if raw:
        bookend, foot_lock, stride, arm_spread, blend_bip = False, False, 1.0, 0.0, None
    rng = (f'  animationRange = interval {int(frames[0])} {int(frames[1])}\n' if frames and frames[1] > frames[0] else "")
    stride = max(0.1, min(float(stride or 1.0), 2.0))
    arm_spread = max(0.0, min(float(arm_spread or 0.0), 60.0))
    load_opts = " #retargetHeight" if match_height else ""
    fit = ""
    if stride != 1.0 or arm_spread > 0:
        fit = (f'  local fitNote = sjBodyFit com (animationRange.start.frame as integer) (animationRange.end.frame as integer) '
               f'{stride:.3f} {arm_spread:.1f}\n')
    else:
        fit = '  local fitNote = "체형 보정 없음"\n'
    blend = max(0.0, min(float(blend or 0.0), 1.0))
    blending = blend_bip is not None and blend > 0
    # 발 고정(11-12): 붙은 구간은 섞은 뒤 · 보정 전에 찾는다(보정 · 첫끝 덮기가 발을 끄는 것을 되돌리려고)
    spans = ('  local footSpans = sjFootSpans com (animationRange.start.frame as integer) (animationRange.end.frame as integer)\n'
             '  local footP0 = at time animationRange.start com.transform.pos\n') if foot_lock else ""
    fit = spans + fit
    if blending:
        # 섞기는 체형 보정 전에 — 섞은 동작 위에 이 캐릭터 몸을 맞춘다
        sb, eb = (int(blend_frames[0]), int(blend_frames[1])) if blend_frames else (-1, -1)
        fit = (f'  local blendNote = sjBlend com {_q(blend_bip)} {blend:.3f} {sb} {eb}\n' + fit +
               '  fitNote = blendNote + " · " + fitNote\n')
    if bookend:
        fit += ('  fitNote = fitNote + " · " + (sjBookend com cap (animationRange.start.frame as integer) '
                '(animationRange.end.frame as integer))\n')
    if foot_lock:
        fit += f'  fitNote = fitNote + " · " + (sjFootLock com footSpans footP0 {stride:.3f})\n'
    rng_s, rng_e = "(animationRange.start.frame as integer)", "(animationRange.end.frame as integer)"
    for sh in com_shift or []:
        mv = "[" + ", ".join(f"{float(v):.3f}" for v in sh["move"]) + "]"
        fit += f'  fitNote = fitNote + " · " + (sjComShift com {int(sh["from"])} {int(sh["to"])} {mv} {float(sh["back"]):.3f})\n'
    for a, b in hold_feet or []:
        fit += f'  fitNote = fitNote + " · " + (sjHoldFeet com {int(a)} {int(b)})\n'
    if amount_path is not None:
        # 표는 키를 지우기 전 — 입힌 그대로의 움직임에서 고르게
        fit += f'  fitNote = fitNote + " · " + (sjMotionAmount com {rng_s} {rng_e} {_q(amount_path)})\n'
    trimming = keep_keys is not None and len(keep_keys) > 0
    if trimming:
        arr = "#(" + ", ".join(str(int(f)) for f in sorted(set(int(f) for f in keep_keys))) + ")"
        fit += f'  fitNote = fitNote + " · " + (sjTrimKeys com {arr} {rng_s} {rng_e})\n'
    if com_report:
        fit += f'  fitNote = fitNote + " · " + (sjComLead com {rng_s} {rng_e})\n'
    feet_tools = bool(com_shift or hold_feet or com_report)
    return (
        "-- 손자리 애니메이터 팩: 창고 동작 입히기(입히기 전 장면을 보관(Hold)한다)\n(\n" + _FIND_BIPED + COM_MATCH + BODY_FIT + (FOOT_LOCK if foot_lock else "") + POSE_FN + (BLEND if blending else "") +
        (KEY_TRIM if (trimming or amount_path is not None) else "") +
        (FEET_HOLD if feet_tools else "") +
        OUT_KEYS +
        r'''fn sjProbe = (
  local pts = #()
  for o in objects where (classof o.controller == BipSlave_Control) and (matchPattern o.name pattern:"*Hand" or matchPattern o.name pattern:"*Foot") do (
    local S = animationRange.start.frame as integer
    local E = animationRange.end.frame as integer
    for f in #(S, (S + E) / 2, E) do append pts (at time f o.transform.pos)
  )
  pts
)
''' +
        f'local com = sjFindBiped "{biped}"\n'
        f'if com == undefined then "sonjari: no biped — 바이페드(COM)를 못 찾았다" else (\n'
        f'  local before = sjProbe()\n'
        f'  local S0 = animationRange.start.frame as integer\n'
        f'  local keepPos = at time S0 com.transform.pos\n'
        f'  local keepFoot = sjFootZ com S0\n'
        f'  local cap = at time S0 (sjCapture com)\n'
        + (f'  local bkPath = "{str(backup).replace(chr(92), "/").replace(chr(34), "")}"\n'
         f'  local bkNote = if (try (saveMaxFile bkPath useNewFile:false quiet:true) catch (false)) == false then "복사본 저장 실패" else ("복사본: " + bkPath)\n'
         if backup is not None else f'  local bkNote = "복사본 없음"\n') +
        f'  holdMaxFile()\n'
        f'  biped.loadBipFile com.controller {_q(bip)}{load_opts}\n' + rng +
        f'  local outNote = sjOutKeys com (animationRange.start.frame as integer) (animationRange.end.frame as integer)\n' +
        (f'  local comNote = "원본 그대로(무게중심 맞춤 · 첫끝 덮기 · 발 고정 안 함)"\n' if raw else
         f'  local comNote = sjComMatch com (animationRange.start.frame as integer) keepPos keepFoot\n') + fit +
        f'  local after = sjProbe()\n'
        f'  local moved = 0.0\n'
        f'  for i = 1 to (amin before.count after.count) do moved = amax moved (distance before[i] after[i])\n'
        # 11-04: 「바뀜」 기준을 장면 단위 0.5 로 박아 두면 키 2.9 짜리 쿠키 장면에서는 입혀져도 「안 바뀐 것 같다」가 된다 → 키의 1%.
        f'  local h = try (com.controller.height) catch (100.0)\n'
        f'  local verdict = if moved > (0.01 * h) then "키 바뀜" else "키가 안 바뀐 것 같다 — 확인 필요"\n'
        f'  "sonjari: applied {label} → " + com.name + " (" + (animationRange.start.frame as integer) as string + "~" + '
        f'(animationRange.end.frame as integer) as string + ") · " + verdict + " · " + comNote + " · " + fitNote + '
        f'" · " + outNote + " · " + bkNote + " · 되돌리기: 편집 › 가져오기(Fetch)"\n)\n)\n'
    )
