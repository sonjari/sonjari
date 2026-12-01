"""12-01 대표 CGV 판 — 극장 찾기의 줄마다 이름 없는 화살표가 전부 「운영중 안의 button」이라 어느 극장 것인지 몰랐다.

이름을 빌려 온 단추가 같은 이름으로 여럿이면, 갈라지는 가지에서 **그 줄에만 있는 첫 글**이 묶음 이름으로 붙는다.
실제 CGV 화면(12-01 클로드 브라우저로 잰 꼴)을 줄인 것이다: 별 단추의 숨은 글 「즐겨찾기」 · 극장 이름 · 「운영중」 배지 · 화살표.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig

ARROW = '<button><svg width="16" height="16"><path d="M8 4L16 12L8 20"></path></svg></button>'
STAR = '<button class="star"><span>즐겨찾기</span><svg width="24" height="24"><path d="M1 1"></path></svg></button>'


def _row(name: str, addr: str) -> str:
    return (f'<li><div class="title"><div class="left">{STAR}<b>{name}</b></div>'
            f'<div class="right"><span class="badge">운영중</span>{ARROW}</div></div>'
            f'<div class="content"><span>{addr}</span></div></li>')


CGV = "<html><body><ul class='storeList'>" + "".join(
    _row(n, a) for n, a in [("광양", "전라남도 광양시 1"), ("순천신대", "전라남도 순천시 2"), ("여수웅천", "전라남도 여수시 웅천로 19-35")]
) + "</ul></body></html>"

# 줄이 하나뿐이면 가릴 것이 없다 — 붙이지 않는다
ONE = "<html><body><ul>" + _row("여수웅천", "전라남도 여수시") + "</ul></body></html>"

# 줄 글이 모두 같으면(가려 줄 글이 없음) 붙이지 않는다
SAME = "<html><body><ul>" + _row("같은 이름", "같은 주소") + _row("같은 이름", "같은 주소") + "</ul></body></html>"


@pytest.fixture()
def browser(tmp_path: Path):
    playwright_api = pytest.importorskip("playwright.sync_api")
    worker = BrowserWorker(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o",
                                        browser_visual_overlay=False, browser_read_only=False))
    with playwright_api.sync_playwright() as p:
        try:
            chromium = p.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium not installed: {exc}")
        try:
            yield worker, chromium.new_page()
        finally:
            chromium.close()


def _arrows(worker: BrowserWorker, page, html: str) -> list[dict]:
    page.set_content(html)
    return [e for e in worker._snapshot(page, {})["elements"] if e.get("name") == "운영중 안의 button"]


def test_each_theater_arrow_says_which_theater_it_is(browser) -> None:
    worker, page = browser
    arrows = _arrows(worker, page, CGV)
    assert len(arrows) == 3, arrows
    assert [a.get("group") for a in arrows] == ["광양", "순천신대", "여수웅천"]


def test_a_single_row_gets_no_group(browser) -> None:
    worker, page = browser
    arrows = _arrows(worker, page, ONE)
    assert len(arrows) == 1 and "group" not in arrows[0]


def test_rows_with_nothing_to_tell_apart_get_no_group(browser) -> None:
    worker, page = browser
    arrows = _arrows(worker, page, SAME)
    assert len(arrows) == 2 and all("group" not in a for a in arrows)


@pytest.mark.parametrize("count", [60, 61])
def test_group_size_limit_is_per_borrowed_name(browser, count) -> None:
    worker, page = browser
    rows = "".join(_row(f"극장{i}", "주소") for i in range(count))
    small = (_row("북쪽", "주소") + _row("남쪽", "주소")).replace("운영중", "준비중")
    page.set_content("<ul>" + rows + small + "</ul>")
    items = worker._snapshot_elements(page)
    arrows = [item for item in items if item["name"] == "운영중 안의 button"]
    assert len(arrows) == count
    assert [item.get("group") for item in arrows] == ([f"극장{i}" for i in range(count)] if count == 60 else [None] * count)
    assert [item.get("group") for item in items if item["name"] == "준비중 안의 button"] == ["북쪽", "남쪽"]


@pytest.mark.parametrize(("common", "expected"), [(79, ["북쪽", "남쪽"]), (80, [None, None])])
def test_group_reads_at_most_eighty_text_nodes(browser, common, expected) -> None:
    worker, page = browser
    rows = "".join("<li>" + "<i>공통</i>" * common + f"<b>{name}</b><div>운영중{ARROW}</div></li>"
                   for name in ["북쪽", "남쪽"])
    assert [item.get("group") for item in _arrows(worker, page, "<ul>" + rows + "</ul>")] == expected


@pytest.mark.parametrize("replacement", ["single", "different", "reordered"])
def test_ref_recovery_keeps_the_remembered_row(browser, replacement) -> None:
    worker, page = browser
    original = _row("북쪽", "주소") + _row("남쪽", "주소")
    north = _arrows(worker, page, "<ul>" + original + "</ul>")[0]["ref"]
    names = {"single": ["남쪽"], "different": ["남쪽", "서쪽"], "reordered": ["남쪽", "북쪽"]}[replacement]
    page.locator("ul").evaluate("(el, html) => {el.innerHTML = html}", "".join(_row(n, "주소") for n in names))
    if replacement == "reordered":
        assert worker._ref_locator(page, north).locator("xpath=ancestor::li").locator("b").inner_text() == "북쪽"
    else:
        with pytest.raises(RuntimeError, match="stale_element_ref"):
            worker._ref_locator(page, north)
