"""수집이 계속 진전돼도 전체 상한 안에서 요청한 파일을 쓸 차례를 받는다."""
import pytest

from alture_jarvis.agent import BrowserAgent, _DELIVER_TURN_NOTE
from alture_jarvis.config import JarvisConfig
from alture_jarvis.events import EventBus
from alture_jarvis.jobs import JobStore
from test_agent import FakeBrowser
from test_deliver_turn_takes_only_write_hands import _Gateway, _Tools


class Reader:
    def __init__(self, batch, output, write_first=False):
        self.batch = batch
        self.output = output
        self.pages = 0
        self.written = False
        self.write_first = write_first
        self.first_tool_turn = None

    def chat_messages(self, messages, **kwargs):
        deliver = any(_DELIVER_TURN_NOTE in str(m.get("content", "")) for m in messages)
        if kwargs.get("tools") and self.first_tool_turn is None:
            self.first_tool_turn = "deliver" if deliver else "read"
        if not kwargs.get("tools") or (deliver and self.written):
            return {"role": "assistant", "content": "확인한 본문을 정리했습니다."}
        if not self.written and (deliver or self.write_first):
            self.written = True
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {
                "name": "local_write_document", "arguments": {"path": str(self.output), "content": "조사 기록"}}}]}
        calls = []
        for _ in range(self.batch):
            self.pages += 1
            calls.append({"function": {"name": "browser_read", "arguments": {
                "url": f"https://board.example.org/p/{self.pages}"}}})
        return {"role": "assistant", "content": "", "tool_calls": calls}


@pytest.mark.parametrize(("state", "batch", "finish_all"), [
    ("owed", 1, False), ("owed", 16, True), ("written", 1, True), ("no_file", 1, False),
])
def test_file_and_collection_share_the_cap(tmp_path, state, batch, finish_all):
    cap = 12
    out = tmp_path / "outputs" / "notes.md"
    prompt = "게시판 글 30개 이상을 직접 열어 읽어 줘."
    if state != "no_file":
        prompt += f" 본문을 모아 {out.as_posix()} 파일로 기록해 줘."
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=out.parent,
                          agent_autonomous_max_steps=cap, browser_enabled=True, browser_task_timeout_sec=60)
    store = JobStore(tmp_path / "jobs.db")
    events = EventBus()
    gateway = _Gateway(out)
    model = Reader(batch, out, write_first=state == "written")
    agent = BrowserAgent(config, model, gateway, FakeBrowser(), _Tools(), store, events)
    job = store.create_job("chat", "agent", {"prompt": prompt})
    store.claim_next()
    result = agent.run(prompt, job_id=job["id"], origin="chat", must_observe=True,
                       observe_reasons=frozenset({"web"}), finish_all=finish_all)
    delivery = [event.payload["steps"] for event in events.get_since(limit=500)
                if event.event == "agent_deliver_before_wrap_up"]
    if state == "owed":
        assert delivery == [cap - 3], (gateway.calls, result.plan)
        assert gateway.calls[:cap - 3] == ["browser_read"] * (cap - 3)
        assert gateway.calls[cap - 3] == "local_write_document" and out.is_file()
    else:
        assert delivery == []
        assert len(result.steps) == cap, (gateway.calls, result.plan)
        assert out.is_file() == (state == "written")


@pytest.mark.parametrize("charged", [44, 45, 47])
def test_resume_near_48_with_five_uncounted_looks(tmp_path, charged):
    out = tmp_path / "outputs" / "notes.md"
    prompt = f"게시판 글 30개 이상을 직접 열어 읽고 {out.as_posix()} 파일로 기록해 줘."
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=out.parent,
                          agent_autonomous_max_steps=48, browser_enabled=True)
    store, events = JobStore(tmp_path / "jobs.db"), EventBus()
    model = Reader(4, out)
    agent = BrowserAgent(config, model, _Gateway(out), FakeBrowser(), _Tools(), store, events)
    job = store.create_job("chat", "agent", {"prompt": prompt})
    store.claim_next()
    history = []
    for n, tool in enumerate(["browser_open"] * (charged - 21) + ["browser_read"] * 21 + ["browser_snapshot"] * 5):
        url = f"https://board.example.org/history/{n}"
        history.append({"step": n + 1, "tool": tool, "ok": True, "arguments": {"url": url},
                        "evidence": {"url": url, "text": "확인한 본문" * 60}})
    store.save_agent_checkpoint(job["id"], {"prompt": prompt, "steps": history,
                                "elapsed_before_sec": config.agent_autonomous_lease_sec if charged == 47 else 0,
                                "messages": [{"role": "user", "content": prompt}]})
    result = agent.run(prompt, job_id=job["id"], origin="chat", must_observe=True,
                       observe_reasons=frozenset({"web"}), finish_all=True)
    delivered = [event.payload["steps"] for event in events.get_since(limit=500)
                 if event.event == "agent_deliver_before_wrap_up"]
    assert delivered == [max(45, charged) + 5]
    assert model.first_tool_turn == ("read" if charged < 45 else "deliver")
    assert out.is_file() and len(result.steps) <= 53
    assert any(item["kind"] == "count" and not item["met"] for item in result.plan["items"])
    if charged == 45:
        assert "30" in result.answer and "21" in result.answer
