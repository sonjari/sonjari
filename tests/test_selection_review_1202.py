"""Review reproductions on a disposable, offline Chromium context."""

import json

import pytest

from alture_jarvis import agent as am, browser as bm
from alture_jarvis.models import ToolResult
import test_form_selection_1202 as local_forms
from test_agent import _agent
from test_form_selection_1202 import CHOICES, CLICK, ENTER, baseline_method


form = local_forms.form


def setup_form(form, controls=CHOICES, submit="검색", results=True):
    worker, load, page = form
    load(controls + '<output id="results" aria-label="검색 결과"></output>')

    def setup():
        page.locator("form").first.evaluate(
            """(f, opts) => {
          f.id='lookup'; f.querySelector('#results').setAttribute('form',f.id);
          const b=f.querySelector('[data-jarvis-ref=j1]'); b.textContent=opts.submit;
          b.setAttribute('aria-controls','results');
          window.count=0; f.onsubmit=e=>{
            e.preventDefault(); window.count++;
            if(opts.results && e.submitter?.textContent!=='다음')
              f.querySelector('output').textContent='검색 결과 '+window.count;
          };
        }""",
            {"results": results, "submit": submit},
        )

    worker._submit(setup)


def job(form, path, goal, actions, answer="왕복 항공편을 확인했습니다.", *, after=None):
    worker, _, _ = form
    path.mkdir(exist_ok=True)
    agent, store, _, model = _agent(path)
    replies, bodies = [], []
    agent.tools.names = {name for name, args in actions}
    agent.tools.ollama_tools = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": "로컬 폼 입력",
                "parameters": {
                    "type": "object",
                    "properties": {"ref": {"type": "string"}},
                },
            },
        }
        for name in sorted(agent.tools.names)
    ]

    def execute(name, args, **kw):
        reply = worker.execute(name, args)
        replies.append(reply)
        if after:
            after(len(replies), agent, kw["job_id"])
        return ToolResult(True, name, result=reply)

    def chat(messages, **kwargs):
        bodies.append(
            json.dumps({"messages": messages, **kwargs}, ensure_ascii=False).encode()
        )
        if len(replies) < len(actions):
            name, args = actions[len(replies)]
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": name, "arguments": args}}],
            }
        return {"role": "assistant", "content": answer}

    agent.gateway.execute = execute
    model.chat_messages = chat
    record = store.create_job("chat", "agent", {"prompt": goal})
    store.claim_next()
    result = agent.run(goal, job_id=record["id"], origin="chat", plan_push=False)
    return replies, result, bodies


@pytest.mark.parametrize(
    "goal,html",
    [
        (
            "왕복 항공편을 찾아줘",
            '<div class=trip>왕복</div><section aria-label="광고 예시">'
            + CHOICES
            + "</section>",
        ),
        (
            "부산에서 후쿠오카까지",
            "<select aria-label=출발지><option selected>PUS</option><option>후쿠오카</option></select><input aria-label=도착지 value=후쿠오카>",
        ),
    ],
)
def test_group_and_field_owner(form, tmp_path, goal, html):
    setup_form(form, html)
    replies, result, _ = job(form, tmp_path / "db", goal, [CLICK, ENTER])
    assert all("selection_conflicts" not in r for r in replies)
    assert (
        not result.verification.get("selection_conflicts")
        and not result.verification["verified"]
    )


@pytest.mark.parametrize(
    "goal,html",
    [
        (
            "12월 4일 출발",
            '<input lang=en-GB aria-label="departure date" value="04/12">',
        ),
        (
            "TYO → ICN",
            "<input aria-label=출발지 value=NRT><input aria-label=도착지 value=ICN>",
        ),
    ],
)
def test_ambiguous_date_or_airport(form, tmp_path, goal, html):
    setup_form(form, html)
    replies, result, _ = job(form, tmp_path / "db", goal, [CLICK, ENTER])
    assert all("selection_conflicts" not in r for r in replies)
    assert (
        not result.verification.get("selection_conflicts")
        and not result.verification["verified"]
    )


