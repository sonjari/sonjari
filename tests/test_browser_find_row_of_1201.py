"""줄 구조와 번호표, 클릭 뒤의 작은 변화를 실제 브라우저에서 대조한다."""
import statistics
import time

import pytest

from alture_jarvis.browser import BrowserTools, BrowserWorker
from alture_jarvis.config import JarvisConfig
from test_borrowed_name_buttons_carry_their_row_1201 import _row


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture
def live(chromium, tmp_path):
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o",
                          browser_visual_overlay=False, browser_read_only=False)
    worker = BrowserWorker(config)
    page = chromium.new_page()
    worker._page = page
    worker._context = page.context
    yield worker, page
    page.context.close()


def theater(name):
    return (_row(name, "주소")
            .replace("<span>즐겨찾기", '<span class="voice-only">즐겨찾기')
            .replace("주소</span>", '주소</span><button><svg width="12" height="12"><circle r="3"/></svg></button>'))


STYLE = """<style>.voice-only{position:absolute;width:1px;height:1px;clip:rect(0,0,0,0);overflow:hidden}
li{width:500px}.title{display:flex;justify-content:space-between}.content{text-align:center}</style>"""


def find(live, needle="여수웅천"):
    return live[0]._find(live[1], {"row_of": needle})


def test_definition_accepts_row_alone(live):
    worker, _ = live
    definitions = BrowserTools(worker.config, worker)._definitions
    spec, = [d["function"] for d in definitions if d["function"]["name"] == "browser_find"]
    assert "row_of" in spec["parameters"]["properties"]
    assert "query" not in spec["parameters"]["required"]
    with pytest.raises(ValueError, match="query_required"):
        worker._find(live[1], {})


def test_filtered_theater_and_roundtrip(live):
    worker, page = live
    page.set_content(STYLE + "<ul>" + theater("여수웅천") + "</ul>")
    result = find(live)
    star, arrow, address = result["rows"][0]["found_in_row"]
    assert (star["icon"], star["pos"], star["hidden_text"], star["borrowed"]) == ("별", "왼쪽 끝", "즐겨찾기", False)
    assert (arrow["icon"], arrow["pos"], arrow["name"], arrow["borrowed"]) == ("오른쪽 화살표", "오른쪽 끝", "운영중 안의 button", True)
    assert (address["icon"], address["pos"]) == ("모름", "가운데")
    refs = [item["ref"] for item in (star, arrow, address)]
    assert refs == [e["ref"] for e in worker._snapshot(page, {})["elements"]]
    assert worker._find(page, {"query": "운영중"})["matches"][0]["ref"] == refs[1]
    assert find(live)["rows"] == result["rows"]


@pytest.mark.parametrize("html", [
    "<table><tr><td>대상</td><td><button>A</button></td></tr><tr><td>옆</td><td><button>B</button></td></tr></table>",
    "<main><div class='card'><b>대상</b><button>A</button></div><div class='card'><b>옆</b><button>B</button></div></main>",
    "<ul><li>바깥<button>B</button><ul><li>대상<button>A</button></li></ul></li></ul>",
    "<div role='row'><b>대상</b><button>A</button></div><button>B</button>",
    "<div role='listitem'><b>대상</b><button>A</button></div><button>B</button>",
])
def test_structural_boundaries(live, html):
    live[1].set_content(html)
    row, = find(live, "대상")["rows"]
    assert [i["name"] for i in row["found_in_row"]] == ["A"]


def test_form_fallback_and_depth(live):
    page = live[1]
    page.set_content("<form><label>대상</label><div><button>A</button><button>B</button></div></form><button>C</button>")
    row, = find(live, "대상")["rows"]
    assert [i["name"] for i in row["found_in_row"]] == ["A", "B"]
    page.set_content("<form>" + "<div>" * 8 + "대상" + "</div>" * 8 + "<button>A</button><button>B</button></form>")
    assert find(live, "대상")["action"] == "not_found"


def test_separate_rows_hidden_matches_and_overflow(live):
    page = live[1]
    page.set_content(STYLE + "<ul><li>대상 <b>대상</b>" + "<button>A</button>" * 23 +
                     "</li><li>대상<button>B</button></li><li><b class='voice-only'>대상</b><button>C</button></li></ul>")
    first, second = find(live, "대상")["rows"]
    assert len(first["found_in_row"]) == 20 and first["more"] == 3
    assert [i["name"] for i in second["found_in_row"]] == ["B"]
    assert find(live, "없는 글")["action"] == "not_found"


def test_icons_and_accessible_attributes(live):
    paths = ['<polyline points="4,8 12,16 20,8"/>', '<path d="M4 4L20 20M20 4L4 20"/>',
             '<path d="M12 4V20M4 12H20"/>', '<polyline points="2,10 7,16 21,2"/>',
             '<path d="M3 3Q20 3 12 20"/>', '<path d="M8 4L16 12L8 20"/><circle r="4"/>',
             '<polygon points="12,2 15,9 23,9 17,14 19,22 12,17 5,22 7,14 1,9 9,9"/>']
    live[1].set_content("<li>대상" + "".join(f"<button><svg>{s}</svg></button>" for s in paths) +
                        '<a href="https://example.test/detail" aria-label="상세" aria-expanded="false">보기</a></li>')
    *icons, link = find(live, "대상")["rows"][0]["found_in_row"]
    assert [i["icon"] for i in icons] == ["아래 화살표", "닫기 X", "더하기", "모름", "모름", "모름", "별"]
    assert (link["hidden_text"], link["expanded"], link["href"]) == ("상세", False, "https://example.test/detail")


