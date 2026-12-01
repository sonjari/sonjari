"""Regression cases from the review of the 12/01 browser changes."""
import ast
from contextvars import ContextVar
import dataclasses
import json
import subprocess
import time
from types import SimpleNamespace

import pytest

from alture_jarvis import agent as agent_module, browser as browser_module, stage_timing, tool_gateway
from alture_jarvis.agent import BrowserAgent
from alture_jarvis.browser import BrowserWorker
from alture_jarvis.events import EventBus
from alture_jarvis.jobs import JobStore
from alture_jarvis.models import RiskLevel
from alture_jarvis.plan import planning_prompt
from alture_jarvis.runtime import JarvisRuntime
from alture_jarvis.task_contract import compile_task_contract

GOAL = "네이버 항공권에서 부산에서 후쿠오카까지 금요일 출발 일요일 복귀 최저가 알아봐줘"
RETRY = "다시 해 줘"
HOME = "https://www.naver.com/"


def turn(key, text, state="partial", *, age=2, failed=(), steer=(), **kw):
    stamp = time.time() - age
    steps = [{"tool": "browser_open", "arguments": {"url": url}, "ok": False,
              "error": "Page.goto: net::ERR_BLOCKED_BY_RESPONSE"} for url in failed]
    verification = {"completion_state": state, "failed_steps": len(steps)}
    payload = {"session_id": "room", "prompt": text, **kw}
    job = {"id": key, "kind": "chat", "status": "completed", "finished_at": stamp, "payload": payload,
           "result": {"completion_state": state, "agent_trace": {"steps": steps, "verification": verification}}}
    rows = [{"role": "user", "content": kw.get("display_prompt", text), "created_at": stamp,
             "metadata": {"job_id": key, "steer_notes": list(steer)}},
            {"role": "assistant", "content": "가격표를 엑셀 파일로 만들어 줘", "created_at": stamp,
             "metadata": {"job_id": key, "agent_verification": verification}}]
    return job, rows


def runtime(*turns):
    obj = object.__new__(JarvisRuntime)
    jobs = {job["id"]: job for job, _ in turns}
    rows = [r for _, pair in turns for r in pair]
    obj.memory = SimpleNamespace(recent=lambda *a, **kw: rows)
    obj.store = SimpleNamespace(get_job=jobs.get)
    obj._session_id = lambda payload: payload["session_id"]
    return obj


def test_late_review_retry(tmp_path):
    original = turn("old", "마지막 요청: 검토만\n남은 할 일: 가격표를 엑셀 파일로 만들어 줘",
                    handoff_direction="review", display_prompt="검토만")
    rt = runtime(original)
    rt._remember_late_steer(original[0], [RETRY])
    assert not rt._late_steer_base("room", RETRY)
    text, read_only = rt._retry_contract("room", RETRY)
    assert read_only and "검토" in text and "엑셀" not in text

    legacy = turn("old", "남은 할 일: 가격표를 엑셀 파일로 만들어 줘", handoff_direction="review")
    assert runtime(legacy)._retry_contract("room", RETRY) is None

    delegated = turn("old", "검토만", delegated_repo="isolated", delegated_check="review")
    assert runtime(delegated)._retry_contract("room", RETRY) is None
    local = runtime(turn("old", "초안을 저장해 줘", project_folder="first"))
    assert local._retry_contract("room", RETRY, {"project_folder": "second"}) is None
    assert local._retry_contract("room", RETRY, {"project_folder": "first", "attachments": ["new"]}) is None

    from test_agent import _agent
    agent, store, _, _ = _agent(tmp_path)
    job = store.create_job("chat", "agent", {"prompt": RETRY})
    store.claim_next()
    result = agent.run(RETRY, job_id=job["id"], plan_prompt=text + "\n" + RETRY, read_only=read_only,
                       origin="chat", plan_push=False)
    assert result.contract["side_effect_policy"] == "read_only"
    assert "mutate_or_create" not in str(result.contract["clauses"])


def test_cancelled_save():
    rt = runtime(turn("old", "초안을 저장해 줘", steer=["한국어로", "저장은 취소하고 읽기만"]))
    text = rt._unfinished_turn_base("room", "그거 계속")
    assert "읽기만" in text and "저장해 줘" not in text
    assert rt._retry_contract("room", "그거 계속")[1]
    assert "초안" in text and "한국어로" in text
    assert all("mutate_or_create" not in c.operations for c in compile_task_contract(text).clauses)

    ambiguous = runtime(turn("a", "초안을 저장해 줘", steer=["저장 단계는 빼 줘"]))
    assert ambiguous._retry_contract("room", RETRY) is None

    revised = runtime(turn("a", "금요일에 읽기만 해 줘", steer=["금요일 말고 토요일로", "토요일 대신 일요일로"]))
    text, read_only = revised._retry_contract("room", RETRY)
    assert read_only and "일요일에" in text and "금요일" not in text and "토요일" not in text