@pytest.mark.parametrize(
    "required,has_results,count", [(True, True, 0), (False, False, 1)]
)
def test_no_result_receipt(form, tmp_path, required, has_results, count):
    worker, _, page = form
    setup_form(
        form, CHOICES + ("<input required>" if required else ""), results=has_results
    )
    replies, result, _ = job(
        form, tmp_path / "db", "왕복 찾아줘", [CLICK, ENTER], "왕복 확인했습니다."
    )
    assert (
        replies[0]["action"] == "not_clicked"
        and worker._submit(lambda: page.evaluate("count")) == count
    )
    assert not any("submitted_conditions" in step for step in result.steps)
    assert not result.verification["verified"] and not result.verification.get(
        "selection_conflicts"
    )


@pytest.mark.parametrize("stage,conflict", [("항공편 보기", False), ("다음", True)])
def test_last_results_not_next_step(form, tmp_path, stage, conflict):
    worker, _, page = form
    setup_form(form)

    def change(i, agent, key):
        if i == 2:
            worker._submit(
                lambda: page.evaluate(
                    """stage=>{
              document.querySelector('[data-jarvis-ref=j1]').textContent=stage;
              if(stage==='다음') document.querySelector('[role=tablist]').remove();
              else for(const t of document.querySelectorAll('[role=tab]')) t.ariaSelected=String(t.textContent==='왕복');
            }""",
                    stage,
                )
            )

    _, result, _ = job(
        form, tmp_path / "db", "왕복 찾아줘", [CLICK, ENTER, CLICK], after=change
    )
    assert bool(result.verification.get("selection_conflicts")) is conflict


@pytest.mark.parametrize(
    "answer,conflict",
    [
        ("왕복 메뉴 위치를 확인했습니다.", False),
        ("왕복 항공편을 모두 확인했습니다.", True),
    ],
)
def test_confirmation_object(form, tmp_path, answer, conflict):
    setup_form(form)
    _, result, _ = job(form, tmp_path / "db", "왕복 찾아줘", [CLICK, ENTER], answer)
    assert bool(result.verification.get("selection_conflicts")) is conflict
    if conflict:
        assert (
            result.verification["completion_state"] == "partial"
            and "편도" in result.answer.splitlines()[0]
        )


def test_banner_does_not_repeat_hold(form, tmp_path):
    worker, _, page = form
    setup_form(form)

    def banner(i, agent, key):
        worker._submit(
            lambda: page.evaluate(
                "document.body.prepend(document.createElement('div'))"
            )
        )

    replies, _, _ = job(
        form, tmp_path / "db", "왕복 찾아줘", [CLICK, ENTER, CLICK], after=banner
    )
    assert [r["action"] for r in replies] == ["not_clicked", "pressed", "clicked"]


@pytest.mark.parametrize("submit", ["검색", "다음"])
def test_unknown_is_not_verified(form, tmp_path, submit):
    setup_form(
        form,
        CHOICES.replace('aria-selected="true"', "class=active").replace(
            'aria-selected="false"', ""
        ),
        submit=submit,
    )
    replies, result, _ = job(
        form, tmp_path / "db", "왕복 찾아줘", [CLICK], "왕복 확인했습니다."
    )
    assert replies[0]["action"] == "clicked" and not result.verification.get(
        "selection_conflicts"
    )
    assert not result.verification["verified"]


@pytest.mark.parametrize("action", [CLICK, ENTER, "iframe", "frame_enter"])
def test_native_submitter_and_frame(form, tmp_path, action):
    worker, _, page = form
    setup_form(form, submit="항공편 보기")
    if isinstance(action, str):

        def framed():
            html = page.content()
            page.set_content('<iframe style="width:700px;height:250px"></iframe>')
            frame = page.frames[-1]
            frame.set_content(html)
            selector = (
                "[data-jarvis-ref=j1]" if action == "iframe" else "[data-jarvis-ref=j2]"
            )
            return frame.locator(selector).bounding_box()

        box = worker._submit(framed)
        args = {
            "x": int(box["x"] + box["width"] / 2),
            "y": int(box["y"] + box["height"] / 2),
        }
        if action == "frame_enter":
            args.update(text="표", submit=True)
        action = ("browser_type_at" if "text" in args else "browser_click_at", args)
    replies, _, _ = job(form, tmp_path / "db", "왕복 찾아줘", [action])
    assert replies[0]["action"] in {"not_pressed", "not_clicked"}


