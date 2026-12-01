"""확실한 반증 없이 편집·값·행·읽기 도구를 잃지 않는지 실제 진입점에서 본다."""

from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile
import re

import pytest
from openpyxl import Workbook

from alture_jarvis.agent import AgentToolCatalog, BrowserAgent
from alture_jarvis.browser import BrowserWorker
from alture_jarvis.closing_read import closing_read
from alture_jarvis.code_runtime import CODE_PACK_MENU
from alture_jarvis.price_evidence import correct_prices
from alture_jarvis.schedule_evidence import saved_schedule_status
from alture_jarvis.table_evidence import checked_write_arguments, saved_cell_evidence
from test_coding_pushback_narrows_hands import _agent, _call
from test_browser_code_contract_1129 import opened
from test_fix_b_1130 import ASK, HEAD, ROWS, source
from test_fix_edit_fallback_1130 import edit


@pytest.mark.parametrize("scout_guess", ["", "[item]\nblue"])
def test_first_range_with_shared_heading_requires_reread(edit, monkeypatch, scout_guess):
    tools, path, args = edit
    path.write_text("[item]\nred\n[item]\nblue\n", encoding="utf-8")
    monkeypatch.setattr("alture_jarvis.local_computer.scout_find_anchor", lambda *a, **kw: scout_guess)
    args.update(old="[item]\nretired", first_line="[item]", new="[item]\ngreen")
    with pytest.raises(ValueError, match="edit_reread_required"):
        tools.apply_edit(args)
    assert "green" not in path.read_text()
    tools.read_text_file({key: args[key] for key in ("path", "__job_id", "line_start", "line_end")})
    tools.apply_edit(args)
    assert path.read_text().splitlines() == ["[item]", "green", "[item]", "blue"]


@pytest.mark.parametrize("head", [
    ["상품명", "수량", "총액(원)"], ["상품명", "구매 수량(개)", "판매가(원)"],
    ["상품명", "합계(원)"], ["상품명", "총액(원)"], ["상품명", "2박 예산 합계(원)"],
])
def test_aggregate_is_not_the_price_of_one_item(head):
    row = ["노트", *([2] if len(head) == 3 else []), 2000]
    grid = [head, row.copy()]
    card = {"name": "노트", "quotes": [
        {"amount": "2,000원", "label": "정가 2,000원", "struck": True},
        {"amount": "1,000원", "label": "판매가 1,000원", "struck": False}]}
    correct_prices(grid, [card], web_read=True, request="2박 출장 예산표", changes=[])
    assert grid[1] == row


@pytest.mark.parametrize("boundary", [
    "오후 6시 이전은 제외하고", "오후 6시 이전은 빼고", "오후 6시 이전 말고",
    "오후 6시 이전이 아닌", "오후 5시 또는 6시 이전", "오후 6시 이전 또는 이후",
    "17 또는 18시 이전", "18시 이전 및 이후", "오후 6시 상영은 제외하고",
])
def test_uncertain_boundary_marks_and_preserves(boundary):
    args = {"format": "xlsx", "rows": [HEAD, ROWS[0]]}
    out = checked_write_arguments("local_write_document", args, ASK.replace("저녁 6시 이후", boundary),
                                  [source([ROWS[0]], "가온점 12월 1일")])
    assert out["rows"][1:] == [[*ROWS[0], "원문 대조 못 함"]]


def written(path, rows, step):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    book.save(path)
    book.close()
    return {"tool": "local_write_document", "ok": True, "step": step, "evidence": {"output_path": str(path)}}


@pytest.mark.parametrize("schedule", [True, False])
def test_corrupt_shared_string_is_unknown(tmp_path, schedule):
    path = tmp_path / "schedule.xlsx"
    step = written(path, [HEAD, ROWS[0], ROWS[-1]], 2)
    with ZipFile(BytesIO(path.read_bytes())) as original, ZipFile(path, "w") as out:
        for member in original.infolist():
            data = original.read(member)
            if member.filename == "xl/worksheets/sheet1.xml":
                data, n = re.subn(b'<c r="A3".*?</c>', b'<c r="A3" t="s"><v>999</v></c>', data)
                assert n == 1
            out.writestr(member, data)
    steps = [source(ROWS, "가온점 12월 1일"), step]
    if schedule:
        status = saved_schedule_status(ASK, steps)
        assert status["partial"] and status["unread_files_or_sheets"] == 1 and not status["bindings"]
    else:
        assert saved_cell_evidence(ASK, steps) == []


def test_only_schedule_artifacts_enter_the_count(tmp_path):
    schedule = written(tmp_path / "schedule.xlsx", [HEAD, ROWS[0]], 2)
    budget = written(tmp_path / "budget.xlsx", [["수량", "합계"], [2, 2000]], 3)
    steps = [source(ROWS, "가온점 12월 1일"), budget]
    ask = ASK.replace("3편", "1편")
    assert saved_schedule_status(ask, steps)["partial"]
    status = saved_schedule_status(ask, steps + [schedule])
    assert not status["partial"] and status["verified_titles"] == 1
    assert status["paths"] == [schedule["evidence"]["output_path"]]
    assert status["unverified_rows"] == 0


