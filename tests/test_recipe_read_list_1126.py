"""레시피 「목록 읽기」 — 줄마다 제목 · 가격 · 주소를 도구가 읽는다 (2026-11-26 대표 「전부 다」).

설계: docs/설계_레시피_목록읽기_2026-11-26.ko.md. 표본은 레시피 실험대(11-26 새벽)가 실제 화면에서 읽은 줄이다 —
맞아야 할 것(번개장터 · 여기어때 규칙)은 통과, 틀려야 할 것(당근 규칙 8: 가격 셀렉터가 제목을 다시 읽음)은 drift.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.recipe_from_run import step_lines
from alture_jarvis.site_recipes import RecipeError, SiteRecipe, SiteRecipeTools, read_only_reason

# 실험대 실측 줄(번개장터 규칙 42 · 2026-11-26) — 칸 글자 그대로.
BUNJANG_ROWS = [
    {"title": "아이패드 7세대 로즈골드 32기가", "price": "160,000원", "_href": "https://m.bunjang.co.kr/products/348736578"},
    {"title": "아이패드 에어 m3 wifi 128 외 풀세트", "price": "1,050,000원", "_href": "https://m.bunjang.co.kr/products/452245211"},
]
# 당근 규칙 8 — 가격 셀렉터(`div > div > span:first-child`)가 제목 칸을 다시 읽었다.
DAANGN_SAME_CELL = [
    {"title": "애플 아이패드 에어 3세대 스페이스 그레이 256GB", "price": "애플 아이패드 에어 3세대 스페이스 그레이 256GB", "_href": "https://www.daangn.com/kr/buy-sell/a"},
    {"title": "아이패드 7세대 S급 128기가", "price": "아이패드 7세대 S급 128기가", "_href": "https://www.daangn.com/kr/buy-sell/b"},
]


class Worker:
    """목록 읽기는 `rows` 를 그대로 돌려준다. 받은 인자는 `list_calls` 에 남긴다."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, total: int | None = None) -> None:
        self.rows = list(rows or [])
        self.total = len(self.rows) if total is None else total
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.list_calls: list[dict[str, Any]] = []

    def execute(self, action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        arguments = dict(arguments or {})
        self.calls.append((action, arguments))
        if action == "browser_open":
            return {"url": arguments.get("url", "")}
        return {}

    execute_trusted = execute

    def read_list_rows(self, item: str, fields: dict[str, list[str]], **kw: Any) -> dict[str, Any]:
        self.list_calls.append({"item": item, "fields": fields, **kw})
        return {"total": self.total, "rows": [dict(r) for r in self.rows], "url": "https://shop.test/list", "errors": {}}


def _recipe(**list_overrides: Any) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "item": "a[href^=\"/products/\"]",
        "fields": {"title": [":scope > *:nth-child(5)"],
                   "price": {"selectors": [":scope > *:nth-child(3)"], "pattern": "([\\d,]+)\\s*원"}},
        "min_rows": 2,
    }
    rule.update(list_overrides)
    return {
        "name": "shop_list",
        "hosts": ["shop.test"],
        "urls": {"search": "https://shop.test/keywords/{query}"},
        "lists": {"items": rule},
        "actions": {"list_items": {"risk": "L0", "steps": [
            {"do": "open", "url_key": "search"},
            {"do": "read_list", "list": "items"},
        ]}},
    }


def _tools(tmp_path: Path, worker: Any, data: dict[str, Any]) -> SiteRecipeTools:
    directory = tmp_path / "recipes"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{data['name']}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out", site_recipe_dir=directory)
    return SiteRecipeTools(config, worker)