def test_frame_refs_are_distinct(live):
    worker, page = live
    page.set_content("<li>대상<button>A</button></li><iframe srcdoc='<li>대상<button>B</button></li>'></iframe>")
    rows = find(live, "대상")["rows"]
    refs = [r["found_in_row"][0]["ref"] for r in rows]
    assert len(set(refs)) == 2
    assert refs == [e["ref"] for e in worker._snapshot(page, {})["elements"]]


def test_split_visible_label_and_nested_rows(live):
    live[1].set_content("<ul><li><b>여수<em>웅천</em></b><button>A</button>"
                        "<ul><li>인근<button>B</button></li></ul></li></ul>")
    row, = find(live)["rows"]
    assert [b["name"] for b in row["found_in_row"]] == ["A"]


def test_controls_after_normal_scan_cap(live):
    page = live[1]
    page.set_content("<button>A</button>" * 7000 + "<li>대상<button>B</button><i style='cursor:pointer'>C</i></li>")
    row, = find(live, "대상")["rows"]
    assert [i["name"] for i in row["found_in_row"]] == ["B", "C"]


def test_dispatch_is_read_only(live, monkeypatch):
    worker, page = live
    page.set_content(STYLE + "<input><ul>" + theater("여수웅천") + "</ul>")
    page.focus("input")
    page.evaluate("""() => { window.events=[]; for(const t of ['click','focus','scroll'])
        document.addEventListener(t, () => events.push(t), true) }""")
    state = """() => {const root=document.documentElement.cloneNode(true);
        root.querySelectorAll('[data-jarvis-ref]').forEach(n=>n.removeAttribute('data-jarvis-ref'));
        return [root.outerHTML,document.activeElement.tagName, scrollX, scrollY, events]}"""
    before = page.evaluate(state)
    requests = []
    page.on("request", lambda req: requests.append(req.url))
    monkeypatch.setattr(worker, "_prune_tabs", lambda **kw: pytest.fail("탭 정리"))
    monkeypatch.setattr(worker, "_show_visual", lambda *a, **kw: pytest.fail("화면 표시"))
    result = worker._execute_once("browser_find", {"row_of": "여수웅천"})
    assert result["rows"] and page.evaluate(state) == before and not requests


def test_row_query_preserves_pending_dialog_and_never_opens_a_tab(live, monkeypatch):
    worker, page = live
    worker._human_dialog = object()
    with pytest.raises(RuntimeError, match="row_query_dialog_pending"):
        worker._execute_once("browser_find", {"row_of": "대상"})
    assert worker._human_dialog is not None
    worker._human_dialog = None
    page.close()
    monkeypatch.setattr(worker, "_new_page", lambda: pytest.fail("새 탭"))
    with pytest.raises(RuntimeError, match="row_query_needs_open_tab"):
        worker._execute_once("browser_find", {"row_of": "대상"})


@pytest.mark.parametrize(("change", "own", "hint"), [
    ("tiny", False, True), ("same", False, True), ("large", False, False),
    ("url", False, False), ("tiny", True, False),
])
def test_click_attaches_row_only_for_borrowed_small_change(live, monkeypatch, change, own, hint):
    worker, page = live
    label = ' aria-label="대상 안의 button"' if own else ""
    body = {"tiny": "out.textContent+='!'", "same": "", "large": "out.textContent='B'.repeat(180)",
            "url": "location.hash='next'"}[change]
    page.set_content(f"<li>대상<button{label} onclick=\"{body}\"><svg></svg></button></li><p id=out>{'A'*180}</p>")
    ref = worker._snapshot(page, {})["elements"][0]["ref"]
    scans = []
    scan = worker._frame_elements_fast

    def counted(*args, **kwargs):
        if kwargs.get("row_of"):
            scans.append(kwargs["row_of"])
        return scan(*args, **kwargs)

    monkeypatch.setattr(worker, "_frame_elements_fast", counted)
    result = worker._click(page, {"ref": ref})
    assert "browser_find(row_of=" not in result.get("instruction", "")
    assert len(scans) == int(hint)
    assert ("found_in_row" in result) == hint
    if hint:
        assert [item["ref"] for item in result["found_in_row"]] == [ref]


def test_seven_thousand_elements(live):
    live[1].set_content("<main>" + "<span>일반</span>" * 7000 + "<ul>" + theater("여수웅천") + "</ul></main>")
    times = []
    for _ in range(5):
        start = time.perf_counter()
        assert len(find(live)["rows"][0]["found_in_row"]) == 3
        times.append((time.perf_counter() - start) * 1000)
    print(f"7000 DOM median {statistics.median(times):.1f} ms")
    assert statistics.median(times) < 200
