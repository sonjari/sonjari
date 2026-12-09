"""무료 모델 사슬(Kilo → 오픈라우터 :free) — 12-07 대표.

붙드는 것:
- 사슬은 동의한 공급자만 · 오픈라우터는 저장된 키가 있어야 · 옛 설정(무료 하나)은 하나짜리 사슬
- 판은 사슬에서 쉬는 중이 아닌 첫 공급자로 시작 · 한도(429)·안 됨이 나면 그 공급자를 쉬게 하고 **이 판은 로컬로 마친다**(판 도중 공급자 교체 없음)
  → 다음 판이 다음 공급자로 시작 · 전부 쉬면 로컬 + `free_all_limited`
- 한도를 피하려는 짓 없음: 쉬는 공급자에는 요청을 안 보낸다 · 한 번 실패하면 재시도 없음
- 실제로 일한 공급자(`model_provider_used`) · 오픈라우터 키 정보(GET /api/v1/key, 5분 캐시) · 연결 끊기(이 PC 의 키만 지움)
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from alture_jarvis import byok
from alture_jarvis.api import create_app
from alture_jarvis.byok import CONSENT_VERSION, OPENROUTER, Byok, Selection
from alture_jarvis.config import JarvisConfig
from alture_jarvis.delegation import summarize_job
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore

KILO_MODEL = "kilo-auto/free"
OR_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
KEY = "fixture-openrouter-oauth-key-1207"
MESSAGES = [{"role": "user", "content": "안녕"}]
HOUR = 3600


def reply(content="OK"):
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1}}


class Wire:
    """호스트별로 다르게 답하는 가짜 서버 + 받은 요청 기록."""

    def __init__(self):
        self.kilo = (200, {}, None)       # (상태, 헤더, 본문 — None 이면 정상 답)
        self.orr = (200, {}, None)
        self.key_reply = (200, {"data": {"label": "sk-or-v1-abc...xyz", "limit": 10, "limit_remaining": 7.5, "usage": 2.5,
                                          "is_free_tier": False, "free_model_daily_requests": {"used": 3, "limit": 1000, "remaining": 997}}})
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "openrouter.ai" and request.url.path == "/api/v1/key":
            status, body = self.key_reply
            return httpx.Response(status, json=body)
        status, headers, body = self.kilo if request.url.host == "ai-gateway.kilo.ai" else self.orr
        if body is None:
            body = reply() if status == 200 else {"error": {"code": status}}
        return httpx.Response(status, json=body, headers=headers)

    def hosts(self, path="/api/v1/chat/completions"):
        return [r.url.host for r in self.requests if r.url.path.endswith("chat/completions")]


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def make(tmp_path, wire=None, *, clock=None, store=None):
    wire = wire or Wire()
    cloud = Byok(tmp_path, KnownSecrets(), credentials=store or MemoryCredentialStore(), transport=httpx.MockTransport(wire))
    if clock:
        cloud.clock = clock
    return cloud, wire


def chain_body(chain, **extra):
    return dict(enabled=True, consent=True, version=CONSENT_VERSION, free_consent=True, chain=chain, **extra)


def both(tmp_path, **kwargs):
    cloud, wire = make(tmp_path, **kwargs)
    cloud.save_openrouter_key(KEY)
    cloud.configure(chain_body(["kilo", "openrouter"]))
    return cloud, wire


def ask():
    return byok.chat(MESSAGES, tools=None, role="chat", temperature=0)


def run_job(cloud, place="", asks=1):
    notes: list[str] = []
    answers = []
    with cloud.job("j", notes.append, place) as report:
        for _ in range(asks):
            answers.append(ask())
    return answers, notes, report


# ── 설정: 사슬은 동의한 공급자만 ───────────────────────────────────────────────────

def test_chain_needs_free_consent_and_a_known_unique_list(tmp_path):
    cloud, _ = make(tmp_path)
    cloud.save_openrouter_key(KEY)
    for chain in ([], ["nope"], ["kilo", "kilo"], "kilo", [["kilo"]], ["kilo", "openrouter", "kilo"]):
        with pytest.raises(ValueError, match="invalid_settings"):
            cloud.configure(chain_body(chain))
    with pytest.raises(ValueError, match="free_consent_required"):
        cloud.configure({**chain_body(["kilo"]), "free_consent": False})
    with pytest.raises(ValueError, match="consent_required"):
        cloud.configure({**chain_body(["kilo"]), "consent": False})
    assert cloud.status()["enabled"] is False and not cloud.path.exists()      # 거절된 요청은 아무것도 켜지 않는다


def test_openrouter_in_the_chain_requires_a_stored_key(tmp_path):
    cloud, wire = make(tmp_path)
    with pytest.raises(ValueError, match="key_required"):
        cloud.configure(chain_body(["kilo", "openrouter"]))
    with pytest.raises(ValueError, match="key_required"):
        cloud.configure(chain_body(["openrouter", "kilo"]))
    assert cloud.status()["enabled"] is False and wire.requests == []
    # Kilo 하나짜리는 키가 없어도 된다 · 키는 한 줄로 같이 줘도 된다(붙여 넣기)
    assert cloud.configure(chain_body(["kilo"]))["free_chain"] == ["kilo"]
    assert cloud.configure(chain_body(["kilo", "openrouter"], key=KEY))["free_chain"] == ["kilo", "openrouter"]


def test_chain_order_is_kept_and_survives_restart(tmp_path):
    store = MemoryCredentialStore()
    cloud, _ = make(tmp_path, store=store)
    cloud.save_openrouter_key(KEY)
    status = cloud.configure(chain_body(["openrouter", "kilo"]))
    assert status["enabled"] and status["free_chain"] == ["openrouter", "kilo"]
    assert status["selection"]["model"] == OR_MODEL
    again = Byok(tmp_path, KnownSecrets(), credentials=store).status()
    assert again["free_chain"] == ["openrouter", "kilo"] and again["free_cooldowns"] == {"kilo": None, "openrouter": None}


def test_old_single_free_config_is_a_chain_of_one(tmp_path):
    """옛 판이 쓴 파일(free_chain 없음)을 그대로 읽는다 — 켜짐 · 한 공급자 · 그 공급자로 일한다."""
    for model, endpoint, provider in ((KILO_MODEL, byok.KILO, "kilo"), (OR_MODEL, OPENROUTER, "openrouter")):
        sub = tmp_path / provider
        sub.mkdir()
        store = MemoryCredentialStore()
        wire = Wire()
        cloud = Byok(sub, KnownSecrets(), credentials=store, transport=httpx.MockTransport(wire))
        cloud.save_openrouter_key(KEY)
        cloud.path.write_text(json.dumps({"enabled": True, "consent_version": CONSENT_VERSION, "consented_at": 5.0,
                                          "free_consent": True, "endpoint": endpoint, "model": model, "custom": False}),
                              encoding="utf8")
        status = cloud.status()
        assert status["enabled"] and status["free_chain"] == [provider]
        answers, notes, report = run_job(cloud, "free")
        assert answers[0]["content"] == "OK" and notes == [] and wire.hosts() == [
            "ai-gateway.kilo.ai" if provider == "kilo" else "openrouter.ai"]
        assert report["provider"] == provider


def test_old_config_with_a_paid_model_has_no_chain_and_ignores_a_planted_chain(tmp_path):
    cloud, wire = make(tmp_path)
    cloud.configure(dict(enabled=True, consent=True, version=CONSENT_VERSION, model="qwen/qwen4-35b-a3b", key=KEY))
    data = json.loads(cloud.path.read_text(encoding="utf8"))
    data["free_chain"] = ["kilo"]               # 손으로 끼워 넣어도 유료 선택은 무료 길로 새지 않는다
    cloud.path.write_text(json.dumps(data), encoding="utf8")
    status = cloud.status()
    assert status["free_chain"] == [] and status["selection"]["model"] == "qwen/qwen4-35b-a3b"
    run_job(cloud)
    assert wire.hosts() == ["openrouter.ai"]


def test_planted_chain_without_free_consent_is_not_enabled(tmp_path):
    cloud, wire = both(tmp_path)
    data = json.loads(cloud.path.read_text(encoding="utf8"))
    data.pop("free_consent")
    cloud.path.write_text(json.dumps(data), encoding="utf8")
    assert cloud.status()["enabled"] is False and cloud.status()["free_chain"] == []
    assert run_job(cloud)[0] == [None] and wire.requests == []


# ── 같은 판은 시작한 공급자로, 한도가 차면 다음 판이 다음 공급자로 ───────────────────

def test_first_provider_limited_then_the_next_job_uses_the_second(tmp_path):
    # 12-07 대표: 판 도중 한도면 같은 판에서 다음 무료 공급자로 이어 간다(Kilo · 오픈라우터 무료는 같은 Nemotron).
    clock = Clock()
    cloud, wire = both(tmp_path, clock=clock)
    wire.kilo = (429, {}, {"error": {"code": 429, "message": "rate limit"}})

    answers, notes, report = run_job(cloud, "free")
    assert answers[0]["content"] == "OK" and notes == ["free_switched"]
    assert wire.hosts() == ["ai-gateway.kilo.ai", "openrouter.ai"]     # Kilo 한 번 실패 · 재시도 없이 오픈라우터로
    assert report["used"] == "free" and report["provider"] == "openrouter" and report["switched"] == [["kilo", "openrouter"]]
    assert wire.requests[-1].headers["authorization"] == "Bearer " + KEY
    cooling = cloud.status()["free_cooldowns"]
    assert cooling["kilo"] == clock.now + HOUR and cooling["openrouter"] is None

    answers, notes, report = run_job(cloud, "free")                     # 다음 판도 오픈라우터(Kilo 는 쉬는 중)
    assert answers[0]["content"] == "OK" and notes == []
    assert wire.hosts()[-1] == "openrouter.ai" and wire.hosts().count("ai-gateway.kilo.ai") == 1
    assert report["used"] == "free" and report["provider"] == "openrouter"


def test_without_a_chosen_place_the_chain_is_used_too_and_the_provider_is_recorded(tmp_path):
    cloud, wire = both(tmp_path, clock=Clock())
    wire.kilo = (429, {}, None)
    run_job(cloud)
    answers, notes, report = run_job(cloud)
    assert answers[0]["content"] == "OK" and report == {"provider": "openrouter"}


def test_all_providers_cooling_means_local_with_a_reason_and_no_requests(tmp_path):
    clock = Clock()
    cloud, wire = both(tmp_path, clock=clock)
    wire.kilo = (429, {}, None)
    wire.orr = (429, {}, None)
    run_job(cloud, "free")
    run_job(cloud, "free")
    assert wire.hosts() == ["ai-gateway.kilo.ai", "openrouter.ai"]
    sent = len(wire.requests)

    for place in ("free", ""):
        answers, notes, report = run_job(cloud, place, asks=2)
        assert answers == [None, None] and notes == ["free_all_limited"]
        assert report["provider"] == "local" and report["note"] == "free_all_limited"
    assert len(wire.requests) == sent                                  # 쉬는 동안 한 번도 안 두드렸다
    assert report.get("used", "local") == "local"

    clock.now += HOUR + 1                                              # 풀리면 다시 첫 공급자부터
    wire.kilo = (200, {}, None)
    assert run_job(cloud, "free")[0][0]["content"] == "OK" and wire.hosts()[-1] == "ai-gateway.kilo.ai"


def test_switch_inside_one_job_goes_to_the_next_free_then_local(tmp_path):
    cloud, wire = both(tmp_path, clock=Clock())
    notes: list[str] = []
    with cloud.job("j", notes.append, "free") as report:
        assert ask()["content"] == "OK"                                 # 1번째: Kilo 성공
        wire.kilo = (429, {}, None)
        assert ask()["content"] == "OK"                                 # 2번째: Kilo 한도 → 같은 판에서 오픈라우터로 이어 감
        wire.kilo = (200, {}, None)
        assert ask()["content"] == "OK"                                 # 3번째: 쉬는 Kilo 로 되돌아가지 않는다
        wire.orr = (429, {}, None)
        assert ask() is None and ask() is None                          # 오픈라우터도 한도 → 그때 로컬, 끝까지 로컬
    assert wire.hosts() == ["ai-gateway.kilo.ai", "ai-gateway.kilo.ai", "openrouter.ai", "openrouter.ai", "openrouter.ai"]
    assert notes == ["free_switched", "rate_limited"]
    assert report["used"] == "mixed" and report["provider"] == "openrouter"
    assert report["switched"] == [["kilo", "openrouter"]]


def test_openrouter_first_chain_starts_on_openrouter(tmp_path):
    cloud, wire = make(tmp_path, clock=Clock())
    cloud.save_openrouter_key(KEY)
    cloud.configure(chain_body(["openrouter", "kilo"]))
    assert run_job(cloud)[0][0]["content"] == "OK" and wire.hosts() == ["openrouter.ai"]
    wire.orr = (429, {}, None)
    run_job(cloud)                                                      # 오픈라우터 한도 → 같은 판에서 Kilo 로
    run_job(cloud)                                                      # 다음 판은 바로 Kilo
    assert wire.hosts() == ["openrouter.ai", "openrouter.ai", "ai-gateway.kilo.ai", "ai-gateway.kilo.ai"]


def test_unavailable_rests_a_provider_only_briefly(tmp_path):
    clock = Clock()
    cloud, wire = both(tmp_path, clock=clock)
    wire.kilo = (503, {}, None)
    _, notes, _ = run_job(cloud)
    assert notes == ["free_switched"] and cloud.status()["free_cooldowns"]["kilo"] == clock.now + 600
    clock.now += 601
    assert cloud.status()["free_cooldowns"]["kilo"] is None


def test_kilo_only_chain_limited_mid_job_falls_back_to_local(tmp_path):
    # 사슬에 다음 무료가 없으면(Kilo 하나) 지금처럼 그 판은 로컬로 마친다.
    clock = Clock()
    cloud, wire = make(tmp_path, clock=clock)
    cloud.configure(chain_body(["kilo"]))
    wire.kilo = (429, {}, None)
    answers, notes, _ = run_job(cloud)
    assert answers == [None] and notes == ["rate_limited"] and wire.hosts() == ["ai-gateway.kilo.ai"]


def test_credits_and_auth_errors_do_not_mark_a_limit(tmp_path):
    cloud, wire = both(tmp_path, clock=Clock())
    wire.kilo = (402, {}, None)
    run_job(cloud)
    assert cloud.status()["free_cooldowns"]["kilo"] is None


def test_rate_limit_hint_from_the_response_decides_the_rest_time(tmp_path):
    clock = Clock()
    cloud, wire = both(tmp_path, clock=clock)
    cloud.configure(chain_body(["openrouter", "kilo"]))
    wire.orr = (429, {"X-RateLimit-Reset": str(int((clock.now + 7200) * 1000))}, None)    # 밀리초 epoch
    run_job(cloud)
    assert cloud.status()["free_cooldowns"]["openrouter"] == pytest.approx(clock.now + 7200, abs=1)

    cloud.cooldown.clear()
    wire.orr = (429, {"Retry-After": "300"}, None)
    run_job(cloud)
    assert cloud.status()["free_cooldowns"]["openrouter"] == pytest.approx(clock.now + 300, abs=1)

    cloud.cooldown.clear()                                              # 터무니없는 값은 하루 반을 넘기지 못하고 · 한 분 밑으로 못 내려간다
    wire.orr = (429, {"X-RateLimit-Reset": str(int((clock.now + 90 * 86400) * 1000))}, None)
    run_job(cloud)
    assert cloud.status()["free_cooldowns"]["openrouter"] == pytest.approx(clock.now + byok.COOL_MAX_SEC, abs=1)
    cloud.cooldown.clear()
    wire.orr = (429, {"Retry-After": "1"}, None)
    run_job(cloud)
    assert cloud.status()["free_cooldowns"]["openrouter"] == pytest.approx(clock.now + 60, abs=1)
    cloud.cooldown.clear()
    wire.orr = (429, {"Retry-After": "soon", "X-RateLimit-Reset": "-5"}, None)
    run_job(cloud)
    assert cloud.status()["free_cooldowns"]["openrouter"] == clock.now + HOUR       # 알 수 없는 값 → 한 시간


def test_a_shorter_hint_never_shortens_an_existing_rest(tmp_path):
    clock = Clock()
    cloud, _ = both(tmp_path, clock=clock)
    cloud._cool("kilo", "rate_limited", clock.now + 5000)
    cloud._cool("kilo", "rate_limited", clock.now + 100)
    assert cloud.status()["free_cooldowns"]["kilo"] == clock.now + 5000


def test_rest_survives_a_restart(tmp_path):
    clock = Clock()
    store = MemoryCredentialStore()
    cloud, wire = both(tmp_path, clock=clock, store=store)
    wire.kilo = (429, {}, None)
    run_job(cloud)
    again = Byok(tmp_path, KnownSecrets(), credentials=store, transport=httpx.MockTransport(wire))
    again.clock = clock
    assert again.status()["free_cooldowns"]["kilo"] == clock.now + HOUR
    wire.requests.clear()
    assert run_job(again)[0][0]["content"] == "OK" and wire.hosts() == ["openrouter.ai"]
    Path(tmp_path / "model_api_cooldown.json").write_text("not json", encoding="utf8")     # 망가진 기록은 쉬는 것 없음으로
    assert Byok(tmp_path, KnownSecrets(), credentials=store).status()["free_cooldowns"] == {"kilo": None, "openrouter": None}


def test_a_provider_without_its_key_is_skipped_not_called(tmp_path):
    store = MemoryCredentialStore()
    cloud, wire = both(tmp_path, clock=Clock(), store=store)
    store.delete(Selection(OPENROUTER, "x", False).credential)         # 키가 사라졌다(보안 저장소에서)
    wire.kilo = (429, {}, None)
    run_job(cloud)
    answers, notes, report = run_job(cloud)
    assert answers == [None] and notes == ["free_all_limited"] and wire.hosts() == ["ai-gateway.kilo.ai"]   # 쓸 수 없는 오픈라우터를 두드리지 않는다
    assert cloud.status()["free_chain"] == ["kilo"]


def test_settings_changed_mid_job_sends_the_rest_of_the_job_local(tmp_path):
    cloud, wire = both(tmp_path, clock=Clock())
    with cloud.job("j", lambda reason: None, "free"):
        assert ask()["content"] == "OK"
        cloud.configure(chain_body(["openrouter"]))                     # Kilo 가 사슬에서 빠졌다(동의 시각도 새로)
        assert ask() is None
    assert wire.hosts() == ["ai-gateway.kilo.ai"]


# ── 오픈라우터 키 정보 ───────────────────────────────────────────────────────────

def test_key_info_fields_cache_and_no_key_leak(tmp_path):
    clock = Clock()
    cloud, wire = both(tmp_path, clock=clock)
    assert cloud.status()["openrouter_key_info"] is None                # 상태 읽기는 네트워크를 안 탄다
    assert wire.requests == []
    status = cloud.refresh_openrouter_key_info()
    info = status["openrouter_key_info"]
    assert info == {"limit": 10, "usage": 2.5, "limit_remaining": 7.5, "is_free_tier": False, "checked_at": clock.now,
                    "free_daily": {"used": 3, "limit": 1000, "remaining": 997}}
    probe = wire.requests[0]
    assert (probe.method, str(probe.url), probe.headers["authorization"]) == ("GET", byok.KEY_INFO_URL, "Bearer " + KEY)
    assert KEY not in json.dumps(status) and "sk-or-v1-abc" not in json.dumps(status)    # 키 · 라벨을 화면에 안 낸다
    cloud.refresh_openrouter_key_info()
    assert len(wire.requests) == 1                                      # 5분 안엔 다시 안 묻는다
    clock.now += byok.KEY_INFO_TTL + 1
    cloud.refresh_openrouter_key_info()
    assert len(wire.requests) == 2
    cloud.refresh_openrouter_key_info(force=True)
    assert len(wire.requests) == 3


@pytest.mark.parametrize("reply_", [(401, {"error": "no"}), (200, ["x"]), (200, {"data": "x"}), (200, {})])
def test_key_info_failures_are_null_and_retried_after_a_minute(tmp_path, reply_):
    clock = Clock()
    cloud, wire = both(tmp_path, clock=clock)
    wire.key_reply = reply_
    assert cloud.refresh_openrouter_key_info()["openrouter_key_info"] is None
    cloud.refresh_openrouter_key_info()
    assert len(wire.requests) == 1
    clock.now += byok.KEY_INFO_FAIL_TTL + 1
    wire.key_reply = (200, {"data": {"limit": None, "usage": 0, "limit_remaining": None, "is_free_tier": True}})
    info = cloud.refresh_openrouter_key_info()["openrouter_key_info"]
    assert info["is_free_tier"] is True and info["limit"] is None and "free_daily" not in info


def test_key_info_ignores_wrong_types(tmp_path):
    cloud, wire = both(tmp_path)
    wire.key_reply = (200, {"data": {"limit": "lots", "usage": True, "limit_remaining": -1,
                                     "is_free_tier": "yes", "free_model_daily_requests": {"used": 1, "limit": "x", "remaining": 2}}})
    info = cloud.refresh_openrouter_key_info()["openrouter_key_info"]
    assert info["limit"] is None and info["usage"] is None and info["limit_remaining"] is None
    assert info["is_free_tier"] is None and "free_daily" not in info


def test_key_info_network_failure_and_no_key(tmp_path):
    def boom(request):
        raise httpx.ConnectError("down")

    cloud = Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(boom))
    assert cloud.refresh_openrouter_key_info()["openrouter_key_info"] is None      # 키 없음 → 요청 자체가 없다
    cloud.save_openrouter_key(KEY)
    assert cloud.refresh_openrouter_key_info(force=True)["openrouter_key_info"] is None


# ── 오픈라우터 연결 끊기 ─────────────────────────────────────────────────────────

def test_disconnect_deletes_the_local_key_and_drops_only_openrouter_from_the_chain(tmp_path):
    store = MemoryCredentialStore()
    cloud, wire = both(tmp_path, store=store)
    cloud.refresh_openrouter_key_info()
    sent = len(wire.requests)
    status = cloud.disconnect_openrouter()
    assert len(wire.requests) == sent                                   # 원격으로 폐기하지 않는다(네트워크 호출 없음)
    assert store.read(Selection(OPENROUTER, "x", False).credential) is None
    assert status["has_openrouter_key"] is False and status["openrouter_key_info"] is None
    assert status["enabled"] and status["free_chain"] == ["kilo"] and status["selection"]["model"] == KILO_MODEL
    assert run_job(cloud)[0][0]["content"] == "OK" and wire.hosts()[-1] == "ai-gateway.kilo.ai"
    assert Byok(tmp_path, KnownSecrets(), credentials=store).status()["free_chain"] == ["kilo"]    # 재시작 뒤에도
    # 같은 키(또는 새 키)가 다시 저장돼도 오픈라우터는 저절로 되살아나지 않는다 — 다시 켜려면 동의부터 새로
    assert "openrouter" not in json.loads(cloud.path.read_text(encoding="utf8"))["free_chain"]
    cloud.save_openrouter_key(KEY)
    assert cloud.status()["free_chain"] == ["kilo"]
    assert run_job(cloud)[0][0]["content"] == "OK" and wire.hosts()[-1] == "ai-gateway.kilo.ai"


def test_disconnect_turns_off_what_needs_the_key(tmp_path):
    cloud, wire = make(tmp_path)
    cloud.save_openrouter_key(KEY)
    cloud.configure(chain_body(["openrouter"]))
    status = cloud.disconnect_openrouter()
    assert status["enabled"] is False and status["free_chain"] == [] and run_job(cloud)[0] == [None] and wire.requests == []

    cloud.save_openrouter_key(KEY)                                      # 유료 추천 모델도 같은 키를 쓴다 → 같이 꺼진다
    cloud.configure(dict(enabled=True, consent=True, version=CONSENT_VERSION, model="qwen/qwen4-35b-a3b"))
    assert cloud.status()["enabled"]
    assert cloud.disconnect_openrouter()["enabled"] is False


def test_disconnect_leaves_other_settings_alone(tmp_path):
    cloud, _ = make(tmp_path)
    cloud.configure(chain_body(["kilo"]))
    before = cloud.path.read_text(encoding="utf8")
    status = cloud.disconnect_openrouter()                              # 키가 없어도 · 켜진 Kilo 는 그대로
    assert status["enabled"] and cloud.path.read_text(encoding="utf8") == before
    custom = dict(enabled=True, consent=True, version=CONSENT_VERSION, custom=True, model="m", endpoint="http://127.0.0.1:9/v1", key="fixture-key-1")
    cloud.configure(custom)
    assert cloud.disconnect_openrouter()["selection"]["custom"] is True


def test_disconnect_clears_openrouter_rest_but_not_kilo(tmp_path):
    cloud, _ = both(tmp_path, clock=Clock())
    cloud._cool("openrouter", "rate_limited")
    cloud._cool("kilo", "rate_limited")
    cooling = cloud.disconnect_openrouter()["free_cooldowns"]
    assert cooling["openrouter"] is None and cooling["kilo"] is not None


# ── HTTP 문 · 요약 · 실행기 ──────────────────────────────────────────────────────

def _app(tmp_path):
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="test-token", camera_enabled=False, vision_enabled=False,
                          voice_enabled=False, tts_enabled=False)
    return create_app(config, start_services=False)


def test_http_chain_key_info_and_disconnect(tmp_path):
    app = _app(tmp_path)
    runtime = app.state.jarvis
    wire = Wire()
    store = MemoryCredentialStore()
    runtime.byok = Byok(runtime.config.data_dir, KnownSecrets(), credentials=store, transport=httpx.MockTransport(wire))
    runtime.byok.save_openrouter_key(KEY)
    headers = {"X-JARVIS-TOKEN": "test-token"}
    with TestClient(app) as client:
        assert client.delete("/v1/settings/model-api/openrouter-key").status_code in (401, 403)
        put = client.put("/v1/settings/model-api", headers=headers, json=chain_body(["kilo", "openrouter"]))
        assert put.status_code == 200 and put.json()["free_chain"] == ["kilo", "openrouter"]
        bad = client.put("/v1/settings/model-api", headers=headers, json={**chain_body(["kilo"]), "free_consent": False})
        assert (bad.status_code, bad.json()["detail"]) == (400, "free_consent_required")
        assert client.put("/v1/settings/model-api", headers=headers, json=chain_body(["x"])).status_code == 400
        info = client.get("/v1/settings/model-api/openrouter-key", headers=headers).json()
        assert info["openrouter_key_info"]["is_free_tier"] is False
        gone = client.delete("/v1/settings/model-api/openrouter-key", headers=headers).json()
        assert gone["has_openrouter_key"] is False and gone["free_chain"] == ["kilo"]
    assert store.read(Selection(OPENROUTER, "x", False).credential) is None


def test_host_summary_shows_the_provider_that_ran():
    def finished(**extra):
        return {"id": "j", "status": "completed", "payload": {}, "result": {"answer": "끝", "agent_trace": {}, **extra}}

    for value in ("kilo", "openrouter", "local"):
        assert summarize_job(finished(model_provider_used=value))["model_provider_used"] == value
    assert "model_provider_used" not in summarize_job(finished(model_provider_used="elsewhere"))
    assert "model_provider_used" not in summarize_job(finished())


def test_runtime_records_the_provider_in_the_job_result(tmp_path):
    app = _app(tmp_path)
    runtime = app.state.jarvis
    (tmp_path / "b").mkdir()
    cloud, wire = both(tmp_path / "b", clock=Clock())
    runtime.byok = cloud
    runtime._chat_job_inner = lambda job: {"answer": "x", "asked": ask()}
    wire.kilo = (429, {}, None)
    first = runtime._chat_job({"id": "a", "payload": {"prompt": "x", "model_place": "free"}})
    assert first["model_provider_used"] == "openrouter" and first["model_place_used"] == "free"   # 같은 판에서 이어 감
    second = runtime._chat_job({"id": "b", "payload": {"prompt": "x", "model_place": "free"}})
    assert second["model_provider_used"] == "openrouter" and second["model_place_used"] == "free"
    plain = runtime._chat_job({"id": "c", "payload": {"prompt": "x"}})
    assert plain["model_provider_used"] == "openrouter" and "model_place_used" not in plain
    wire.orr = (429, {}, None)
    last = runtime._chat_job({"id": "e", "payload": {"prompt": "x", "model_place": "free"}})
    assert last["model_provider_used"] == "local" and last["model_place_note"] in ("rate_limited", "free_all_limited")
    cloud.configure({"enabled": False})
    off = runtime._chat_job({"id": "d", "payload": {"prompt": "x"}})
    assert "model_provider_used" not in off




def test_free_first_runs_project_folder_work_but_keeps_direct_code_work_on_this_pc(tmp_path):
    # 12-07 대표: 앱이 새 대화마다 프로젝트 폴더를 걸어 두므로 그것으로는 막지 않는다(막으면 무료가 한 번도 일을 못 함).
    # 원래 폴더를 바로 고치는 코드 모드만 이 PC — 무료 공급자에 요청 0번 + 까닭 알림.
    app = _app(tmp_path)
    runtime = app.state.jarvis
    (tmp_path / "b").mkdir()
    cloud, wire = both(tmp_path / "b", clock=Clock())
    runtime.byok = cloud
    notes: list[dict] = []
    original = runtime.events.publish
    runtime.events.publish = lambda event, payload=None: (notes.append({"event": event, **(payload or {})}), original(event, payload))[1]
    runtime._chat_job_inner = lambda job: {"answer": "x", "asked": ask()}
    folder = runtime._chat_job({"id": "p", "payload": {"prompt": "x", "project_folder": str(tmp_path)}})
    assert folder["model_provider_used"] in ("kilo", "openrouter") and len(wire.hosts()) == 1
    code = runtime._chat_job({"id": "c", "payload": {"prompt": "x", "workspace_mode": "code"}})
    assert len(wire.hosts()) == 1 and code.get("model_provider_used") in (None, "local")
    assert any(n.get("event") == "byok_notice" and n.get("reason") == "private_local" for n in notes)
