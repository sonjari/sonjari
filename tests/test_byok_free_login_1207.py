"""무료 모델(키 없는 Kilo · 오픈라우터 :free)과 오픈라우터 로그인(OAuth PKCE) — 12-07 대표 「키 없이 · 로그인 한 번으로」."""
from __future__ import annotations

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from alture_jarvis import byok
from alture_jarvis.byok import CONSENT_VERSION, OPENROUTER, Byok, Selection
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis.openrouter_login import OpenRouterLogin

FREE = "kilo-auto/free"
OR_FREE = "nvidia/nemotron-3-ultra-550b-a55b:free"
KEY = "fixture-openrouter-oauth-key-1207"


def reply(content="OK", calls=None):
    message = {"content": content}
    if calls:
        message["tool_calls"] = calls
    return {"choices": [{"message": message, "finish_reason": "stop"}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}}


def cloud(tmp_path, handler):
    return Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(handler))


def base(model, **extra):
    return dict(enabled=True, consent=True, version=CONSENT_VERSION, model=model, **extra)


def test_free_models_need_their_own_consent(tmp_path):
    c = cloud(tmp_path, lambda request: httpx.Response(200, json=reply()))
    with pytest.raises(ValueError, match="free_consent_required"):
        c.configure(base(FREE))
    status = c.configure(base(FREE, free_consent=True))
    assert status["enabled"] and status["selection"]["model"] == FREE
    # 재시작 뒤에도 무료 동의 기록이 있어야 켜진 채로 읽힌다.
    assert Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore()).status()["enabled"]


def test_keyless_free_sends_no_key_even_if_the_user_has_one(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply())

    c = cloud(tmp_path, handler)
    c.save_openrouter_key(KEY)
    assert c.probe(base(FREE, free_consent=True))["text"] is True
    assert seen and all(r.url.host == "ai-gateway.kilo.ai" for r in seen)
    assert all("authorization" not in r.headers for r in seen)
    assert all(KEY not in r.content.decode() for r in seen)
    assert all(r.headers.get("x-title") == "Sonjari" for r in seen)


@pytest.mark.parametrize("model, free_extra, private", [
    (OR_FREE, {"free_consent": True}, False),
    ("qwen/qwen4-35b-a3b", {}, True),
])
def test_openrouter_free_drops_only_the_no_logging_filter(tmp_path, model, free_extra, private):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer " + KEY
        return httpx.Response(200, json=reply())

    c = cloud(tmp_path, handler)
    c.save_openrouter_key(KEY)   # 로그인으로 받은 키 — 붙여 넣지 않고 켠다
    assert c.status()["has_openrouter_key"] is True
    c.probe(base(model, **free_extra))
    provider = bodies[0]["provider"]
    assert provider["require_parameters"] is True
    assert ("zdr" in provider and provider["data_collection"] == "deny") is private


@pytest.mark.parametrize("error, reason", [
    ({"code": 429, "message": "Rate limit exceeded: free-models-per-day"}, "rate_limited"),
    ({"code": "insufficient_quota", "message": "no credits"}, "credits"),
])
def test_429_is_split_into_limit_and_credits(tmp_path, error, reason):
    c = cloud(tmp_path, lambda request: httpx.Response(429, json={"error": error}))
    with pytest.raises(byok.ApiError, match=reason):
        c.probe(base(FREE, free_consent=True))


def test_free_list_is_offered_with_provider_and_key_need(tmp_path):
    rows = cloud(tmp_path, lambda r: httpx.Response(200, json=reply())).status()["free_models"]
    assert {(r["id"], r["provider"], r["needs_key"]) for r in rows} == {(FREE, "kilo", False), (OR_FREE, "openrouter", True)}


# ── 오픈라우터 로그인 ───────────────────────────────────────────────────────


def test_login_pkce_state_and_single_use(tmp_path):
    saved, opened, exchanged = [], [], []

    def exchange(code, verifier):
        exchanged.append((code, verifier))
        return KEY

    login = OpenRouterLogin(saved.append, open_url=opened.append, exchange=exchange)
    started = login.start()
    url = urlsplit(started["url"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert (url.scheme, url.netloc, url.path) == ("https", "openrouter.ai", "/auth")
    assert query["code_challenge_method"] == "S256" and opened == [started["url"]]
    callback = urlsplit(query["callback_url"])
    assert callback.hostname == "localhost" and callback.path == "/callback"
    local = f"http://127.0.0.1:{callback.port}/callback"

    # 남의 요청(state 다름)은 버리고 기다림은 이어 간다.
    assert httpx.get(local, params={"code": "x", "state": "forged"}, timeout=5).status_code == 400
    assert login.status()["state"] == "waiting" and not saved

    assert httpx.get(local, params={"code": "real-code", "state": query["state"]}, timeout=5).status_code == 200
    assert saved == [KEY] and login.status() == {"state": "done"}
    code, verifier = exchanged[0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert code == "real-code" and challenge == query["code_challenge"]


def test_login_exchange_failure_is_reported_without_saving(tmp_path):
    saved = []

    def exchange(code, verifier):
        raise RuntimeError("exchange_403")

    login = OpenRouterLogin(saved.append, open_url=lambda url: None, exchange=exchange)
    query = {k: v[0] for k, v in parse_qs(urlsplit(login.start()["url"]).query).items()}
    port = urlsplit(query["callback_url"]).port
    assert httpx.get(f"http://127.0.0.1:{port}/callback", params={"code": "c", "state": query["state"]}, timeout=5).status_code == 400
    assert not saved and login.status() == {"state": "failed", "error": "exchange_403"}


def test_saved_login_key_goes_to_the_openrouter_slot_only(tmp_path):
    store = MemoryCredentialStore()
    c = Byok(tmp_path, KnownSecrets(), credentials=store)
    c.save_openrouter_key(KEY)
    assert store.read(Selection(OPENROUTER, "anything", False).credential) == KEY
    assert store.read(Selection("https://example.com/v1/chat/completions", "m", True).credential) is None
