"""A local form remembers a selection from the previous visit."""
import ast
from functools import lru_cache
import json
import subprocess

import pytest
from playwright.sync_api import sync_playwright

from alture_jarvis import agent as agent_module, browser as browser_module
from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig
from alture_jarvis.models import ToolResult
from test_agent import _agent


CHOICES = '<div role="tablist"><button type="button" role="tab" aria-selected="true">편도</button><button type="button" role="tab" aria-selected="false">왕복</button></div>'
GOAL = "왕복 · 12/4 금 출발 · 12/6 일 복귀"
CLICK = ("browser_click", {"ref": "j1"})
ENTER = ("browser_press", {"ref": "j2", "key": "Enter"})


@lru_cache(maxsize=None)
def baseline_method(module, cls, name):
    filename = module.__name__.rsplit(".", 1)[-1] + ".py"
    try:
        source = subprocess.check_output(["git", "show", "cecda267:tools/alture-jarvis/src/alture_jarvis/" + filename],
                                         stderr=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip("옛 커밋과 대조하는 시험 — 모노레포 기록이 있는 곳에서만 돈다(공개 저장소엔 그 기록이 없다)")
    owner = next(node for node in ast.parse(source).body if isinstance(node, ast.ClassDef) and node.name == cls)
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == name)
    namespace = vars(module).copy()
    exec(compile(ast.Module(body=[method], type_ignores=[]), filename, "exec"), namespace)
    return namespace[name]


@pytest.fixture
def form(tmp_path):
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o",
                          browser_headless=True, browser_visual_overlay=False, browser_read_only=False)
    worker = BrowserWorker(config)
    def start():
        driver = sync_playwright().start()
        chrome = driver.chromium.launch()
        context = chrome.new_context(offline=True)
        page = context.new_page()
        worker._context, worker._page = context, page
        worker._current_page = lambda: page
        worker._adopt_new_window = lambda *a: None
        return driver, chrome, page
    driver, chrome, page = worker._submit(start)
    def load(body, *, render_results=None):
        html = tmp_path / "search.html"
        on_submit = "document.title=String(+document.title+1);"
        if render_results is not None:
            body += '<output id="results" aria-label="검색 결과"></output>'
        if render_results:
            on_submit += "this.querySelector('output').textContent='검색 결과 1건';"
        html.write_text(f'<meta charset=utf-8><title>0</title><form onsubmit="{on_submit}return false">'
                        + body + '<input type=search data-jarvis-ref="j2"><button type=submit data-jarvis-ref="j1">검색</button></form>', encoding="utf-8")
        worker._submit(lambda: page.goto(html.as_uri()))
    yield worker, load, page
    worker._submit(chrome.close)
    worker._submit(driver.stop)
    worker._executor.shutdown(wait=True)


def run(form, tmp_path, prompt, actions, answer, *, inherited=False):
    worker, _, _ = form
    tmp_path.mkdir(exist_ok=True)
    ag, store, _, model = _agent(tmp_path)
    replies, wire = [], []
    ag.tools.names = {name for name, _ in actions}
    def execute(name, args, **kwargs):
        value = worker.execute(name, args)
        replies.append(value)
        return ToolResult(True, name, result=value)
    ag.gateway.execute = execute
    def chat(messages, **kwargs):
        wire[:] = [m for m in messages if m.get("role") == "tool"]
        if len(replies) < len(actions):
            name, args = actions[len(replies)]
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}
        return {"role": "assistant", "content": answer}
    model.chat_messages = chat
    user = "다시 해 줘" if inherited else prompt
    job = store.create_job("chat", "agent", {"prompt": user})
    store.claim_next()
    result = ag.run(user, job_id=job["id"], origin="chat", plan_push=False,
                    plan_prompt=prompt + "\n" + user if inherited else "")
    return replies, result, json.dumps(wire, ensure_ascii=False).encode()