@pytest.mark.parametrize("redirect", [False, True])
def test_closing_open_keeps_the_observed_query(monkeypatch, redirect):
    worker = BrowserWorker.__new__(BrowserWorker)
    origin = "https://example.test/list"
    target = "https://example.test/search?q=pen&branch=A"
    page = SimpleNamespace(url=origin)
    marker = {"url": origin, "subject": "pen", "target": {"tag": "a", "href": target}}
    args = {"url": target, "__closing_read": marker}
    seen = []
    def goto(page, url):
        seen.append(url)
        page.url = url.split("&")[0] if redirect else url
    monkeypatch.setattr(worker, "_goto_checked", goto)
    monkeypatch.setattr(worker, "_wait_until_operable", lambda page: {"count": 1, "ms": 0, "polls": 1})
    monkeypatch.setattr(worker, "_evidence", lambda action, **kw: {"action": action})
    monkeypatch.setattr(worker, "_mark_visited", lambda url: None)
    monkeypatch.setattr(worker, "_search_like_a_person", lambda *args: pytest.fail("관측한 주소를 새 검색으로 바꿈"))
    if redirect:
        with pytest.raises(RuntimeError, match="closing_read"):
            worker._open(page, args)
    else:
        assert worker._open(page, args)["action"] == "opened"
    assert seen == [target]
    assert "__closing_read" not in BrowserAgent._arguments(_call("browser_open", **args)["tool_calls"][0])[1]


def test_browser_dispatch_honors_only_the_gate_observation(opened, monkeypatch):
    worker, page = opened("")
    origin = "https://example.test/list"
    target = "https://example.test/search?q=pen&branch=A"
    page.route("https://example.test/**", lambda route: route.fulfill(
        content_type="text/html", body=f'<a href="{target}">기능사</a>'))
    page.goto(origin)
    monkeypatch.setattr(worker, "_current_page", lambda: page)
    monkeypatch.setattr(worker, "_search_like_a_person", lambda *a: pytest.fail("실제 관문에서 관측 표식이 사라짐"))
    step = {"tool": "browser_find", "ok": True, "step": 2, "evidence": {"url": origin},
            "closing_read": {"field": "접수일", "subject": "기능사", "url": origin, "targets": [
                {"tag": "a", "name": "기능사", "ref": "j1", "href": target}]}}
    mark = closing_read("기능사의 접수일, 발표일을 적어 줘", "browser_open", {"url": target}, [step])
    with pytest.raises(RuntimeError, match="closing_read"):
        worker._execute_once("browser_open", {"url": target, "__closing_read": dict(mark)})
    assert page.url == origin
    result = worker._execute_once("browser_open", {"url": target, "__closing_read": mark})
    assert result["url"] == page.url == target


def run_code(tmp_path, prompt, calls, *, bridge=False):
    schemas = []
    class Script:
        def chat_messages(self, messages, **kwargs):
            schemas.append([s["function"]["name"] for s in kwargs.get("tools") or []])
            if len(schemas) <= len(calls):
                name, args = calls[len(schemas) - 1]
                return _call(name, **args)
            return {"role": "assistant", "content": "요청한 상태를 확인했습니다."}
    agent, store, _ = _agent(tmp_path, Script())
    names = {"gen_3d_status", "gen_3d"}
    agent.packs = SimpleNamespace(enabled=lambda: [SimpleNamespace(id="gen3d", tools=names, skills=())],
                                  pack_tools=lambda: names, is_enabled=lambda key: key == "gen3d")
    agent.tools.names = agent.tools.names | names
    agent.tools.ollama_tools = agent.tools.ollama_tools + [
        {"type": "function", "function": {"name": n, "parameters": {"type": "object"}}} for n in sorted(names)]
    if bridge:
        agent.tools = AgentToolCatalog(agent.tools)
    job = store.create_job("chat", prompt, {"prompt": prompt})
    store.claim_next()
    run = agent.run(prompt, job_id=job["id"], model_role="code", plan_push=False)
    return schemas, run.steps


def test_targeted_prohibition_preserves_read_only_pack_tool(tmp_path):
    schemas, steps = run_code(tmp_path, "테스트 파일은 절대 수정하지 마. gen_3d_status로 기존 작업 상태를 확인해 줘",
                              [(CODE_PACK_MENU, {"pack": "gen3d"}), ("gen_3d_status", {})])
    assert any("gen_3d_status" in names for names in schemas)
    assert all("gen_3d" not in names for names in schemas)
    assert any(step["tool"] == "gen_3d_status" and step["ok"] for step in steps)


def test_targeted_prohibition_preserves_read_only_bridge_dispatch(tmp_path):
    prompt = "테스트 파일은 절대 수정하지 마. 기존 작업 상태를 확인해 줘"
    args = {"pack": "gen3d", "tool": "gen_3d_status"}
    schemas, steps = run_code(tmp_path, prompt, [(CODE_PACK_MENU, args),
        (CODE_PACK_MENU, {**args, "arguments": {}}),
        (CODE_PACK_MENU, {**args, "tool": "gen_3d", "arguments": {}})], bridge=True)
    assert schemas[0] and all(names == schemas[0] for names in schemas)
    assert any(step["tool"] == "gen_3d_status" and step["ok"] for step in steps)
    assert not any(step["tool"] == "gen_3d" and step["ok"] for step in steps)
    assert any("unknown_pack_tool" in str(step) for step in steps)


def test_preview_appends_after_previously_opened_pack(tmp_path):
    schemas, _ = run_code(tmp_path, "도구 상태를 확인해 줘", [(CODE_PACK_MENU, {"pack": "gen3d"}),
                           ("local_write_file", {"path": "result.html", "content": "<p>test</p>"})])
    before, after = schemas[1:3]
    assert "gen_3d_status" in before and "browser_open" not in before and "browser_open" in after
    assert after[:len(before)] == before
