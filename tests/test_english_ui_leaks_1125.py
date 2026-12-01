"""영어 화면에 한국어가 새지 않게 (2026-11-25 대표 「영어 모드인데 번역 안 된 게 너무 많다」).

뿌리: 백엔드는 한국어로 만들고 화면으로 나가는 순간 사전(`ui_i18n_en.json`)으로 바꾼다. 사전에 없으면 **조용히 한국어 그대로** 나간다.
화면 코드의 `t()` 글은 사전 시험이 있었지만, 백엔드가 보내는 글(설정 · 모델 목록 · 게임 레시피 · 팩 파일 · 팩 추천 까닭)과
`t()` 밖에 바로 적은 화면 글은 아무도 안 봤다 → 팩이 늘 때마다 샜다(11-25 원천 세기: 사전 없는 화면 글 200여 개).
"""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import pytest

from alture_jarvis import ui_i18n

REPO = Path(__file__).resolve().parents[1]
HANGUL = re.compile("[가-힣]")


@pytest.fixture()
def english(tmp_path):
    ui_i18n.configure(tmp_path / "ui_language.json")
    ui_i18n.set_lang("en")
    yield
    ui_i18n.set_lang("ko")


def _left(text: str) -> bool:
    return bool(HANGUL.search(text)) and bool(HANGUL.search(ui_i18n.translate_text(text)))


def _pack_display(x, where: str, key: str = "", out: list | None = None) -> list:
    """팩 파일에서 화면에 보이는 칸 — 안내서(SKILL) · 낱말(triggers · asks)은 모델용이라 뺀다."""
    out = [] if out is None else out
    show = ("name", "summary", "description", "reads", "writes", "runs", "network", "when", "license", "title", "label")
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("guide", "skills", "triggers", "asks"):
                continue
            _pack_display(v, f"{where}.{k}", k, out)
    elif isinstance(x, list):
        for v in x:
            _pack_display(v, where, key, out)
    elif isinstance(x, str) and (key in show or ".permissions." in where):
        out.append((where, x))
    return out


