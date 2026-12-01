"""클릭·일반 찾기의 실제 반환값에서 같은 줄의 단추를 고를 수 있어야 한다."""
import pytest

from test_browser_find_row_of_1201 import STYLE, chromium, live, theater


def test_single_theater_after_small_change(live):
    worker, page = live
    page.set_content(STYLE + "<ul>" + theater("여수웅천") + "</ul><p id='note'></p>")
    page.locator(".right button").evaluate(
        "(button) => { button.onclick = () => { note.textContent = 'x'.repeat(15) } }")
    refs = [i["ref"] for i in worker._snapshot(page, {})["elements"]]
    result = worker._execute_once("browser_click", {"ref": refs[1]})
    assert result["action"] == "clicked" and page.locator("#note").inner_text() == "x" * 15
    star, arrow, address = result["found_in_row"]
    assert [i["ref"] for i in (star, arrow, address)] == refs
    assert (star["icon"], star["pos"], star["hidden_text"]) == ("별", "왼쪽 끝", "즐겨찾기")
    assert (arrow["icon"], arrow["pos"]) == ("오른쪽 화살표", "오른쪽 끝")
    assert "browser_find(row_of=" not in result.get("instruction", "")


def test_ordinary_find_returns_row_and_clickable_refs(live):
    worker, page = live
    page.set_content(STYLE + "<ul>" + theater("여수웅천") + "</ul>")
    result = worker._execute_once("browser_find", {"query": "여수웅천"})
    assert result["action"] == "found_in_row" and result["query"] == "여수웅천"
    row, = result["rows"]
    assert [i["ref"] for i in row["found_in_row"]] == [i["ref"] for i in worker._snapshot(page, {})["elements"]]
    assert row["found_in_row"][1]["pos"] == "오른쪽 끝"
    assert "empty_reason" not in result


def test_five_actionable_rows_across_frames(live):
    worker, page = live
    def row(n):
        return f"<li>공통 {n}" + f"<button>항목{n}</button>" * 22 + "</li>"
    page.set_content("<li>공통 빈줄</li>" + row(1) + row(2) + "<iframe></iframe>")
    page.frames[1].set_content("".join(row(n) for n in range(3,10)))
    groups = worker._find(page, {"query": "공통"})["rows"]
    assert [row["found_in_row"][0]["name"] for row in groups] == [f"항목{n}" for n in range(1,6)]
    assert all(len(row["found_in_row"]) == 20 and row["more"] == 2 for row in groups)


def test_repeated_borrowed_text_selects_clicked_row_even_beyond_five(live):
    worker, page = live
    page.set_content(STYLE + "<ul>" + theater("같은 이름") * 7 + "</ul>")
    worker._snapshot(page, {})
    refs = page.locator("li").last.locator("button").evaluate_all(
        "els => els.map(e => e.getAttribute('data-jarvis-ref'))")
    result = worker._click(page, {"ref": refs[1]})
    assert [item["ref"] for item in result["found_in_row"]] == refs


@pytest.mark.parametrize("query", ["화면에 없음", "숨은 본문"])
def test_true_or_hidden_miss_stays_absent(live, query):
    worker, page = live
    page.set_content(STYLE + "<li><b class='voice-only'>숨은 본문</b><button>상세</button></li>")
    result = worker._find(page, {"query": query})
    assert result["matches"] == [] and result["empty_reason"] == "absent"
    assert "rows" not in result


def test_hidden_suffix_does_not_complete_a_visible_prefix(live):
    worker, page = live
    page.set_content("<li><b>여수<i style='clip-path:inset(50%)'>웅천</i></b><button>상세</button></li>")
    assert worker._find(page, {"query": "여수웅천"})["empty_reason"] == "absent"


def test_removed_clicked_row_does_not_offer_the_neighbor(live):
    worker, page = live
    page.set_content(STYLE + "<ul>" + theater("같은 이름") * 2 + "</ul>")
    page.locator(".right button").first.evaluate("b => b.onclick = () => b.closest('li').remove()")
    worker._snapshot(page, {})
    ref = page.locator(".right button").first.get_attribute("data-jarvis-ref")
    result = worker._click(page, {"ref": ref})
    assert result["action"] == "clicked" and "found_in_row" not in result


def test_changed_badge_still_has_the_same_explicit_row(live):
    worker, page = live
    page.set_content(STYLE + "<ul>" + theater("여수웅천") + "</ul>")
    page.locator(".right button").evaluate(
        "b => b.onclick = () => b.previousElementSibling.textContent = '준비중'")
    worker._snapshot(page, {})
    refs = page.locator("li button").evaluate_all("els => els.map(e => e.getAttribute('data-jarvis-ref'))")
    result = worker._click(page, {"ref": refs[1]})
    assert [item["ref"] for item in result["found_in_row"]] == refs


def test_direct_regex_and_blocked_results_skip_row_scan(live, monkeypatch):
    worker, page = live
    page.set_content(STYLE + "<li>여수웅천<button>상세</button></li>")
    monkeypatch.setattr(worker, "_find_rows", lambda *a, **kw: pytest.fail("줄 질의"), raising=False)
    assert worker._find(page, {"query": "상세"})["match_count"] == 1
    assert worker._find(page, {"query": "여수.*", "regex": True})["match_count"] == 0
    monkeypatch.setattr(worker, "_search_blocked", lambda p: True)
    assert worker._find(page, {"query": "여수웅천"})["empty_reason"] == "blocked"
