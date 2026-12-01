"""입력칸의 값은 **그 칸 안의 글자만** (2026-11-26 인스타 「새 게시물」 캡션).

실물: 손자리가 캡션 끝을 「… #클로드 #클로드코드 #클로드스튜디오 #클로드모네 #클로드유」로 보고했다. 실제 캡션은 「#클로드」로
끝났고, 나머지는 캡션 밑에 열린 해시태그 추천 목록(항목마다 「게시물 5.6만」)이었다. 판 54b8c7d5 의 걸음 기록:
스냅샷(캡션 칸은 이름 「캡션 추가...」뿐 · 값 없음) → browser_read 다섯 번(본문 글을 한 줄로 이어 줌) → 답.

양방향으로 본다:
  - 칸 값(스냅샷 value · 읽기의 「입력칸에 든 값」)에는 추천 글자가 **안** 들어간다.
  - 추천 목록은 화면 요소로 **여전히** 보인다(스냅샷 · 찾기 · 본문 글).
"""
from __future__ import annotations

from pathlib import Path

import pytest

CAPTION = "취준생분들, AI한테 공고 추천해 달랬더니 이미 마감된 공고 알려 준 적 없으세요? #손자리 #클로드"
LONG_TAIL = "가나다라마바사아자차카타파하 " * 50

PAGE = f"""<html><body>
<div role="dialog" aria-label="새 게시물 만들기">
  <div contenteditable="true" role="textbox" aria-label="캡션 추가..." id="cap"><p>{CAPTION}</p></div>
  <div role="listbox" id="tags">
    <div role="option"><span>#클로드코드</span><span>게시물 5.6만</span></div>
    <div role="option"><span>#클로드스튜디오</span><span>게시물 1.2만</span></div>
    <div role="option"><span>#클로드모네</span><span>게시물 30만</span></div>
  </div>
  <div>222/2,200</div>
  <button>공유하기</button>
</div>
</body></html>"""


@pytest.fixture()
def worker_page(tmp_path: Path):
    playwright_api = pytest.importorskip("playwright.sync_api")
    from alture_jarvis.browser import BrowserWorker
    from alture_jarvis.config import JarvisConfig

    worker = BrowserWorker(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o"))
    with playwright_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium not installed: {exc}")
        try:
            page = browser.new_context(viewport={"width": 1200, "height": 800}).new_page()
            page.set_content(PAGE)
            worker._page = page
            yield worker, page
        finally:
            browser.close()


def _caption_row(rows: list[dict]) -> dict:
    found = [row for row in rows if row.get("name") == "캡션 추가..."]
    assert len(found) == 1, f"캡션 칸이 하나로 잡혀야 한다: {[r.get('name') for r in rows]}"
    return found[0]


def test_the_snapshot_gives_the_caption_field_its_own_text_as_value(worker_page) -> None:
    worker, page = worker_page
    rows = worker._snapshot(page, {})["elements"]
    caption = _caption_row(rows)
    assert caption.get("value") == " ".join(CAPTION.split()), caption
    assert caption["value"].endswith("#클로드")
    assert "클로드코드" not in caption["value"] and "게시물 5.6만" not in caption["value"]
    # 반대쪽: 추천 목록은 화면 요소로 여전히 보인다.
    names = " ".join(str(row.get("name") or "") for row in rows)
    assert "#클로드코드" in names and "#클로드스튜디오" in names, names


def test_read_puts_the_field_value_first_without_the_suggestions(worker_page) -> None:
    worker, page = worker_page
    out = worker._read(page, {"max_chars": 3000})
    fields = out.get("fields") or []
    assert len(fields) == 1 and fields[0]["name"] == "캡션 추가...", fields
    assert fields[0]["value"].endswith("#클로드") and "클로드코드" not in fields[0]["value"]
    assert fields[0]["length"] == len(" ".join(CAPTION.split()))
    head, _, body = out["text"].partition("\n\n")
    assert head.startswith("[입력칸에 든 값") and "「" + " ".join(CAPTION.split()) + "」" in head, head
    assert "클로드코드" not in head
    # 반대쪽: 본문 글에는 추천 목록 글이 그대로 남는다(화면에 있는 것이니 지우지 않는다).
    assert "#클로드코드" in body and "게시물 5.6만" in body


def test_a_long_caption_keeps_both_its_start_and_its_end(worker_page) -> None:
    worker, page = worker_page
    page.evaluate("(t) => { document.querySelector('#cap p').textContent = t; }", LONG_TAIL + CAPTION)
    caption = _caption_row(worker._snapshot(page, {})["elements"])
    assert caption["value"].startswith("가나다") and caption["value"].endswith("#클로드"), caption["value"]
    assert caption["value_length"] > 160
    fields = worker._read(page, {"max_chars": 3000})["fields"]
    assert fields[0]["value"].startswith("가나다") and fields[0]["value"].endswith("#클로드") and " … " in fields[0]["value"]
    assert fields[0]["length"] > 600


def test_a_page_without_a_writing_field_reads_as_before(worker_page) -> None:
    worker, page = worker_page
    page.set_content("<html><body><p>그냥 글</p><input value='검색어'></body></html>")
    out = worker._read(page, {"max_chars": 3000})
    assert "fields" not in out and out["text"] == "그냥 글"


def test_a_continued_read_does_not_repeat_the_field_block(worker_page) -> None:
    worker, page = worker_page
    out = worker._read(page, {"max_chars": 3000, "offset": 5})
    assert "fields" not in out and not out["text"].startswith("[입력칸")