@pytest.mark.parametrize("state,age", [("complete", 2), ("partial", 3 * 86400), ("complete", 3 * 86400)])
def test_done_or_old(state, age):
    rt = runtime(turn("a", "초안을 저장해 줘", state, age=age))
    assert not rt._unfinished_turn_base("room", "그거 계속")


def test_pivot():
    original = turn("a", GOAL)
    for prompt in ["다시 생각해 보니 다른 걸 해 줘", "그거 대신 해 줘", "그거 말고 해 줘",
                   "다시 말해 줘", "다시 구글에 들어가 줘"]:
        assert runtime(original)._unfinished_turn_base("room", prompt) == ""
        assert planning_prompt(prompt, original[1]) == prompt


@pytest.mark.parametrize("probe,failed,joins", [
    ("네이버 쇼핑 막힌 건가? 들어가 줘", [HOME], False),
    ("네이버 그냥 들어가 줘", [HOME] * 4, True),
    ("네이버 그냥 들어가 줘", ["https://unrelated.test/"] * 4, False),
])
def test_failed_target(probe, failed, joins):
    rt = runtime(turn("a", GOAL, failed=[HOME]), turn("b", probe, "complete", failed=failed))
    assert (GOAL in rt._unfinished_turn_base("room", RETRY)) is joins


def card(name, label, amount):
    return {"name": name, "href": "https://shop.test/" + name, "quotes": [
        {"label": label, "amount": amount, "struck": False}]}


def prices(tmp_path, answer, cards, request="상품A 금액 알아봐줘"):
    from test_agent import _agent
    from alture_jarvis.models import ToolResult
    tmp_path.mkdir()
    ag, store, _, model = _agent(tmp_path)
    url = "https://shop.test/"
    evidence = {"action": "extracted", "url": url, "price_snapshot": {"url": url, "cards": cards}}
    evidence["text"] = "\n".join(q["label"] for c in cards for q in c["quotes"])
    ag._page_bodies = lambda *args: {url: evidence["text"]}
    ag.tools.names = {"browser_extract"}
    ag.gateway.execute = lambda tool, args, **kw: ToolResult(True, tool, result=evidence)
    def chat(messages, **kwargs):
        if any(m.get("role") == "tool" for m in messages):
            return {"role": "assistant", "content": answer}
        return {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "browser_extract", "arguments": {}}}]}
    model.chat_messages = chat
    job = store.create_job("chat", "agent", {"prompt": RETRY})
    store.claim_next()
    result = ag.run(RETRY, job_id=job["id"], plan_prompt=request + "\n" + RETRY,
                    origin="chat", plan_push=False)
    verified = result.verification
    conflict = verified.get("conflicting_prices", [])
    assert (verified["completion_state"] == "partial") == bool(conflict)
    return verified.get("unbound_price_rows", []), conflict


@pytest.mark.parametrize("label,amount", [("회원 49,700원", "49,700원"), ("Member price: ₩49,700", "₩49,700")])
def test_equivalent_price(tmp_path, label, amount):
    answer = "| 구분 | 금액 |\n| --- | --- |\n| 회원 가격 | 49,700원 |\n| 일반 가격 | 103,200원 |"
    product = card("상품A", label, amount)
    product["quotes"] += card("상품A", "일반 가격 103,200원", "103,200원")["quotes"]
    assert prices(tmp_path / "known", answer, [product]) == ([], [])
    missing, conflicts = prices(tmp_path / "unknown", answer, [])
    assert missing and not conflicts


@pytest.mark.parametrize("answer", ["왕복 최저가 49,700원", "|조건|가격|\n|---|---|\n|왕복 최저가|49,700원|",
                                    "|대상|조건|가격|\n|---|---|---|\n|상품A|왕복 최저가|49,700원|"])
def test_price_scope_and_format(tmp_path, answer):
    unrelated = card("상품B", "왕복 최저가 49,700원", "49,700원")
    unknown, conflict = prices(tmp_path / "unknown", answer, [card("상품A", "편도 최저가 103,200원", "103,200원"), unrelated])
    assert unknown and not conflict
    unknown, conflict = prices(tmp_path / "conflict", answer, [card("상품A", "왕복 최저가 103,200원", "103,200원"), unrelated])
    assert conflict and not unknown


@pytest.mark.parametrize("qualifier", ["12/6", "파란색"])
def test_price_option_is_scoped(tmp_path, qualifier):
    answer = f"|선택|조건|금액|\n|---|---|---|\n|{qualifier}|회원 가격|49,700원|"
    unknown, conflict = prices(tmp_path / "option", answer, [card("상품A", "회원 가격 103,200원", "103,200원")])
    assert unknown and not conflict