def test_every_screen_text_source_has_english(english):
    from alture_jarvis.model_catalog import CATALOG
    from alture_jarvis.settings import SETTINGS

    rows: list[tuple[str, str]] = []
    for s in SETTINGS:
        rows += [(f"settings.{s.key}.label", s.label), (f"settings.{s.key}.help", s.help)]
        rows += [(f"settings.{s.key}.choice", c) for c in s.choices]
    for m in CATALOG:
        for f in dataclasses.fields(m):
            if f.name == "sources":            # 근거 칸은 원문 그대로 두는 칸(`ui_i18n._KEEP_KEYS`)
                continue
            v = getattr(m, f.name)
            vals = [v] if isinstance(v, str) else list(v) if isinstance(v, (tuple, list)) else []
            rows += [(f"model.{m.name}.{f.name}", x) for x in vals if isinstance(x, str)]
    for f in (REPO / "packs").rglob("recipes/**/*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        rows += [(f"recipe.{f.stem}.{k}", d[k]) for k in ("title", "description", "ask", "summary") if isinstance(d.get(k), str)]
    for f in (REPO / "packs").glob("*/pack.json"):
        rows += _pack_display(json.loads(f.read_text(encoding="utf-8")), f.parent.name)
    assert len(rows) > 300, "원천을 거의 못 읽었다 — 시험이 헛돈다"
    missing = [f"{w} | {t[:80]}" for w, t in rows if _left(t)]
    assert not missing, "영어 사전(ui_i18n_en.json)에 없는 화면 글:\n" + "\n".join(missing)


def test_pack_hint_reasons_have_english(english):
    from alture_jarvis.pack_hints import Signals, judge

    seen = 0
    for os_name in ("win", "mac"):
        for gpu in (None, 4.0, 24.0):
            sig = Signals(os=os_name, gpu_gb=gpu, apps={"3ds Max": "설치 목록", "Blender": "5.2 · C:/b.exe", "Unity": "6000.6", "Bambu Studio": "C:/bs.exe"})
            for row in judge(sig):
                for text in row["reasons"] + row["blockers"]:
                    seen += 1
                    assert not _left(text), text
    assert seen > 10


# 화면 코드에 일부러 둔 한국어(파일 → 글). 늘리기 전에 「영어 갈래가 있나」를 먼저 본다.
UI_ALLOWED = {
    "backend.ts": {"손자리를 처음 준비하는 중입니다"},                       # 백엔드 오류 글을 알아보는 비교(화면에 안 나감)
    "ExternalActionPreview.tsx": {"내용 앞부분"},                           # 백엔드가 보내는 데이터의 열쇠 이름
    "recipeLearn.ts": {"/레시피", "누르기", "입력", "키 누르기", "고르기", "이동", "해 보여서 가르치기"},  # KO · EN 짝이 같이 있음
    "setup/SetupWizard.tsx": {"한국어"},                                    # 언어 고르개의 제 이름
    "workspace/SettingsScreen.tsx": {"한국어"},
    "tutorial/tutorialState.ts": {"YES24에서 「혼자 공부하는 파이썬」을 찾아 쪽수와 출판사를 알려 줘",
                                  "네이버에서 오늘 서울 날씨를 찾아 최고 기온과 최저 기온을 알려 줘",
                                  "방금 찾은 것을 엑셀 파일로 만들어 줘"},       # FIRST_TASKS_EN · EXCEL_FOLLOW_EN 짝
    "workspace/foldNarration.ts": {'${(n / 10_000).toFixed(1).replace(/\\.0$/, "")}만 자', '${n.toLocaleString("ko-KR")}자'},  # en 갈래 먼저 돌아감
    "workspace/gen3dState.ts": {"배경 지우기", "그림 읽기", "큰 모양", "모양 다듬기", "겉면 뽑기", "색 · 재질", "정리 · 저장",
                                '${(faces / 10_000).toFixed(1).replace(/\\.0$/, "")}만'},  # 이름은 그리는 자리에서 t() · 만은 en 갈래 뒤
    "workspace/PrefillLine.tsx": {"남음"},                                   # 백엔드 글 알아보기(「남음」 · 「left」 둘 다)
    "workspace/sheetPreview.ts": {"[시트:", "[행 제한"},                    # 백엔드 글 알아보기
    "workspace/WhatsNewShow.tsx": {"/레시피"},                               # en 갈래 있음
    "WorkspaceApp.tsx": {"배우기 취소", "다 했어", "판단하고 있습니다"},       # en 갈래 있음 · 백엔드 글 알아보기
    "workspace/DiscordSection.tsx": {"@빠른 오늘 날씨", "/모델"},            # t() 글 안의 코드 조각
    "workspace/McpSection.tsx": {" 칸을 그대로 붙여 넣어 주세요", " 모양"},   # t() 글 안의 \" 를 검사기가 끊어 본 것
}
def _drop_interp(text: str) -> str:
    """템플릿 글의 ${...} 를 괄호 짝을 맞춰 걷어 낸다(안의 t("…{0}…") 가 첫 } 에서 끊기지 않게)."""
    out, i = [], 0
    while i < len(text):
        if text.startswith("${", i):
            depth, i = 1, i + 2
            while i < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[i], 0)
                i += 1
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


_LIT = re.compile(r'(?<!t\()(?P<q>["\'`])(?P<s>(?:(?!(?P=q)).)*[가-힣](?:(?!(?P=q)).)*)(?P=q)|>(?P<j>[^<>{}\n]*[가-힣][^<>{}\n]*)<')


def test_no_raw_korean_outside_t_in_screen_code():
    src = REPO / "ui" / "src"
    en = json.loads((src / "i18n" / "en.json").read_text(encoding="utf-8"))
    bad = []
    for f in sorted(src.rglob("*.ts*")):
        rel = f.relative_to(src).as_posix()
        if ".test." in rel or "behavior" in rel or "ixture" in rel or rel.startswith(("dev/", "fixtures/", "pilot/")) or rel.endswith(".d.ts"):
            continue
        allowed = UI_ALLOWED.get(rel, set())
        in_comment = False
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            s = line.strip()
            if in_comment or s.startswith("/*") or s.startswith("{/*"):
                in_comment = not ("*/" in s)
                continue
            if s.startswith(("//", "*")):
                continue
            code = re.sub(r"//.*$", "", line)
            for m in _LIT.finditer(code):
                t = m.group("s") or m.group("j") or ""
                if not HANGUL.search(t) or t in en or t.strip() in en or t in allowed or t.strip() in allowed:
                    continue
                if m.group("q") == "`" and not HANGUL.search(_drop_interp(t)):
                    continue
                bad.append(f"{rel}:{i} | {t[:70]}")
    assert not bad, "t() 없이 화면 코드에 적은 한국어(영어 화면에 샌다):\n" + "\n".join(bad)