def _run(tmp_path: Path, worker: Any, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return _tools(tmp_path, worker, data or _recipe()).run({"site": "shop_list", "action": "list_items", "params": {"query": "아이패드"}})


# ---- load 때 거절(규칙이 틀림) ----------------------------------------------------

@pytest.mark.parametrize(
    "overrides, says",
    [
        ({"item": ""}, "item"),
        ({"fields": {"price": ["b"]}}, "title"),
        ({"fields": {"title": []}}, "비었다"),
        ({"fields": {"title": ["span:has-text(\"원\")"]}}, "Playwright"),
        ({"item": "text=상품"}, "Playwright"),
        ({"fields": {"title": ["div > span:first-child"], "price": ["div > span:first-child"]}}, "같은 셀렉터"),
        ({"fields": {"title": ["h3"], "price": {"selectors": ["b"], "pattern": "([\\d"}}}, "정규식"),
        ({"fields": {"title": ["h3"], "price": {"selectors": ["b"], "pattern": "\\d+"}}}, "묶음"),
        ({"fields": {"title": ["h3"], "link": ["a"]}}, "link"),
        ({"min_rows": 0}, "min_rows"),
        ({"limit": 0}, "limit"),
        ({"limit": 61}, "limit"),
    ],
)
def test_a_wrong_list_rule_is_refused_when_it_loads(overrides: dict[str, Any], says: str) -> None:
    with pytest.raises(RecipeError, match=says):
        SiteRecipe(Path("x.json"), _recipe(**overrides))


QUASARZONE_LAB = "div:has(> div > div > div > p.tit):not(:has(div:has(> div > div > div > p.tit)))"
PPOMPPU_LIVE = "tr.baseList:has(a.baseList-title[href^=\"view.php?id=ppomppu\"])"
YEOGI_PRICE_LIVE = "*:has(+ span:nth-child(3):last-child)"


def test_nested_has_is_refused_because_the_browser_refuses_it() -> None:
    """2026-11-26 실물: 실험대(Playwright)에서 30줄이던 퀘이사존 규칙이 페이지 안 querySelectorAll 에서 거절됐다."""
    with pytest.raises(RecipeError, match="겹치지 않게"):
        SiteRecipe(Path("x.json"), _recipe(item=QUASARZONE_LAB))


@pytest.mark.parametrize("item", [
    PPOMPPU_LIVE,
    "div:has(> div > div > div > p.tit)",
    "div:has(> p):not(:has(span))",          # 나란한 :has 둘 — 겹친 것이 아니다
    "li[data-x=\":has(:has(\"]",             # 따옴표 안 글자
])
def test_has_that_is_not_nested_is_kept(item: str) -> None:
    SiteRecipe(Path("x.json"), _recipe(item=item))
    SiteRecipe(Path("x.json"), _recipe(fields={"title": ["h3"], "price": [YEOGI_PRICE_LIVE]}))


def test_an_item_selector_the_browser_cannot_read_is_named_as_the_rule_s_fault(tmp_path: Path) -> None:
    class Refusing(Worker):
        def read_list_rows(self, item: str, fields: dict[str, list[str]], **kw: Any) -> dict[str, Any]:
            return {"total": 0, "rows": [], "url": "https://shop.test/list",
                    "errors": {item: "Failed to execute 'querySelectorAll' on 'Document'"}}

    result = _run(tmp_path, Refusing())
    assert result["status"] == "drift" and "규칙이 틀림" in result["reason"] and "사이트 탓 아님" in result["reason"]


def test_rows_from_another_site_s_page_are_not_handed_back(tmp_path: Path) -> None:
    """화면이 레시피 hosts 밖(로그인 넘김 · 다른 사이트)이면 그 줄을 이 사이트 목록이라 돌려주지 않는다."""
    class Elsewhere(Worker):
        def read_list_rows(self, item: str, fields: dict[str, list[str]], **kw: Any) -> dict[str, Any]:
            return {"total": 2, "rows": [dict(r) for r in BUNJANG_ROWS], "url": "https://evil.test/list", "errors": {}}

    result = _run(tmp_path, Elsewhere())
    assert result["status"] == "drift" and "사이트" in result["reason"] and result["rows"] == []


def test_a_read_list_step_must_name_a_list_that_exists() -> None:
    data = _recipe()
    data["actions"]["list_items"]["steps"][1]["list"] = "nope"
    with pytest.raises(RecipeError, match="lists 에 'nope'"):
        SiteRecipe(Path("x.json"), data)


def test_lookalikes_that_are_plain_css_are_kept() -> None:
    """거꾸로: 속성 안의 `text=` · 같은 칸에서 숫자만 뽑는 가격(pattern 있음)은 멀쩡한 규칙이다."""
    SiteRecipe(Path("x.json"), _recipe(item="[data-text=\"x\"] li"))
    SiteRecipe(Path("x.json"), _recipe(fields={
        "title": ["a.baseList-title"],
        "price": {"selectors": ["a.baseList-title"], "pattern": "([\\d,]+)\\s*원"},
    }))


def test_a_list_recipe_is_read_only() -> None:
    """목록 읽기는 바꾸는 것이 없다 — 확정 때 화면 승인이 안 든다(기존 읽기 전용 경계 그대로)."""
    assert read_only_reason(_recipe()) == ""


def test_recipes_without_lists_keep_their_old_fingerprint() -> None:
    """목록 칸이 없는 레시피의 지문(되돌리기 실적)은 바뀌면 안 된다 — 옛 계산법과 대 본다."""
    data = {"name": "old", "hosts": ["a.test"], "urls": {"u": "https://a.test/"}, "targets": {"b": ["#b"]},
            "actions": {"go": {"risk": "L1", "steps": [{"do": "open", "url_key": "u"}]}}}
    old = hashlib.sha256(json.dumps({"action": data["actions"]["go"], "targets": data["targets"], "urls": data["urls"]},
                                    ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:32]
    assert SiteRecipe(Path("old.json"), data).fingerprint_of("go") == old
    listed = SiteRecipe(Path("x.json"), _recipe())
    changed = _recipe(item="li")
    assert listed.fingerprint_of("list_items") != SiteRecipe(Path("x.json"), changed).fingerprint_of("list_items"), "목록 셀렉터가 바뀌면 지문도"


# ---- run 때 ------------------------------------------------------------------

def test_rows_come_back_as_a_table_read_by_the_tool(tmp_path: Path) -> None:
    worker = Worker(BUNJANG_ROWS + [dict(BUNJANG_ROWS[0])])  # 같은 줄 하나 더(중첩 셀렉터가 두 번 잡은 꼴)
    result = _run(tmp_path, worker)
    assert result["status"] == "done"
    assert result["columns"] == ["title", "price"]
    assert result["rows"] == [
        {"title": "아이패드 7세대 로즈골드 32기가", "price": "160,000", "link": "https://m.bunjang.co.kr/products/348736578"},
        {"title": "아이패드 에어 m3 wifi 128 외 풀세트", "price": "1,050,000", "link": "https://m.bunjang.co.kr/products/452245211"},
    ]
    assert result["row_count"] == 2 and result["filled"] == {"title": 2, "price": 2}
    assert "thin" not in result
    # 줄은 결과 맨 위에 한 번만 — 걸음 기록에는 줄 수만.
    assert result["steps"][-1] == {"step": 1, "do": "read_list", "list": "items", "row_count": 2}
    # 주소의 {query} 를 채워 열고, 규칙의 셀렉터를 그대로 넘겼다.
    assert ("browser_open", {"url": "https://shop.test/keywords/아이패드"}) in worker.calls
    call = worker.list_calls[0]
    assert call["item"] == "a[href^=\"/products/\"]" and call["fields"]["price"] == [":scope > *:nth-child(3)"]
    assert call["min_rows"] == 2 and call["limit"] == 30 and call["wait_ms"] == 8000


def test_a_price_that_does_not_fit_the_pattern_is_left_blank(tmp_path: Path) -> None:
    """칸 순서 셀렉터가 다른 칸(「5분 전」)을 짚은 줄은 가격을 지어 채우지 않고 비운다 — filled 로 드러난다."""
    rows = [dict(BUNJANG_ROWS[0]), {"title": "아이패드 미니", "price": "5분 전", "_href": "https://m.bunjang.co.kr/products/1"}]
    result = _run(tmp_path, Worker(rows))
    assert result["status"] == "done"
    assert [r["price"] for r in result["rows"]] == ["160,000", ""]
    assert result["filled"] == {"title": 2, "price": 1}


def test_zero_rows_is_drift_not_success(tmp_path: Path) -> None:
    result = _run(tmp_path, Worker([]))
    assert result["status"] == "drift"
    assert "0줄" in result["reason"] and result["stuck_list"] == "items" and result["rows"] == []
    assert "다시 부르지 마라" in result["instruction"]


def test_zero_rows_on_a_login_list_names_the_login_first(tmp_path: Path) -> None:
    result = _run(tmp_path, Worker([]), _recipe(needs_login=True))
    assert result["status"] == "drift" and result["needs_login"] is True
    assert "로그인이 풀렸을 수 있다" in result["reason"]


def test_blank_titles_mean_the_title_selector_went_stale(tmp_path: Path) -> None:
    rows = [{"title": "", "price": "1,000원", "_href": f"https://shop.test/p/{i}"} for i in range(3)] + [dict(BUNJANG_ROWS[0])]
    result = _run(tmp_path, Worker(rows))
    assert result["status"] == "drift" and "제목이 비었다" in result["reason"]
    assert result["row_count"] == 4, "읽은 줄은 같이 준다 — 사람이 보고 고친다"


def test_title_equal_to_price_is_the_same_cell_read_twice(tmp_path: Path) -> None:
    """당근 실험대 규칙 8 표본 — 가격 칸에 pattern 이 없으면 load 를 통과하지만(셀렉터가 다름) run 에서 잡힌다."""
    data = _recipe(fields={"title": ["div > span:first-child"], "price": ["div > div > span:first-child"]})
    result = _run(tmp_path, Worker(DAANGN_SAME_CELL), data)
    assert result["status"] == "drift" and "제목 == 가격" in result["reason"]


def test_the_good_sample_passes_the_same_check(tmp_path: Path) -> None:
    """같은 검사를 맞는 표본(번개장터 · 패턴 없는 가격)에 대면 통과해야 한다 — 양방향."""
    data = _recipe(fields={"title": [":scope > *:nth-child(5)"], "price": [":scope > *:nth-child(3)"]})
    result = _run(tmp_path, Worker(BUNJANG_ROWS), data)
    assert result["status"] == "done" and [r["price"] for r in result["rows"]] == ["160,000원", "1,050,000원"]


def test_fewer_rows_than_usual_is_marked_thin_not_failed(tmp_path: Path) -> None:
    result = _run(tmp_path, Worker(BUNJANG_ROWS[:1]))
    assert result["status"] == "done" and "thin" in result


def test_a_browser_without_list_reading_says_so(tmp_path: Path) -> None:
    class Old:
        def execute(self, action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"url": (arguments or {}).get("url", "")}

        execute_trusted = execute

    with pytest.raises(RecipeError, match="read_list_rows"):
        _run(tmp_path, Old())


def test_replay_before_saving_fails_at_an_empty_list(tmp_path: Path) -> None:
    tools = _tools(tmp_path, Worker([]), _recipe())
    data = _recipe()
    data["_slots"] = {"query": "아이패드"}
    out = tools.replay_unsaved(data, "list_items")
    assert out["ok"] is False and out["failed_at"] == 2 and "0줄" in out["reason"]
    good = _tools(tmp_path / "g", Worker(BUNJANG_ROWS), _recipe()).replay_unsaved(data, "list_items")
    assert good["ok"] is True


def test_site_list_says_what_a_list_action_returns(tmp_path: Path) -> None:
    tools = _tools(tmp_path, Worker(), _recipe(needs_login=True))
    action = tools.list_actions()["sites"][0]["actions"][0]
    assert action["returns_rows"] == ["title", "price", "link"] and action["needs_login"] is True
    assert action["params"] == ["query"]


def test_the_read_out_names_the_columns() -> None:
    lines = step_lines(_recipe(), "list_items")
    assert lines[1][0] == "「items」 목록에서 줄마다 title, price 을 읽는다"
    assert "Read each row" in step_lines(_recipe(), "list_items", "en")[1][0]


# ---- 페이지 안 JS (진짜 크로미움) ------------------------------------------------

playwright_api = pytest.importorskip("playwright.sync_api")

PAGE = """<!doctype html><html><body><ul id="list"></ul><script>
setTimeout(() => {
  const ul = document.getElementById('list');
  const add = (t, p, href) => { const li = document.createElement('li'); li.className = 'card';
    li.innerHTML = `<a href="${href}"><span class="name">${t}</span></a><div class="price"> ${p} </div>`; ul.appendChild(li); };
  add('생수   500ml\\n 80개', '14,990원', '/vp/products/1');
  add('생수 2L', '15,990원', '/vp/products/2');
  const ad = document.createElement('li'); ad.className = 'card'; ad.innerHTML = '<span class="name">광고</span>'; ul.appendChild(ad);
}, 900);
</script></body></html>"""


@pytest.fixture(scope="module")
def page():
    with playwright_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"크로미움 없음: {exc}")
        context = browser.new_context()
        pg = context.new_page()
        yield pg
        browser.close()


def test_the_page_reader_waits_for_a_late_list_and_reads_each_row(page) -> None:  # noqa: ANN001
    from alture_jarvis.browser import BrowserWorker

    page.route("https://shop.test/**", lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8", body=PAGE))
    page.goto("https://shop.test/search")

    class Holder:
        _READ_LIST_JS = BrowserWorker._READ_LIST_JS

        def _current_page(self):  # noqa: ANN202
            return page

    started = time.monotonic()
    got = BrowserWorker._read_list_rows(Holder(), "li.card", {"title": [".name"], "price": [".price", ":self"]},
                                        [], 30, 2, 5000)
    assert time.monotonic() - started < 4.5, "줄이 다 그려지면 바로 읽는다"
    assert got["total"] == 3 and got["url"] == "https://shop.test/search"
    assert got["rows"][0] == {"title": "생수 500ml 80개", "price": "14,990원", "_href": "https://shop.test/vp/products/1"}
    assert got["rows"][2]["_href"] == "" and got["rows"][2]["price"] == "광고", "주소 없는 줄 · :self 대비책"
    # 잘못된 셀렉터는 판을 죽이지 않고 errors 로.
    bad = BrowserWorker._read_list_rows(Holder(), "li.card", {"title": ["::nope("]}, [], 30, 1, 0)
    assert bad["rows"][0]["title"] == "" and "::nope(" in bad["errors"]
    broken = BrowserWorker._read_list_rows(Holder(), "li[", {"title": [".name"]}, [], 30, 1, 0)
    assert broken["total"] == 0 and "li[" in broken["errors"]
    # 로더가 거절하는 겹친 :has 를 브라우저도 정말 거절하는지 — 로더 검사가 브라우저와 맞는다는 증거(양방향: 나란한 :has 는 읽힌다).
    nested = BrowserWorker._read_list_rows(Holder(), "ul:has(li:has(.name))", {"title": [".name"]}, [], 30, 1, 0)
    assert nested["total"] == 0 and "ul:has(li:has(.name))" in nested["errors"]
    flat = BrowserWorker._read_list_rows(Holder(), "li.card:has(.name):not(:has(.nope))", {"title": [".name"]}, [], 30, 1, 0)
    assert flat["total"] == 3 and not flat["errors"]