def test_price_with_conditional_suffix(tmp_path):
    unknown, conflict = prices(tmp_path / "suffix", "회원 가격 49,700원 (쿠폰 적용 시)",
                               [card("상품A", "회원 가격 103,200원", "103,200원")])
    assert unknown and not conflict


def test_price_for_other_requested_item(tmp_path):
    answer = "|대상|조건|가격|\n|---|---|---|\n|상품B|회원 가격|49,700원|"
    unknown, conflict = prices(tmp_path / "owner", answer, [
        card("상품A", "회원 가격 103,200원", "103,200원"), card("상품B", "회원 가격 49,700원", "49,700원")])
    assert unknown and not conflict


def test_popup_at_2040ms(monkeypatch):
    now = [0]
    monkeypatch.setattr(browser_module.time, "monotonic", lambda: now[0] / 1000)
    new = SimpleNamespace(url="https://login.test/", is_closed=lambda: False, title=lambda: "sign in",
                          wait_for_load_state=lambda *a, **kw: None)
    pages = []
    def pump(ms):
        now[0] += ms + 4
        if now[0] >= 2040 and new not in pages:
            pages.append(new)
    old = SimpleNamespace(is_closed=lambda: False, wait_for_timeout=pump)
    new.opener = lambda: old
    pages.append(old)
    worker = object.__new__(BrowserWorker)
    worker._context = SimpleNamespace(pages=pages)
    worker._bring_to_front = worker._maximize_window = lambda *_: None
    assert worker._adopt_new_window([old]) == {"url": new.url, "title": "sign in"}


@pytest.mark.parametrize("fault", ["frozen", "snapshot"])
def test_original_exception(monkeypatch, fault):
    @dataclasses.dataclass(frozen=True)
    class Frozen(Exception):
        reason: str
    error = Frozen("no target") if fault == "frozen" else ValueError("no target")
    @stage_timing.browser_call
    def fail():
        raise error
    reports = []
    monkeypatch.setattr(stage_timing, "_report", ContextVar("test_sink", default=reports.append), raising=False)
    snapshots = []
    if fault == "snapshot":
        def broken(*args):
            snapshots.append(True)
            raise RuntimeError("clock failed")
        monkeypatch.setattr(stage_timing.Timeline, "milliseconds", broken)
    with pytest.raises(type(error)) as caught:
        fail()
    assert caught.value is error
    assert snapshots if fault == "snapshot" else reports


def head_method(module, cls, name):
    filename = module.__name__.split(".")[-1] + ".py"
    try:
        source = subprocess.check_output(["git", "show", "6ba4f6babb17f1b09cead3d26cd0108f393e26cc:tools/alture-jarvis/src/alture_jarvis/" + filename],
                                         stderr=subprocess.DEVNULL).decode()
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip("옛 커밋과 대조하는 시험 — 모노레포 기록이 있는 곳에서만 돈다(공개 저장소엔 그 기록이 없다)")
    owner = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == cls)
    node = next(n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name == name)
    ns = vars(module).copy()
    exec(compile(ast.Module(body=[node], type_ignores=[]), filename, "exec"), ns)
    return ns[name]


@pytest.mark.parametrize("ok", [True, False])
def test_head_wire_bytes(tmp_path, monkeypatch, ok):
    monkeypatch.setattr(time, "monotonic", lambda: 1.)
    def run(head):
        events = EventBus()
        gate = tool_gateway.ToolGateway(JobStore(tmp_path / ("head.db" if head else "now.db")), events)
        def handler(args):
            if not ok:
                raise RuntimeError("no target")
            return {"action": "clicked", "ref": "j1"}
        gate.register(tool_gateway.ToolSpec("browser_click", "click", RiskLevel.L0,
                                            handler if head else stage_timing.browser_call(handler)))
        agent = object.__new__(BrowserAgent)
        agent.events, agent.attention = events, None
        record = BrowserAgent._record_observation
        if head:
            gate._execute_spec = head_method(tool_gateway, "ToolGateway", "_execute_spec").__get__(gate)
            record = head_method(agent_module, "BrowserAgent", "_record_observation")
        result = gate.execute("browser_click", {"ref": "j1"}, job_id="job").to_dict()
        messages = []
        record(agent, job_id="job", name="browser_click", arguments={}, step_number=1, label="click",
               observation=result.copy(), steps=[], messages=messages, evidence_urls=[], last_action_ids={},
               tool_numbers=set(), tool_numbers_body=set())
        return tuple(json.dumps(x, ensure_ascii=False).encode() for x in (messages, result))
    assert run(False) == run(True)

