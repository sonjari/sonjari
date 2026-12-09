import json
import time
from types import SimpleNamespace

import pytest

from alture_jarvis.config import JarvisConfig
from alture_jarvis.engine_bridge import MODEL, engine_request, front_key
from alture_jarvis.engine_trace import Turn, active_turn
from alture_jarvis.ollama import OllamaClient, tagged_call
from test_llama_engine_w1 import call, rig, serving


def sample():
    roster = [{"type": "function", "function": {"name": f"demo_{i}", "description": "x" * 430,
                                                "parameters": {"type": "object"}}} for i in range(24)]
    return {"model": MODEL, "think": True, "messages": [{"role": "system", "content": "session private system"},
            {"role": "user", "content": "private draft"}], "tools": roster, "stream": False}


@pytest.fixture
def setup(rig, monkeypatch):
    bridge = rig.new(slots=3)
    with serving(bridge.handler()) as url:
        cfg = JarvisConfig(data_dir=rig.path)
        cfg.ollama_base_url = url
        cfg.front_prime_enabled = True
        client = OllamaClient(cfg)
        monkeypatch.setattr(client, "_uses_engine_bridge", lambda: True)
        monkeypatch.setattr(client, "background_held", lambda: False)
        yield client, bridge, url


def observed(client, data):
    token = active_turn.set(Turn("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "cowork", "private session"))
    try:
        with tagged_call(purpose="step"):
            client._front_seen(data)
            client._front_seen({**data, "think": False})  # A subsequent step cannot replace the first.
        return client._chat_http_options(dict(data))["headers"]
    finally:
        active_turn.reset(token)


def settled(submit):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        state = submit()
        if state not in ("queued", "preparing"):
            return state
        time.sleep(.01)
    pytest.fail("prepare did not settle")


def test_neutral_prefix_rebuilds_from_registry_and_hits_without_slot_io(rig, setup):
    client, bridge, url = setup
    data = sample()
    headers = observed(client, data)
    assert headers["X-Sonjari-Job"].startswith("aaaaaaaa") and headers["X-Sonjari-Mode"] == "cowork"
    raw = (rig.path / "engine_mode_tools.json").read_text()
    assert all(value not in raw for value in ("private", "demo_0", "xxxxx", "aaaaaaaa"))
    submit = lambda: client.prepare_mode("cowork", "tab", 3, generation=bridge, is_current=lambda: True,
                                         catalog=lambda: data["tools"])["state"]
    assert submit() == "queued"
    assert settled(submit) == "ready"
    prime = [e[2] for e in rig.events if e[0] == "chat"]
    assert len(prime) == 1 and "private" not in json.dumps(prime) and prime[0]["tools"] == data["tools"]
    call(url + "/api/chat", data)
    rows = [json.loads(line) for line in (rig.path / "engine_calls.jsonl").read_text().splitlines()]
    before, after = rows[-2:]
    assert before["prime"] and before["slot"] == after["slot"]
    assert before["front_key"] != after["front_key"] and after["tools_prefix_hit"] and not after["slot_hit"]
    assert after["save_s"] == after["restore_s"] == 0
    assert bridge.slots[after["slot"]].key == front_key(engine_request(data))
    assert sum(1 for e in rig.events if e[0] == "chat") == 2


def test_stale_selection_invalidated_generation_and_catalog_drift(rig, setup):
    client, bridge, _ = setup
    data = sample()
    observed(client, data)
    valid = True
    def submit(mode, seq):
        return client.prepare_mode(mode, "tab", seq, generation=bridge, is_current=lambda: valid,
                                   catalog=lambda: data["tools"][:-1])["state"]
    assert submit("cowork", 1) == submit("code", 2) == "queued"
    assert submit("cowork", 1) == "stale_selection"
    assert settled(lambda: submit("code", 2)) == "no_observation"
    assert settled(lambda: submit("cowork", 3)) == "catalog_changed"
    valid = False
    assert submit("cowork", 3) == "not_resident"
    assert not rig.events


def test_turn_arriving_during_debounce_revokes_queued_gpu_work(rig, setup):
    client, bridge, url = setup
    data = sample()
    observed(client, data)
    submit = lambda: client.prepare_mode("cowork", "tab", 1, generation=bridge, is_current=lambda: True,
                                         catalog=lambda: data["tools"])["state"]
    assert submit() == "queued"
    call(url + "/api/chat", {"messages": [{"role": "user", "content": "now"}], "stream": False})
    assert settled(submit) == "stale_selection"
    assert [e[0] for e in rig.events] == ["chat"]


def test_concurrent_turn_cannot_replace_first_prefix_with_its_later_step(setup):
    client, _, _ = setup
    prep = client._mode_preparer()
    data = sample()
    a, b = (Turn(id, "cowork", "session") for id in ("a", "b"))
    prep.observe(a, data)
    prep.observe(b, {**data, "think": False})
    prep.observe(a, data)
    assert json.loads(prep.path.read_text(encoding="utf8"))["cowork"]["think"] is False


def test_mixed_compact_cowork_uses_only_current_live_schemas(rig, setup, monkeypatch):
    from alture_jarvis.cold_cowork import cowork_surface

    client, bridge, _ = setup
    monkeypatch.setattr("alture_jarvis.cold_cowork.enabled", lambda _: True)
    data = sample()
    raw = data["tools"]
    data["tools"] = cowork_surface(client.config, raw, role="chat", planned={"demo_3"},
                                   requested=(), route_denied={"demo_5"}, steps=[])
    observed(client, data)
    submit = lambda: client.prepare_mode("cowork", "tab", 7, generation=bridge, is_current=lambda: True,
                                         catalog=lambda: raw)["state"]
    assert settled(submit) == "ready"
    sent = next(e[2]["tools"] for e in rig.events if e[0] == "chat")
    assert sent == data["tools"] and len(sent) == len(raw) - 1
    assert sent[3] == raw[3] and sent[0] != raw[0]


@pytest.mark.parametrize("mode", ["cowork", "code"])
def test_prepare_rebuilds_enabled_pack_menu_and_skips_changed_packs(rig, setup, mode):
    from alture_jarvis.agent import AgentToolCatalog
    from alture_jarvis.code_runtime import CodePackMenu, qwen_code_tools
    from alture_jarvis.engine_prepare import mode_catalog

    client, bridge, _ = setup
    data = sample()
    tools = AgentToolCatalog(SimpleNamespace(ollama_tools=data["tools"]))
    packs = [SimpleNamespace(id=name, tools=(tool,), summary="test pack", skills=())
             for name, tool in (("media", "demo_0"), ("game", "demo_1"))]
    agent = SimpleNamespace(tools=tools, packs=SimpleNamespace(enabled=lambda: list(packs)))
    menu = CodePackMenu(packs, tools.names, "", "") if mode == "code" else None
    offered = tools.pack_bridge(packs, menu).surface(data["tools"])
    if mode == "code":
        offered = qwen_code_tools(offered, {t["function"]["name"] for t in offered})
    assert offered[-1]["function"]["name"] == "code_pack_tools"
    assert "media" in offered[-1]["function"]["description"]
    data["tools"] = offered
    token = active_turn.set(Turn("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", mode, "private session"))
    try:
        with tagged_call(purpose="step"):
            client._front_seen(data)
    finally:
        active_turn.reset(token)
    def submit(seq):
        return client.prepare_mode(mode, "tab", seq, generation=bridge, is_current=lambda: True,
                                   catalog=lambda: mode_catalog(agent, mode))["state"]
    assert settled(lambda: submit(1)) == "ready"
    assert next(e[2]["tools"] for e in rig.events if e[0] == "chat") == offered
    packs.clear()
    assert settled(lambda: submit(2)) == "catalog_changed"


def test_same_sequence_in_two_tabs_keeps_distinct_prime_receipts(rig, setup):
    client, bridge, _ = setup
    data = sample()
    observed(client, data)
    receipts = rig.path / "front_primes.jsonl"
    tabs = ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"]
    for tab in tabs:
        def submit():
            return client.prepare_mode("cowork", tab, 1, generation=bridge, is_current=lambda: True,
                                       catalog=lambda: data["tools"])["state"]
        assert settled(submit) == "ready"
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        rows = [json.loads(line) for line in receipts.read_text(encoding="utf8").splitlines()]
        if len(rows) == 2:
            break
        time.sleep(.01)
    assert [(r["client_id"], r["mode"], r["sequence"]) for r in rows] == [(tab, "cowork", 1) for tab in tabs]
    assert len({r["ticket"] for r in rows}) == 2
    calls = [json.loads(line) for line in (rig.path / "engine_calls.jsonl").read_text(encoding="utf8").splitlines()]
    primes = {r["mode_ticket"]: r for r in calls if r.get("mode_ticket")}
    fresh, resident = [primes[r["ticket"]] for r in rows]
    assert resident["skip_reason"] == "already_resident"
    assert resident["slot"] == fresh["slot"] and isinstance(resident["slot"], int)


def test_cancelling_an_active_mode_prime_invalidates_alias_and_keeps_idle_eligible(rig):
    bridge = rig.new(slots=3)
    ticket = "a" * 32
    key = "b" * 32
    bridge.set_mode_ticket(ticket)
    with bridge.lease(key, True, metrics={"mode_ticket": ticket, "tools_prefix": key}):
        bridge.set_mode_ticket("c" * 32)
    assert not any(s.warm or s.tools_prefix for s in bridge.slots)
    bridge.forget_mode_ticket(ticket)
    assert bridge.mode_ticket == "c" * 32
    bridge.forget_mode_ticket(bridge.mode_ticket)
    assert not bridge.mode_prefix
    with bridge.lease(key, True) as (slot, _):
        assert slot is not None


def test_recent_full_prompt_defers_mode_and_idle_but_retries_when_old(rig, setup, monkeypatch):
    from alture_jarvis.engine_bridge import tools_prefix_key
    import alture_jarvis.engine_bridge as engine

    client, bridge, url = setup
    data = sample()
    observed(client, data)
    submit = lambda seq: client.prepare_mode("cowork", "tab", seq, generation=bridge, is_current=lambda: True,
                                             catalog=lambda: data["tools"])["state"]
    call(url + "/api/chat", data)
    assert settled(lambda: submit(1)) == "ready"
    assert not client.cancel_mode_preparation()
    # Two other full turns replace both visible slots. llama-server can still have the original in RAM.
    for i in range(2):
        call(url + "/api/chat", {**data, "tools": data["tools"][i+1:]})
    before = list(rig.events)
    assert settled(lambda: submit(2)) == "recent_full_prompt"
    replay = call(url + "/api/chat", data, {"X-Sonjari-Prime": "1"})
    assert replay["reason"] == "recent_full_prompt" and replay["retry_after_s"] > 0
    assert rig.events == before
    receipt = json.loads((rig.path / "engine_calls.jsonl").read_text("utf8").splitlines()[-1])
    assert receipt["recent_front_key"] == front_key(engine_request(data))
    assert tools_prefix_key(engine_request(data)) in bridge.recent_full
    monkeypatch.setattr(engine, "RECENT_FULL_SECONDS", 0)
    assert settled(lambda: submit(3)) == "ready"
    assert len([e for e in rig.events[len(before):] if e[0] == "chat"]) == 1


def test_recent_prefix_history_is_bounded_and_local_to_the_running_engine(rig):
    bridge = rig.new(slots=3)
    for i in range(5):
        with bridge.lease(f"{i+10:032x}", False, metrics={"tools_prefix": f"{i:032x}"}):
            pass
    assert list(bridge.recent_full) == [f"{i:032x}" for i in range(1, 5)]
    assert not rig.new(slots=3).recent_full


def test_one_front_has_no_other_prefix_to_prime(setup, monkeypatch):
    """12-08: 생각 끔도 켬 앞부분으로 그리면 쌍둥이 앞부분이 원래 것과 같다 — 칸 둘에 두 벌 쌓을 일이 없다."""
    client, _bridge, _url = setup
    data = sample()
    observed(client, data)
    primary = client._fronts_or_load()[0]
    sibling = {**primary, "think": not primary["think"]}
    assert client._front_key(sibling) == primary["key"]


def test_idle_pair_can_prime_its_other_prefix_while_full_replay_is_deferred(setup, monkeypatch):
    # 예전 쌍 데우기 길(`JARVIS_ENGINE_ONE_FRONT=0`) — 끔 · 켬 앞부분이 갈릴 때 쉬는 동안 다른 쪽을 데운다.
    monkeypatch.setenv("JARVIS_ENGINE_ONE_FRONT", "0")
    client, bridge, url = setup
    data = sample()
    observed(client, data)
    client._front_reset_warm()
    primary = client._fronts_or_load()[0]
    sibling = {**primary, "think": not primary["think"]}
    sibling["key"] = client._front_key(sibling)
    monkeypatch.setattr(client, "_prime_candidates", lambda: [sibling, primary])
    monkeypatch.setattr(client, "_front_resident_ctx", lambda _: bridge.context)
    monkeypatch.setattr("alture_jarvis.pack_ram.heavy_busy", lambda: False)
    # The observation helper sends its second step with thinking disabled, so match the actual primary.
    call(url + "/api/chat", {**data, "think": primary["think"]})
    for i in range(2):
        call(url + "/api/chat", {**data, "tools": data["tools"][i+1:]})
    assert client.prime_front()["skipped"] == "recent_full_prompt"
    assert [f["key"] for f in client._front_pending()] == [sibling["key"]]
    assert client.prime_front()["ok"]
    assert client.prime_front()["skipped"] == "recent_full_prompt"
    assert primary["key"] not in client._front_warm()


@pytest.mark.parametrize("active", [False, True])
def test_job_submission_cancels_only_unfinished_mode_preparation(rig, setup, monkeypatch, active):
    client, bridge, _ = setup
    data = sample()
    observed(client, data)
    submit = lambda: client.prepare_mode("cowork", "tab", 1, generation=bridge, is_current=lambda: True,
                                         catalog=lambda: data["tools"])["state"]
    if active:
        original = bridge.completion
        def hold(req, prime):
            req["messages"][-1]["content"] = "hold"
            return original(req, prime)
        monkeypatch.setattr(bridge, "completion", hold)
    assert submit() == "queued"
    if active:
        assert rig.entered.wait(2)
    assert client.cancel_mode_preparation()
    assert not client.cancel_mode_preparation()
    rig.gate.set()
    assert settled(submit) == "foreground_submitted"
    client._mode_preparer().timer.join(3)
    assert not bridge.mode_ticket and not any(slot.warm for slot in bridge.slots)
    assert sum(e[0] == "chat" for e in rig.events) == int(active)
