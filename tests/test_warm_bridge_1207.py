"""데우는 동안 무료가 메우기 (warm handoff) — 12-07 대표 · 0.4.64.

로컬 앞부분이 차가울 때(맥 9B 3만 토큰 읽기 193초) 들어온 판은 무료 사슬로 돌리고, 그 사이 로컬은 데우기를 이어 간다.

붙드는 것(설계 문서 4절 판정 표 + 지킬 것):
- 기본 꺼짐 · 무료 동의가 **이미 저장된** 사람만 켤 수 있다(코드가 대신 동의하거나 무료를 켜지 않는다)
- 스위치가 켜진 동안 무료는 「데우는 동안」에만 — 런타임이 고르지 않은 판은 로컬
- 개인 · 코드 · 파일 일은 절대 무료로 안 간다(`model_place=free` 가 쓰는 `never_free_cloud` 와 같은 함수)
- 판 단위: 한 판 도중에 로컬 ↔ 무료를 바꾸지 않는다
- 데우기 연달아 두 번 실패 → 다리 놓기 멈춤(사유 남김) · 무료가 전부 한도 → 그냥 로컬(재시도 없음)
- 무료 메우기 판이 도는 동안엔 데우기가 계속 · 로컬 판이 도는 동안엔 멈춘다
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

import alture_jarvis.ollama as ollama_module
from alture_jarvis import byok, mac_front
from alture_jarvis.api import create_app
from alture_jarvis.byok import CONSENT_VERSION, Byok
from alture_jarvis.config import JarvisConfig
from alture_jarvis.delegation import summarize_job
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis.ollama import OllamaClient
from alture_jarvis.models import JarvisState
from alture_jarvis.runtime import never_free_cloud

FREE = "kilo-auto/free"
PAID = "qwen/qwen4-35b-a3b"
KEY = "fixture-openrouter-oauth-key-1207"
MESSAGES = [{"role": "user", "content": "안녕"}]


def reply(content="OK"):
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1}}


def make(tmp_path, seen, *, status=200):
    def handler(request):
        seen.append(request)
        return httpx.Response(status, json=reply() if status == 200 else {"error": {"code": status}})

    return Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(handler))


def free_on(cloud):
    cloud.configure(dict(enabled=True, consent=True, version=CONSENT_VERSION, model=FREE, free_consent=True))


def bridge_on(cloud):
    free_on(cloud)
    return cloud.configure({"warm_bridge": True})


def ask():
    return byok.chat(MESSAGES, tools=None, role="chat", temperature=0)


def saved(cloud):
    return json.loads(cloud.path.read_text(encoding="utf8")) if cloud.path.exists() else None


# ── 스위치: 기본 꺼짐 · 동의가 이미 있어야 켠다 ─────────────────────────────────────

def test_bridge_is_off_by_default_and_turning_free_on_does_not_turn_it_on(tmp_path):
    cloud = make(tmp_path, [])
    assert cloud.status()["warm_bridge"] is False and cloud.bridge_on() is False
    free_on(cloud)
    assert cloud.status()["warm_bridge"] is False and "warm_bridge" not in saved(cloud) and cloud.bridge_on() is False


def test_bridge_cannot_be_turned_on_without_a_saved_free_consent(tmp_path):
    cloud = make(tmp_path, [])
    with pytest.raises(ValueError, match="free_consent_required"):
        cloud.configure({"warm_bridge": True})
    assert saved(cloud) is None                          # 아무것도 쓰지 않았다 — 동의를 대신 만들지 않는다


@pytest.mark.parametrize("setup", ["paid", "off", "stale_file"])
def test_bridge_refuses_when_free_is_not_on_with_consent(tmp_path, setup):
    cloud = make(tmp_path, [])
    if setup == "paid":
        cloud.configure(dict(enabled=True, consent=True, version=CONSENT_VERSION, model=PAID, key=KEY))
    elif setup == "off":
        free_on(cloud)
        cloud.configure({"enabled": False})
    else:   # 무료 모델이 적혀 있어도 무료 동의 기록이 없으면 켜진 것이 아니다
        cloud.path.write_text(json.dumps({"enabled": True, "consent_version": CONSENT_VERSION, "consented_at": 1.0,
                                          "endpoint": byok.KILO, "model": FREE, "custom": False}), encoding="utf8")
    before = cloud.path.read_text(encoding="utf8")
    with pytest.raises(ValueError, match="free_consent_required"):
        cloud.configure({"warm_bridge": True})
    assert cloud.path.read_text(encoding="utf8") == before and cloud.bridge_on() is False


def test_bridge_value_must_be_a_real_boolean(tmp_path):
    cloud = make(tmp_path, [])
    free_on(cloud)
    for bad in ("true", 1, None, [True]):
        with pytest.raises(ValueError, match="invalid_settings"):
            cloud.configure({"warm_bridge": bad})
    assert cloud.bridge_on() is False


def test_bridge_flag_in_a_file_without_consent_is_ignored(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    cloud.path.write_text(json.dumps({"enabled": True, "consent_version": CONSENT_VERSION, "consented_at": 1.0, "warm_bridge": True,
                                      "endpoint": byok.KILO, "model": FREE, "custom": False}), encoding="utf8")
    assert cloud.status()["warm_bridge"] is False and cloud.bridge_on() is False
    with cloud.job("j", lambda reason: None, "free_bridge") as report:
        assert ask() is None
    assert seen == [] and report["used"] == "local" and report["note"] == "bridge_not_enabled"


def test_turning_the_switch_off_and_free_off_clears_it(tmp_path):
    cloud = make(tmp_path, [])
    bridge_on(cloud)
    assert cloud.status()["warm_bridge"] is True and saved(cloud)["free_consent"] is True
    cloud.configure({"warm_bridge": False})
    assert cloud.status()["warm_bridge"] is False and "warm_bridge" not in saved(cloud) and saved(cloud)["free_consent"] is True
    bridge_on(cloud)
    cloud.configure({"enabled": False})                  # 무료를 끄면 동의 기록과 함께 사라진다
    assert cloud.bridge_on() is False and "warm_bridge" not in saved(cloud)


def test_editing_the_free_chain_keeps_the_switch_but_a_paid_model_drops_it(tmp_path):
    cloud = make(tmp_path, [])
    bridge_on(cloud)
    cloud.configure(dict(enabled=True, chain=["kilo"], consent=True, version=CONSENT_VERSION, free_consent=True))
    assert cloud.bridge_on() is True
    cloud.configure(dict(enabled=True, consent=True, version=CONSENT_VERSION, model=PAID, key=KEY))
    assert cloud.bridge_on() is False and "warm_bridge" not in saved(cloud)


# ── Byok.job: 판 하나의 자리 ────────────────────────────────────────────────────────

def test_free_bridge_job_uses_the_free_chain_and_says_so(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    bridge_on(cloud)
    notes: list[str] = []
    with cloud.job("j", notes.append, "free_bridge") as report:
        answer = ask()
        assert report["bridged"] is True            # 도는 동안 런타임이 보는 표시
    assert answer["content"] == "OK" and len(seen) == 1 and notes == []
    assert report["used"] == "free_bridge" and report["provider"] == "kilo"


@pytest.mark.parametrize("place", ["", "Free", "cloud"])
def test_with_the_switch_on_a_job_the_runtime_did_not_pick_stays_local(tmp_path, place):
    seen: list = []
    cloud = make(tmp_path, seen)
    bridge_on(cloud)
    with cloud.job("j", lambda reason: None, place) as report:
        assert ask() is None
    assert seen == [] and "bridged" not in report


def test_with_the_switch_on_an_explicit_local_never_calls_the_api_and_explicit_free_still_works(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    bridge_on(cloud)
    with cloud.job("j", lambda reason: None, "local") as report:
        assert ask() is None
    assert seen == [] and report["used"] == "local"
    with cloud.job("j", lambda reason: None, "free") as report:     # 바깥 AI 가 고른 free — 지금 규칙 그대로
        assert ask()["content"] == "OK"
    assert len(seen) == 1 and report["used"] == "free" and "bridged" not in report


def test_without_the_switch_free_bridge_is_refused_and_free_mode_is_unchanged(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    free_on(cloud)                                       # 스위치 꺼짐 = 지금처럼 늘 무료
    notes: list[str] = []
    with cloud.job("j", notes.append, "free_bridge") as report:
        assert ask() is None
    assert seen == [] and notes == ["bridge_not_enabled"] and report == {"requested": "free_bridge", "used": "local",
                                                                          "note": "bridge_not_enabled"}
    with cloud.job("j", notes.append) as report:
        assert ask()["content"] == "OK"                  # 기본(스위치 꺼짐)은 예전과 똑같이 무료로 돈다
    assert len(seen) == 1


def test_all_free_providers_resting_means_local_and_no_retry(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    bridge_on(cloud)
    cloud._cool("kilo", "rate_limited")
    notes: list[str] = []
    with cloud.job("j", notes.append, "free_bridge") as report:
        assert ask() is None
    assert seen == [] and notes == ["free_all_limited"] and report["used"] == "local" and "bridged" not in report
    assert report["note"] == "free_all_limited"


def test_a_bridge_job_that_loses_the_free_model_midway_is_mixed_and_stops_bridging(tmp_path):
    seen: list = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply()) if len(seen) == 1 else httpx.Response(429, json={"error": {"code": 429}})

    cloud = Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(handler))
    bridge_on(cloud)
    with cloud.job("j", lambda reason: None, "free_bridge") as report:
        assert ask()["content"] == "OK" and report["bridged"] is True
        assert ask() is None
        assert "bridged" not in report                   # 이제 로컬 모델을 쓴다 — 데우기를 쉬어야 한다
    assert report["used"] == "mixed" and report["note"] == "rate_limited"
    assert len(seen) == 2                                # 한 번 실패하면 같은 판에서 재시도 없음


# ── 런타임 ──────────────────────────────────────────────────────────────────────────

def _app(tmp_path: Path):
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="test-token", camera_enabled=False, vision_enabled=False,
                          voice_enabled=False, tts_enabled=False)
    return create_app(config, start_services=False)


class Rig:
    def __init__(self, tmp_path, monkeypatch, *, on=True, warm=False, blocked=""):
        self.seen: list = []
        self.cloud = make(tmp_path, self.seen)
        if on:
            bridge_on(self.cloud)
        else:
            free_on(self.cloud)
        self.runtime = _app(tmp_path).state.jarvis
        self.runtime.byok = self.cloud
        self.state = {"warm": warm, "blocked": blocked}
        monkeypatch.setattr(self.runtime.ollama, "front_is_warm", lambda role="chat": self.state["warm"])
        monkeypatch.setattr(self.runtime.ollama, "bridge_blocked", lambda: self.state["blocked"])
        self.events: list = []
        self.runtime.events.publish = lambda name, data=None: self.events.append((name, data))
        self.during: dict = {}

        def inner(job):
            # 판이 도는 중 데우기를 해도 되는지 · 어디로 갔는지 — 상태를 일하는 중으로 두고 본다
            self.runtime._move(JarvisState.WORKING, "chat")
            self.during["running"] = self.runtime._bridge_running()
            self.during["may_prime"] = self.runtime._front_prime_may_run()
            self.during["ids"] = list(self.runtime._bridge_jobs)
            answer = ask()
            self.during["after_warm"] = None
            return {"answer": "x", "asked": answer}

        self.runtime._chat_job_inner = inner
        self.runtime.ollama.pin_role = lambda role: __import__("contextlib").nullcontext()

    def run(self, **payload):
        out = self.runtime._chat_job({"id": "a", "payload": {"prompt": "공개 뉴스 찾아 줘", **payload}})
        self.runtime._move(JarvisState.IDLE, "done")
        return out


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    return Rig(tmp_path, monkeypatch)


# 4절 판정 표
def test_switch_off_is_the_old_behaviour_even_when_cold(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch, on=False, warm=False)
    assert rig.runtime._warm_bridge_decision({"prompt": "x"}) == ("", "off")
    done = rig.run()
    assert "warm_bridge" not in done and rig.runtime._bridge_jobs == {} and not [e for e in rig.events if e[0] == "warm_bridge"]
    assert rig.during["may_prime"] is False              # 판 도는 중 데우기는 지금처럼 멈춘다


def test_warm_local_goes_local(rig):
    rig.state["warm"] = True
    assert rig.runtime._warm_bridge_decision({"prompt": "x"}) == ("local", "warm")
    done = rig.run()
    assert rig.seen == [] and done["asked"] is None and done["warm_bridge"] == {"place": "local", "why": "warm"}
    assert rig.runtime._bridge_jobs == {}


def test_cold_public_job_is_bridged_to_the_free_chain_and_recorded(rig):
    assert rig.runtime._warm_bridge_decision({"prompt": "x"}) == ("free_bridge", "cold")
    done = rig.run()
    assert len(rig.seen) == 1 and done["asked"]["content"] == "OK"
    assert done["model_place_used"] == "free_bridge" and done["model_provider_used"] == "kilo"
    assert done["warm_bridge"] == {"place": "free_bridge", "why": "cold"}
    assert ("warm_bridge", {"job_id": "a", "place": "free_bridge", "why": "cold"}) in rig.events
    assert rig.runtime._bridge_jobs == {}                # 끝나면 빠진다
    summary = summarize_job({"id": "a", "status": "completed", "payload": {}, "result": {"answer": "끝", "agent_trace": {}, **done}})
    assert summary["model_place_used"] == "free_bridge" and summary["model_provider_used"] == "kilo"


# 12-07 대표: 프로젝트 폴더 · 브랜치에서 하는 저장소 일(delegated_repo)은 막지 않는다 — 원래 폴더를 바로 고치는 코드 일만.
PRIVATE = [{"workspace_mode": "code"}, {"delegated": {"repo": "C:/x"}}, {"code_workspace": "C:/x"}, {"attachments": [{"name": "a.pdf"}]}]
OPEN = [{"project_folder": "C:/x"}, {"delegated_repo": "C:/x", "delegated": {"repo": "C:/x"}}]


@pytest.mark.parametrize("extra", PRIVATE)
def test_private_work_is_never_decided_as_a_bridge(rig, extra):
    assert rig.runtime._warm_bridge_decision({"prompt": "x", **extra}) == ("local", "private")


# (delegated · delegated_repo 는 진짜 가지 준비 길을 타서 `_chat_job` 으로는 못 돌린다 — 위 판정 시험이 맡는다)
@pytest.mark.parametrize("extra", [PRIVATE[0], PRIVATE[2], PRIVATE[3]])
def test_private_work_never_reaches_the_free_cloud_end_to_end(rig, extra):
    done = rig.run(**extra)
    assert rig.seen == [] and done["asked"] is None and done["warm_bridge"]["why"] == "private"
    assert rig.runtime._bridge_jobs == {} and rig.during["running"] is False and rig.during["may_prime"] is False


def test_the_bridge_uses_the_same_forbidden_list_as_model_place_free(tmp_path, monkeypatch):
    """새 분류기를 만들지 않는다 — `model_place=free` 가 쓰는 함수 하나."""
    for extra in PRIVATE[:3]:
        assert never_free_cloud(str(extra.get("workspace_mode") or "cowork"), extra) is True
    for extra in OPEN:
        assert never_free_cloud("cowork", extra) is False          # 12-07 대표: 사용자 선택을 처음부터 좁히지 않는다
    assert never_free_cloud("cowork", {"prompt": "x"}) is False
    rig = Rig(tmp_path, monkeypatch, on=False)
    rig.cloud.configure({"enabled": False})
    free_on(rig.cloud)
    for extra in (PRIVATE[0], PRIVATE[2]):
        done = rig.run(model_place="free", **extra)
        assert done["model_place_used"] == "local" and rig.seen == []


@pytest.mark.parametrize("extra", [{"model_place": "local"}, {"model_place": "free"}, {"model_override": "qwen3.5:4b"}])
def test_an_explicit_choice_beats_the_bridge(rig, extra):
    assert rig.runtime._warm_bridge_decision({"prompt": "x", **extra}) == ("local", "explicit_place")


def test_after_two_prime_failures_bridging_stops_and_says_why(rig):
    rig.state["blocked"] = "prime_failed"
    assert rig.runtime._warm_bridge_decision({"prompt": "x"}) == ("local", "prime_failed")
    done = rig.run()
    assert rig.seen == [] and done["warm_bridge"] == {"place": "local", "why": "prime_failed"}
    assert [e for e in rig.events if e[0] == "warm_bridge_stopped"] == [("warm_bridge_stopped", {"reason": "prime_failed"})]
    status = rig.runtime._warm_bridge_status()
    assert status["enabled"] is True and status["blocked"] == "prime_failed"


def test_all_free_resting_falls_back_to_local_and_keeps_the_record(rig):
    rig.cloud._cool("kilo", "rate_limited")
    done = rig.run()
    assert rig.seen == [] and done["asked"] is None
    assert done["model_place_used"] == "local" and done["model_place_note"] == "free_all_limited"
    assert done["warm_bridge"]["place"] == "free_bridge" and rig.runtime._bridge_jobs == {}
    assert rig.during["running"] is False and rig.during["may_prime"] is False   # 로컬로 도니 데우기는 쉰다


def test_the_place_is_decided_once_per_job(rig):
    """판이 도는 중 로컬이 데워져도 이 판은 무료 그대로 — 결정은 시작에서 한 번."""
    calls = {"n": 0}

    def inner(job):
        rig.state["warm"] = True
        calls["n"] += 1
        return {"first": ask(), "second": ask()}

    rig.runtime._chat_job_inner = inner
    done = rig.run()
    assert done["first"]["content"] == "OK" and done["second"]["content"] == "OK" and len(rig.seen) == 2
    assert done["model_place_used"] == "free_bridge" and calls["n"] == 1


def test_next_job_after_warming_goes_local(rig):
    rig.run()
    rig.state["warm"] = True
    rig.runtime._chat_job_inner = lambda job: {"asked": ask()}
    done = rig.run()
    assert done["asked"] is None and done["warm_bridge"]["why"] == "warm" and len(rig.seen) == 1


# 데우기 반복
def test_priming_continues_during_a_bridged_job_and_stops_during_a_local_job(rig):
    """무료로 도는 판은 로컬 모델을 안 쓰니 데우기가 계속 · 로컬로 도는 판 중에는 지금처럼 멈춘다."""
    rig.run()
    assert rig.during["running"] is True and rig.during["may_prime"] is True and rig.during["ids"] == ["a"]
    rig.state["warm"] = True
    rig.run()
    assert rig.during["running"] is False and rig.during["may_prime"] is False
    assert rig.runtime._front_prime_may_run() is True    # 쉬는 중이면 늘 된다


def test_the_real_prime_loop_primes_while_a_bridge_job_runs_but_not_while_a_local_one_does(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    runtime = rig.runtime
    runtime.config.front_prime_enabled = True
    primes: list[str] = []
    ollama = runtime.ollama
    monkeypatch.setattr(ollama, "front_prime_due", lambda: True)
    monkeypatch.setattr(ollama, "prime_front", lambda reason="idle": primes.append(reason) or {"ok": True})
    monkeypatch.setattr(ollama, "watch_front_engine", lambda: "present")
    monkeypatch.setattr(ollama, "refresh_front", lambda *a, **k: "same")
    monkeypatch.setattr(mac_front, "enabled", lambda config: False)
    import alture_jarvis.pack_ram as pack_ram

    monkeypatch.setattr(pack_ram, "heavy_busy", lambda: False)
    monkeypatch.setattr(pack_ram, "take_reprime", lambda: False)

    def one_turn():
        turns = iter([False, True])
        runtime._warmup_stop = SimpleNamespace(wait=lambda seconds: next(turns))
        runtime._front_prime_loop()

    runtime._move(JarvisState.WORKING, "chat")
    runtime._bridge_jobs["a"] = {"bridged": True}        # 무료로 메우는 판이 도는 중
    one_turn()
    assert primes == ["idle"]
    runtime._bridge_jobs.clear()                         # 로컬 판이 도는 중
    primes.clear()
    one_turn()
    assert primes == []
    runtime._bridge_jobs["a"] = {"bridged": True}
    runtime._bridge_jobs["a"].pop("bridged")             # 도중에 로컬로 내려온 판 = 데우기를 쉰다
    one_turn()
    assert primes == []


def test_enqueue_does_not_cancel_priming_for_a_job_that_will_be_bridged(rig, monkeypatch):
    monkeypatch.setattr(mac_front, "enabled", lambda config: True)
    yielded: list[int] = []
    monkeypatch.setattr(rig.runtime.ollama, "yield_front_prime", lambda: yielded.append(1))
    rig.runtime.enqueue("chat", "공개", {"prompt": "공개 뉴스", "origin": "chat"})
    assert yielded == []                                 # 무료로 메울 판 — 데우던 것을 끊지 않는다
    rig.state["warm"] = True
    rig.runtime.enqueue("chat", "공개", {"prompt": "공개 뉴스", "origin": "chat"})
    assert yielded == [1]                                # 로컬로 갈 판은 지금처럼 비켜 준다
    rig.state["warm"] = False
    rig.runtime.enqueue("chat", "코드", {"prompt": "고쳐", "origin": "chat", "workspace_mode": "code"})
    assert yielded == [1, 1]


# ── 앞부분 데우기(ollama) ───────────────────────────────────────────────────────────

MODEL = "some-model:27b"
TOOLS = [{"type": "function", "function": {"name": f"tool_{i}", "description": "d", "parameters": {}}} for i in range(30)]
SYSTEM = {"role": "system", "content": "고정 지침"}


class Server:
    def __init__(self):
        self.resident = {MODEL: 65536}
        self.fail = False

    def client(self, *_a, **_kw):
        server = self

        class Http:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return None

            def close(self):
                self.dead = True

            def get(self, url):
                body = {"models": [{"name": n, "context_length": c} for n, c in server.resident.items()]}
                return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: body, text="")

            def post(self, url, json=None):  # noqa: A002
                if server.fail and (json.get("options") or {}).get("num_predict") == 1:
                    raise RuntimeError("model server down")
                body = {"message": {"role": "assistant", "content": "ok"}, "prompt_eval_count": 19000,
                        "prompt_eval_duration": 21_000_000_000, "load_duration": 0}
                return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: body, text="")

        return Http()


@pytest.fixture()
def cold(tmp_path, monkeypatch):
    """한 번 큰 일을 겪은 앞부분이 디스크에 있고, 앱을 다시 켜서 아직 안 데운(차가운) 상태."""
    server = Server()
    monkeypatch.setattr(ollama_module.httpx, "Client", server.client)
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out", control_token="t")
    config.model_roles = {"chat": MODEL, "code": MODEL}

    def started() -> OllamaClient:
        client = OllamaClient(config)
        monkeypatch.setattr(client, "_make_room_for", lambda *_a, **_kw: None)
        return client

    first = started()
    body = {"model": MODEL, "messages": [SYSTEM, {"role": "user", "content": "뉴스"}], "tools": TOOLS, "stream": False,
            "think": "medium", "options": {"num_ctx": 65536, "temperature": 0.1, "num_predict": 4096}}
    first._front_seen(body)
    client = started()
    client.__dict__["_last_send_at"] = time.monotonic() - 60
    return SimpleNamespace(client=client, server=server, config=config, started=started, body=body)


def test_front_is_warm_follows_the_remembered_front(cold):
    assert cold.client.front_is_warm() is False          # 앱을 다시 켠 뒤 아직 안 데움
    assert cold.client.prime_front("idle")["ok"] is True
    assert cold.client.front_is_warm() is True
    cold.client.front_engine_unloaded()                  # 모델을 내렸다 — 다시 차갑다
    assert cold.client.front_is_warm() is False


def test_front_is_warm_when_there_is_nothing_to_wait_for(cold, tmp_path):
    cold.config.front_prime_enabled = False              # 데우기가 꺼져 있으면 기다려도 따뜻해지지 않는다 → 메우지 않는다
    assert cold.client.front_is_warm() is True
    cold.config.front_prime_enabled = True
    fresh_config = JarvisConfig(runtime_root=tmp_path / "x", data_dir=tmp_path / "x" / "data", output_dir=tmp_path / "x" / "out",
                                control_token="t")
    assert OllamaClient(fresh_config).front_is_warm() is True        # 기억한 앞부분이 없다


def test_the_engine_bridge_is_always_warm(cold, monkeypatch):
    monkeypatch.setattr(cold.client, "_uses_engine_bridge", lambda: True)
    monkeypatch.setattr(cold.client, "_prime_candidates", lambda: [{"key": "never-primed", "model": MODEL}])   # 차가운 앞부분이 있어도
    assert cold.client.front_is_warm() is True


def test_two_prime_failures_in_a_row_block_the_bridge_and_a_success_clears_it(cold):
    cold.server.fail = True
    assert cold.client.bridge_blocked() == ""
    assert cold.client.prime_front("idle")["ok"] is False
    assert cold.client.bridge_blocked() == ""            # 한 번은 아직
    assert cold.client.prime_front("idle")["ok"] is False
    assert cold.client.bridge_blocked() == "prime_failed"
    cold.server.fail = False
    assert cold.client.prime_front("idle")["ok"] is True
    assert cold.client.bridge_blocked() == ""


def test_a_cancelled_or_yielded_prime_is_not_a_failure(cold):
    assert cold.client.prime_front("idle")["ok"] is True
    for row in ({"ok": False, "cancelled": True}, {"ok": False, "skipped": "foreground"}, {"ok": False, "skipped": "heavy_work"},
                {"ok": False, "skipped": "all_warm"}):
        for _ in range(3):
            cold.client._note_prime_outcome(row)
    assert cold.client.bridge_blocked() == ""


def test_a_success_between_two_failures_resets_the_count(cold):
    cold.server.fail = True
    cold.client.prime_front("idle")
    cold.server.fail = False
    cold.client.front_engine_unloaded()
    assert cold.client.prime_front("idle")["ok"] is True
    cold.server.fail = True
    cold.client.front_engine_unloaded()
    cold.client.prime_front("idle")
    assert cold.client.bridge_blocked() == ""


@pytest.mark.parametrize("extra", OPEN)
def test_project_folder_and_branch_repo_work_can_be_bridged(rig, extra):
    # 앱이 새 대화마다 기본 프로젝트 폴더를 걸어 두어, 이것으로 막으면 메우기가 한 번도 일을 못 했다(12-07 대표 판 3개).
    assert rig.runtime._warm_bridge_decision({"prompt": "x", **extra}) != ("local", "private")