def assert_search_receipt(form, result, rendered):
    worker, _, page = form
    assert worker._submit(page.title) == "1"
    assert worker._submit(lambda: page.locator("#results").inner_text()) == ("검색 결과 1건" if rendered else "")
    receipts = [s for s in result.steps if "submitted_conditions" in s]
    assert len(receipts) == int(rendered)


def assert_conflict_verdict(result, answer, rendered, contrary):
    assert bool(result.verification.get("selection_conflicts")) is rendered
    assert (result.verification["completion_state"] == "partial") is rendered
    assert result.verification["verified"] is False
    if rendered:
        assert contrary in result.answer.splitlines()[0]
    else:
        assert result.answer.splitlines()[0] == answer


@pytest.mark.parametrize("rendered", [False, True], ids=["title_only", "results"])
@pytest.mark.parametrize("action", [CLICK, ENTER])
def test_wrong_selection_is_held_once_then_graded(form, tmp_path, action, rendered):
    _, load, _ = form
    load(CHOICES, render_results=rendered)
    answer = "왕복 항공편을 확인했습니다."
    replies, result, _ = run(form, tmp_path / "db", GOAL, [action, action], answer, inherited=True)
    assert replies[0]["action"] in {"not_clicked", "not_pressed"}
    assert all(word in replies[0]["instruction"] for word in ("왕복", "편도", "탭"))
    assert_conflict_verdict(result, answer, rendered, "편도")
    assert_search_receipt(form, result, rendered)


@pytest.mark.parametrize("prompt,body", [
    (GOAL, '<input aria-label="도시">'),
    (GOAL, CHOICES.replace("편도", "Round trip").replace("왕복", "One way") + '<label>돌아오는 날<input type=date value=2026-12-06></label>'),
    (GOAL, CHOICES.replace('aria-selected="true"', 'class=active').replace('aria-selected="false"', '')),
    ("편도로 찾아줘", CHOICES),
    ("왕복과 편도를 비교해 줘", CHOICES),
    ("왕복 말고 편도", CHOICES),
    ("왕복은 필요 없어. 화면 조회해 줘", CHOICES),
])
@pytest.mark.parametrize("action", [CLICK, ENTER])
def test_no_proven_conflict_keeps_model_bytes(form, tmp_path, monkeypatch, prompt, body, action):
    _, load, _ = form
    load(body)
    answer = "편도 확인했습니다." if prompt.startswith("편도") else "왕복 확인했습니다."
    with monkeypatch.context() as patch:
        method = "_click" if action == CLICK else "_press"
        patch.setattr(BrowserWorker, method, baseline_method(browser_module, "BrowserWorker", method))
        patch.setattr(agent_module.BrowserAgent, "_record_observation",
                      baseline_method(agent_module, "BrowserAgent", "_record_observation"))
        baseline, _, wire = run(form, tmp_path / "plain", prompt, [action], answer)
    load(body)
    replies, result, actual_wire = run(form, tmp_path / "scoped", prompt, [action], answer)
    assert baseline == replies and wire == actual_wire
    assert not result.verification.get("selection_conflicts")


@pytest.mark.parametrize("prompt,body,want,actual", [
    ("대여일: 12/4", '<label>대여일<input type=date value=2026-12-05></label>', "12/4", "12-05"),
    ("수량: 3", '<label>수량<input type=number value=2></label>', "3", "2"),
    ("성인 2명 아동 1명으로", '<label>성인<input type=number value=3></label><label>아동<input type=number value=1></label>', "2", "3"),
    ("12/4 출발 · 12/6 복귀", '<label>가는 날<input type=date value=2026-12-04></label><label>돌아오는 날<input type=date value=2026-12-07></label>', "12/6", "12-07"),
    ("부산에서 후쿠오카까지", '<label>출발지<input value="후쿠오카"></label><label>도착지<input value="부산"></label>', "부산", "후쿠오카"),
    ("프리미엄으로 조회", '<fieldset><legend>좌석 등급</legend><label><input type=radio name=s checked>일반</label><label><input type=radio name=s>프리미엄</label></fieldset>', "프리미엄", "일반"),
    ("최신순으로 조회", '<div role=group><button type=button aria-pressed=true>추천순</button><button type=button aria-pressed=false>최신순</button></div>', "최신순", "추천순"),
    ("파란색으로 조회", '<div role=radiogroup><span role=radio aria-checked=true>검정색</span><span role=radio aria-checked=false>파란색</span></div>', "파란색", "검정색"),
])
def test_values_and_choice_groups(form, tmp_path, prompt, body, want, actual):
    _, load, _ = form
    load(body)
    replies, _, _ = run(form, tmp_path / "db", prompt, [ENTER], "조회하지 않았습니다.")
    assert replies[0]["action"] == "not_pressed"
    assert want in replies[0]["instruction"] and actual in replies[0]["instruction"]