@pytest.mark.parametrize("steer", [True, False])
def test_independent_instruction_preserves_trip(form, tmp_path, steer):
    setup_form(form)

    def note(i, agent, key):
        if i == 1 and steer:
            agent.steer(key, "영어로 답해 줘")

    goal = (
        "왕복 항공권을 찾아줘" if steer else "왕복 항공권을 찾아줘. 숙소는 필요 없어."
    )
    actions = (
        [("browser_press", {"ref": "j2", "key": "Tab"}), CLICK] if steer else [CLICK]
    )
    replies, _, _ = job(form, tmp_path / "db", goal, actions, after=note)
    assert replies[-1]["action"] == "not_clicked"


@pytest.mark.parametrize("conflict", [False, True])
def test_full_model_requests(form, tmp_path, monkeypatch, conflict):
    goal = "왕복 항공편을 찾아줘"
    controls = (
        CHOICES
        if conflict
        else CHOICES.replace("왕복", "TEMP")
        .replace("편도", "왕복")
        .replace("TEMP", "편도")
    )
    monkeypatch.setattr(am, "now_line_ko", lambda: "날짜 고정")
    setup_form(form, controls)
    with monkeypatch.context() as m:
        for mod, cls, names in [
            (am, am.BrowserAgent, ["run", "_record_observation", "_apply_steer"]),
            (bm, bm.BrowserWorker, ["_click", "_press", "_submit"]),
        ]:
            for name in names:
                m.setattr(cls, name, baseline_method(mod, cls.__name__, name))
        _, _, base = job(form, tmp_path / "base", goal, [CLICK, ENTER])
    setup_form(form, controls)
    replies, _, current = job(form, tmp_path / "current", goal, [CLICK, ENTER])
    assert len(base) == len(current) == 3 and json.loads(base[0])["tools"]
    assert base[0] == current[0]
    if not conflict:
        assert current == base
        return
    assert replies[0]["action"] == "not_clicked"
    # The same first warning stays in the transcript. Every other byte,
    # including the following ordinary tool response, must survive unchanged.
    warning_index = None
    for expected, actual in zip(base[1:], current[1:]):
        old, new = map(json.loads, (expected, actual))
        changed = [
            i
            for i, (a, b) in enumerate(zip(old["messages"], new["messages"]))
            if a != b
        ]
        assert len(changed) == 1
        index = changed[0]
        assert new["messages"][index]["role"] == "tool"
        assert warning_index is None or warning_index == index
        warning_index = index
        new["messages"][index]["content"] = old["messages"][index]["content"]
        assert json.dumps(new, ensure_ascii=False).encode() == expected


@pytest.mark.parametrize("exposes_state", [True, False])
def test_original_itinerary_requires_readable_result(form, tmp_path, exposes_state):
    controls = (
        CHOICES if exposes_state else CHOICES.replace("aria-selected", "data-selected")
    )
    setup_form(form, controls)
    request = "부산에서 후쿠오카까지 이번주 금요일에 출발해서 일요일날 돌아오는걸로"
    answer = "12월 4일(금) 출발 · 12월 6일(일) 복귀 항공권을 확인했습니다."
    replies, result, _ = job(form, tmp_path / "db", request, [CLICK, ENTER], answer)
    assert ("selection_conflicts" in replies[0]) is exposes_state
    assert bool(result.verification.get("selection_conflicts")) is exposes_state
    if exposes_state:
        assert (
            result.verification["completion_state"] == "partial"
            and "편도" in result.answer.splitlines()[0]
        )
    else:
        assert not result.verification["verified"]


def test_steer_replaces_only_requested_axis(form, tmp_path):
    setup_form(form, CHOICES + '<input type=date aria-label=출발일 value="2026-12-05">')

    def correct(i, agent, key):
        if i == 1:
            agent.steer(key, "왕복 대신 편도로")

    replies, _, _ = job(
        form, tmp_path / "db", "왕복 12월 4일 출발", [CLICK, ENTER], after=correct
    )
    assert {f["wanted"] for f in replies[0]["selection_conflicts"]} == {
        "왕복",
        "12월 4일",
    }
    assert [f["wanted"] for f in replies[1]["selection_conflicts"]] == ["12월 4일"]