@pytest.mark.parametrize("correction,answer", [
    (False, "요청은 왕복이지만 편도만 확인했습니다."),
    (False, "왕복 여부를 확인하지 못했습니다."),
    (False, "왕복 검색 결과는 편도로 확인했습니다."),
    (False, "왕복 항공편은 문의했고 출발지만 확인했습니다."),
    (True, "왕복 확인했습니다."),
])
def test_only_asserted_conditions_of_last_search_count(form, tmp_path, correction, answer):
    _, load, _ = form
    fix = '<button data-jarvis-ref=j3 type=button onclick="for (const t of document.querySelectorAll(\'[role=tab]\')) t.ariaSelected=String(t.innerText===\'왕복\')">바꾸기</button>'
    load(CHOICES + fix)
    actions = [CLICK, ENTER]
    if correction:
        actions += [("browser_click", {"ref": "j3"}), ENTER]
    replies, result, _ = run(form, tmp_path / "db", GOAL, actions, answer)
    assert replies[0]["action"] == "not_clicked"
    assert not result.verification.get("selection_conflicts")
    assert result.answer.splitlines()[0] == answer


@pytest.mark.parametrize("rendered", [False, True], ids=["title_only", "results"])
def test_return_leg_claim_without_price_or_trip_word(form, tmp_path, rendered):
    _, load, _ = form
    load(CHOICES, render_results=rendered)
    request = "부산에서 후쿠오카까지 이번주 금요일에 출발해서 일요일날 돌아오는걸로"
    answer = "12월 4일(금) 출발 · 12월 6일(일) 복귀 항공권을 확인했습니다."
    replies, result, _ = run(form, tmp_path / "db", request, [CLICK, ENTER], answer, inherited=True)
    assert replies[0]["action"] == "not_clicked"
    assert_conflict_verdict(result, answer, rendered, "편도")
    assert_search_receipt(form, result, rendered)


@pytest.mark.parametrize("answer,rendered,conflict", [
    pytest.param("12월 6일 복귀 항공편을 확인했습니다.", False, False, id="title_only"),
    ("12월 6일 복귀 항공편을 확인했습니다.", True, True),
    ("12/4 출발 항공편을 확인했습니다.", True, False),
    ("12월 6일 복귀 확인?", True, False), ("12/6 복귀를 확인할 수 없습니다.", True, False),
])
def test_date_assertion_needs_the_same_field(form, tmp_path, answer, rendered, conflict):
    _, load, _ = form
    load('<label>돌아오는 날<input type=date value=2026-12-07></label>', render_results=rendered)
    _, result, _ = run(form, tmp_path / "db", GOAL, [CLICK, ENTER], answer)
    if conflict or not rendered:
        assert_conflict_verdict(result, answer, rendered, "12-07")
    else:
        assert not result.verification.get("selection_conflicts")
    assert_search_receipt(form, result, rendered)


@pytest.mark.parametrize("action", ["다음", "다음 달"])
def test_next_step_is_distinct_from_calendar_navigation(form, tmp_path, action):
    worker, load, page = form
    load(CHOICES)
    worker._submit(lambda: page.locator('[data-jarvis-ref=j1]').evaluate("(b,name)=>b.textContent=name", action))
    replies, _, _ = run(form, tmp_path / "db", GOAL, [CLICK], "화면을 봤습니다.")
    assert (replies[0]["action"] == "not_clicked") == (action == "다음")