def test_steer_after_results_retires_old_condition(form, tmp_path):
    setup_form(form)

    def change(i, agent, key):
        if i == 2:
            agent.steer(key, "왕복 대신 편도로")

    _, result, _ = job(
        form, tmp_path / "db", "왕복 항공편 찾아줘", [CLICK, ENTER], after=change
    )
    assert any(step.get("submitted_conditions") for step in result.steps)
    assert not result.verification.get("selection_conflicts")


@pytest.mark.parametrize(
    "heading,receipt",
    [
        ("검색 결과", True),
        ("날짜를 다시 선택하세요", False),
        ("검색 결과를 불러올 수 없습니다", False),
    ],
)
def test_native_navigation_needs_result_document(form, tmp_path, heading, receipt):
    worker, _, page = form
    setup_form(form)
    destination = tmp_path / "result.html"
    destination.write_text(
        "<meta charset=utf-8><h1>" + heading + "</h1>", encoding="utf8"
    )
    worker._submit(
        lambda: page.locator("form").evaluate(
            "(f,url)=>{f.onsubmit=null; f.action=url}", destination.as_uri()
        )
    )
    _, result, _ = job(form, tmp_path / "db", "왕복 항공편 찾아줘", [CLICK, ENTER])
    assert worker._submit(lambda: page.locator("h1").inner_text()) == heading
    assert any("submitted_conditions" in s for s in result.steps) is receipt
    assert bool(result.verification.get("selection_conflicts")) is receipt


def test_result_grade_is_about_the_asserted_subject(form, tmp_path):
    setup_form(form)
    _, result, _ = job(
        form,
        tmp_path / "db",
        "왕복 항공편 찾아줘",
        [CLICK, ENTER],
        "왕복 항공편은 문의했고 출발지만 확인했습니다.",
    )
    assert any(step.get("submitted_conditions") for step in result.steps)
    assert not result.verification.get("selection_conflicts")


@pytest.mark.parametrize("label", ["검색 중…", "조회 오류", "Loading results"])
def test_pending_or_failed_panel_is_not_a_result(form, tmp_path, label):
    worker, _, page = form
    setup_form(form)
    worker._submit(
        lambda: page.locator("form").evaluate(
            "(f,t)=>{f.onsubmit=e=>{e.preventDefault(); f.querySelector('output').innerText=t}}",
            label,
        )
    )
    _, result, _ = job(form, tmp_path / "db", "왕복 항공편 찾아줘", [CLICK, ENTER])
    assert not any("submitted_conditions" in s for s in result.steps)
    assert (
        not result.verification.get("selection_conflicts")
        and not result.verification["verified"]
    )


def test_submit_handler_uses_state_after_click(form, tmp_path):
    worker, _, page = form
    setup_form(form)
    worker._submit(
        lambda: page.locator("[data-jarvis-ref=j1]").evaluate("""b=>b.onclick=()=>{
        for(const t of document.querySelectorAll('[role=tab]')) t.ariaSelected=String(t.textContent==='왕복');
    }""")
    )
    _, result, _ = job(form, tmp_path / "db", "왕복 항공편 찾아줘", [CLICK, ENTER])
    assert any("submitted_conditions" in s for s in result.steps)
    assert not result.verification.get("selection_conflicts")


@pytest.mark.parametrize("button", ["저장", "검색 설정"])
def test_non_search_action_inside_form(form, tmp_path, button):
    setup_form(form, submit=button)
    replies, result, _ = job(form, tmp_path / "db", "왕복 항공편 찾아줘", [CLICK])
    assert replies[0]["action"] == "clicked"
    assert not result.verification.get("selection_conflicts")


def test_unresolved_new_submission_cannot_grade_old_result(form, tmp_path):
    worker, _, page = form
    setup_form(form)

    def change(i, agent, key):
        if i == 2:
            worker._submit(
                lambda: page.locator("form").evaluate("""f=>{
              for (const t of f.querySelectorAll('[role=tab]')) t.ariaSelected=String(t.textContent==='왕복');
              f.onsubmit=e=>{e.preventDefault(); f.querySelector('output').textContent='조회 중'};
            }""")
            )

    _, result, _ = job(
        form, tmp_path / "db", "왕복 항공편 찾아줘", [CLICK, ENTER, CLICK], after=change
    )
    assert sum("submitted_conditions" in s for s in result.steps) == 1
    assert (
        not result.verification.get("selection_conflicts")
        and not result.verification["verified"]
    )