def test_different_form_is_not_evidence(form, tmp_path):
    _, load, _ = form
    load(CHOICES + '</form><form onsubmit="return false">')
    replies, result, _ = run(form, tmp_path / "db", GOAL, [CLICK], "왕복 확인했습니다.")
    assert replies[0]["action"] == "clicked" and not result.verification.get("selection_conflicts")


@pytest.mark.parametrize("body,should_hold", [
    ('<select aria-label="아동"><option>1명</option><option>2명</option></select>', False),
    ('<select aria-label="성인"><option>1명</option><option>2명</option></select>', True),
])
def test_numeric_select_belongs_to_its_label(form, tmp_path, body, should_hold):
    _, load, _ = form
    load(body)
    replies, _, _ = run(form, tmp_path / "db", "성인 2명으로", [ENTER], "화면을 봤습니다.")
    assert (replies[0]["action"] == "not_pressed") is should_hold


def test_a_positive_answer_without_a_dispatched_search_has_no_verdict(form, tmp_path):
    _, load, _ = form
    load(CHOICES)
    replies, result, _ = run(form, tmp_path / "db", GOAL, [ENTER], "왕복 확인했습니다.")
    assert replies[0]["action"] == "not_pressed"
    assert "selection_conflicts" not in result.verification


def test_later_unreadable_selection_replaces_a_conflict(form, tmp_path):
    _, load, _ = form
    hide = '<button data-jarvis-ref=j3 type=button onclick="for (const t of document.querySelectorAll(\'[role=tab]\')) t.removeAttribute(\'aria-selected\')">편집</button>'
    load(CHOICES + hide)
    replies, result, _ = run(form, tmp_path / "db", GOAL, [CLICK, ENTER, ("browser_click", {"ref":"j3"}), ENTER],
                             "왕복 확인했습니다.")
    assert replies[0]["action"] == "not_clicked"
    assert "selection_conflicts" not in result.verification


@pytest.mark.parametrize("rendered", [False, True], ids=["title_only", "results"])
@pytest.mark.parametrize("tool", ["browser_click_at", "browser_type_at"])
def test_coordinate_submit_keeps_the_same_contract(form, tmp_path, tool, rendered):
    worker, load, page = form
    load(CHOICES, render_results=rendered)
    ref = "j1" if tool == "browser_click_at" else "j2"
    box = worker._submit(lambda: page.locator(f'[data-jarvis-ref="{ref}"]').bounding_box())
    args = {"x": int(box["x"] + box["width"] / 2), "y": int(box["y"] + box["height"] / 2)}
    if tool == "browser_type_at":
        args.update(text="표", submit=True)
    answer = "왕복 항공편을 확인했습니다."
    replies, result, _ = run(form, tmp_path / "db", GOAL, [(tool, args), ENTER], answer)
    assert replies[0]["action"] in {"not_pressed", "not_clicked"}
    assert_conflict_verdict(result, answer, rendered, "편도")
    assert_search_receipt(form, result, rendered)


def test_asked_toggle_is_explicitly_off(form, tmp_path):
    _, load, _ = form
    load('<button aria-pressed=false type=button>직항만</button>')
    replies, _, _ = run(form, tmp_path / "db", "직항만 조회", [ENTER], "화면을 봤습니다.")
    assert replies[0]["action"] == "not_pressed" and "선택 안 됨" in replies[0]["instruction"]


def test_named_endpoints_are_bound_to_their_field(form, tmp_path):
    _, load, _ = form
    load('<label>출발<input value=후쿠오카></label><label>도착<input value=부산></label>')
    replies, _, _ = run(form, tmp_path / "db", "출발: 부산 · 도착: 후쿠오카", [ENTER], "화면을 봤습니다.")
    assert replies[0]["action"] == "not_pressed"
    assert "부산" in replies[0]["instruction"] and "후쿠오카" in replies[0]["instruction"]
