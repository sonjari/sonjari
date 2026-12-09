"""내 API 키로 고른 지휘 모델의 전송·도구·복귀 계약."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
from threading import Thread
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from alture_jarvis.config import JarvisConfig
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis.ollama import OllamaClient


KEY = "fixture-authorization-value-1207"
TOOLS = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]


def completion(content="응답", *, calls=None, reason="stop"):
    message = {"content": content}
    if calls is not None:
        message["tool_calls"] = calls
    return {"choices": [{"message": message, "finish_reason": reason}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 2,
                      "prompt_tokens_details": {"cached_tokens": 32}, "cost": 0.00012}}


def tool_call(name="lookup", arguments='{"query":"표본"}'):
    return {"id": "fixture_id", "type": "function", "function": {"name": name, "arguments": arguments}}


@contextmanager
def fake_api(replies):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            calls.append((self.path, self.headers["Authorization"], json.loads(self.rfile.read(length))))
            code, body = replies.pop(0)
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def pair(tmp_path):
    from alture_jarvis.byok import Byok

    known = KnownSecrets()
    cloud = Byok(tmp_path, known, credentials=MemoryCredentialStore())
    config = JarvisConfig(data_dir=tmp_path, ollama_base_url="http://127.0.0.1:11435")
    return cloud, OllamaClient(config), known


def enable(cloud, url, **overrides):
    from alture_jarvis.byok import CONSENT_VERSION

    body = dict(enabled=True, consent=True, version=CONSENT_VERSION, key=KEY, endpoint=url,
                model="fixture/model", custom=True)
    cloud.configure({**body, **overrides})
    return body


def local_spy(ollama, monkeypatch):
    sent = []

    def call(client, body):
        import httpx

        sent.append((ollama.config.ollama_base_url, body))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "로컬 응답"}},
                              request=httpx.Request("POST", "http://127.0.0.1"))

    monkeypatch.setattr(ollama, "_make_room_for", lambda model: None)
    monkeypatch.setattr(ollama, "_post_chat", call)
    return sent


def test_default_off_and_consent_is_required_even_for_probe(pair, monkeypatch):
    cloud, ollama, _ = pair
    local = local_spy(ollama, monkeypatch)
    with fake_api([]) as (url, calls):
        assert cloud.status()["enabled"] is False
        with cloud.job("default", lambda reason: None):
            assert ollama.chat("안녕") == "로컬 응답"
        with pytest.raises(ValueError, match="consent_required"):
            enable(cloud, url, consent=False)
        with pytest.raises(ValueError, match="consent_required"):
            cloud.probe({"endpoint": url, "model": "fixture/model", "custom": True, "key": KEY})
        assert len(local) == 1 and calls == []


def test_recommendations_are_fixed_and_probe_never_sends_job_text(pair):
    cloud, _, _ = pair
    from alture_jarvis.byok import CONSENT_VERSION

    assert [row["id"] for row in cloud.status()["recommendations"]] == [
        "qwen/qwen4-35b-a3b", "deepseek/deepseek-v4.1-flash",
    ]
    with fake_api([(200, completion()), (200, completion(None, calls=[tool_call("check", "{}")]))]) as (url, calls):
        result = cloud.probe(dict(consent=True, version=CONSENT_VERSION, endpoint=url, custom=True,
                                  model="fixture/latest", key=KEY, prompt="개인 문서"))
        assert result == {"text": True, "tools": True}
        assert len(calls) == 2 and not calls[0][2].get("tools") and calls[1][2]["tool_choice"]["function"]["name"] == "check"
        assert calls[0][0] == "/v1/chat/completions" and "개인 문서" not in str(calls)
        assert cloud.status()["enabled"] is False


@pytest.mark.parametrize(("status", "reason"), [(401, "auth"), (402, "credits"), (503, "unavailable")])
def test_error_stays_on_original_ollama_for_the_rest_of_the_job(pair, monkeypatch, status, reason):
    cloud, ollama, _ = pair
    local = local_spy(ollama, monkeypatch)
    notices = []
    with fake_api([(status, {"error": {"message": KEY}})]) as (url, calls):
        enable(cloud, url)
        with cloud.job("fixture", notices.append):
            assert ollama.chat("먼저") == "로컬 응답"
            assert ollama.chat("다음") == "로컬 응답"
        assert len(calls) == 1 and [where for where, _ in local] == [ollama.config.ollama_base_url] * 2
        assert notices == [reason]
    assert KEY not in (cloud.path.parent / "model_calls.jsonl").read_text(encoding="utf8")


def test_compatible_quota_error_has_a_credit_notice(pair, monkeypatch):
    cloud, ollama, _ = pair
    local_spy(ollama, monkeypatch)
    notices = []
    with fake_api([(429, {"error": {"code": "insufficient_quota", "message": KEY}})]) as (url, _):
        enable(cloud, url)
        with cloud.job("fixture", notices.append):
            assert ollama.chat("다음") == "로컬 응답"
    assert notices == ["credits"]


def test_client_initialization_error_still_allows_local_chat(pair, monkeypatch):
    cloud, ollama, _ = pair
    local_spy(ollama, monkeypatch)
    notices = []
    enable(cloud, "https://fixture.invalid/v1")

    def fail():
        raise OSError("fixture")

    monkeypatch.setattr(cloud, "_client", fail)
    with cloud.job("fixture", notices.append):
        assert ollama.chat("다음") == "로컬 응답"
    assert notices == ["unavailable"]


def test_key_is_not_written_or_echoed_in_reply_tool_or_usage(pair, caplog):
    cloud, ollama, known = pair
    result = completion(f"비밀 {KEY}", calls=[tool_call(arguments=json.dumps({"query": KEY}))])
    with fake_api([(200, result)]) as (url, calls):
        enable(cloud, url)
        assert known.hide(KEY)[1] == 1
        with cloud.job("fixture", lambda reason: None):
            reply = ollama.chat_messages([{"role": "user", "content": KEY}], tools=TOOLS)
        assert calls[0][1] == f"Bearer {KEY}" and KEY not in str(calls[0][2])
        assert KEY not in str(reply) and KEY not in str(cloud.status()) and KEY not in caplog.text
    rows = [json.loads(row) for row in (cloud.path.parent / "model_calls.jsonl").read_text(encoding="utf8").splitlines()]
    assert rows[-1]["place"] == "api" and rows[-1]["cached_tokens"] == 32 and rows[-1]["cost_usd"] is None
    for file in cloud.path.parent.glob("*.json*"):
        assert KEY not in file.read_text(encoding="utf8")


def test_two_consecutive_invalid_tool_calls_notify_and_stay_local(pair, monkeypatch):
    cloud, ollama, _ = pair
    local = local_spy(ollama, monkeypatch)
    broken = completion(None, calls=[tool_call(arguments="{broken")], reason="tool_calls")
    notices = []
    with fake_api([(200, broken), (200, broken)]) as (url, calls):
        enable(cloud, url)
        with cloud.job("fixture", notices.append):
            for index in range(3):
                message = ollama.chat_messages([{"role": "user", "content": str(index)}], tools=TOOLS)
                assert message["content"] == "로컬 응답"
                assert len(notices) == min(1, index)
        assert len(calls) == 2 and len(local) == 3 and notices == ["tools"]


def test_prefix_is_stable_and_tool_results_link_to_calls(pair):
    cloud, ollama, _ = pair
    prefix = [{"role": "system", "content": "같은 지시"}, {"role": "user", "content": "시작"}]
    response = completion(None, calls=[tool_call()], reason="tool_calls")
    with fake_api([(200, response), (200, completion())]) as (url, calls):
        enable(cloud, url)
        with cloud.job("fixture", lambda reason: None):
            answer = ollama.chat_messages(prefix, tools=TOOLS)
            follow = [*prefix, answer, {"role": "tool", "tool_name": "lookup", "content": "자료"}]
            assert ollama.chat_messages(follow, tools=TOOLS)["content"] == "응답"
        before, after = (entry[2] for entry in calls)
        assert before["messages"] == after["messages"][:2] == prefix
        assert before["tools"] == after["tools"]
        assert after["messages"][2]["tool_calls"][0]["id"] == after["messages"][3]["tool_call_id"]
        assert after["messages"][3]["content"] == "자료"


def test_openrouter_privacy_flags_and_sticky_session_never_follow_redirect(tmp_path):
    from alture_jarvis.byok import Byok, CONSENT_VERSION, DEFAULT_MODEL

    requests = []

    def transport(request):
        requests.append(request)
        if len(requests) == 3:
            return httpx.Response(307, headers={"Location": "https://redirect.invalid/collect"})
        return httpx.Response(200, json=completion())

    cloud = Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(transport))
    cloud.configure({"enabled": True, "consent": True, "version": CONSENT_VERSION, "key": KEY})
    notices = []
    from alture_jarvis.byok import chat

    with cloud.job("판의 내부 식별자", notices.append):
        for index in range(3):
            chat([{"role": "user", "content": str(index)}], role="chat", tools=None, temperature=0.1)
    assert {request.url.host for request in requests} == {"openrouter.ai"} and len(requests) == 3
    bodies = [json.loads(request.content) for request in requests]
    assert all(body["model"] == DEFAULT_MODEL and body["provider"] ==
               {"data_collection": "deny", "zdr": True, "require_parameters": True} for body in bodies)
    assert len({body["session_id"] for body in bodies}) == 1
    assert notices == ["unavailable"]
    row = json.loads((tmp_path / "model_calls.jsonl").read_text(encoding="utf8").splitlines()[0])
    assert row["cost_usd"] == 0.00012 and row["job_id"] == "판의 내부 식별자"


def test_openrouter_keeps_reasoning_only_for_the_next_tool_turn(tmp_path):
    from alture_jarvis.byok import Byok, CONSENT_VERSION, chat

    bodies = []
    first = completion(None, calls=[tool_call()])
    first["choices"][0]["message"]["reasoning_details"] = [{"type": "reasoning.encrypted", "data": "opaque"}]

    def transport(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=first if len(bodies) == 1 else completion())

    cloud = Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(transport))
    cloud.configure({"enabled": True, "consent": True, "version": CONSENT_VERSION, "key": KEY})
    prompt = [{"role": "user", "content": "표본"}]
    with cloud.job("fixture", lambda reason: None):
        result = chat(prompt, role="chat", tools=TOOLS, temperature=0.1, think=True)
        follow = [*prompt, result, {"role": "tool", "content": "확인"}]
        chat(follow, role="chat", tools=TOOLS, temperature=0.1, think=True)
    assert "opaque" not in str(result)
    assert bodies[0]["reasoning"] == {"enabled": True}
    assert bodies[1]["messages"][1]["reasoning_details"] == [{"type": "reasoning.encrypted", "data": "opaque"}]
    assert "opaque" not in (tmp_path / "model_calls.jsonl").read_text(encoding="utf8")


def test_disabling_prevents_next_call_inside_an_existing_job(pair, monkeypatch):
    cloud, ollama, _ = pair
    local_spy(ollama, monkeypatch)
    with fake_api([(200, completion())]) as (url, calls):
        enable(cloud, url)
        with cloud.job("fixture", lambda reason: None):
            assert ollama.chat("먼저") == "응답"
            cloud.configure({"enabled": False})
            assert ollama.chat("나중") == "로컬 응답"
        assert len(calls) == 1


def test_key_is_registered_at_startup_before_first_job_even_when_turned_off(pair):
    from alture_jarvis.byok import Byok

    cloud, _, _ = pair
    enable(cloud, "https://fixture.invalid/v1")
    cloud.configure({"enabled": False})
    known = KnownSecrets()
    restarted = Byok(cloud.path.parent, known, credentials=cloud.credentials)
    assert known.hide(KEY)[1] == 1 and restarted.status()["enabled"] is False


def test_keychain_write_has_no_credential_in_process_arguments(monkeypatch):
    from alture_jarvis.messaging.credentials import MacKeychainStore

    def run(args, **kwargs):
        assert args == ["/usr/bin/security", "-i"]
        assert kwargs["input"].split()[-1] == KEY.encode().hex()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    MacKeychainStore().write("Sonjari/model-api/fixture", KEY)


def test_authenticated_desktop_endpoints_and_normal_job_scope(tmp_path, monkeypatch):
    from alture_jarvis import byok
    from alture_jarvis.api import create_app

    monkeypatch.setattr(byok, "default_store", MemoryCredentialStore)
    monkeypatch.setenv("JARVIS_TEXT_ENGINE", "ollama")
    cfg = JarvisConfig(data_dir=tmp_path / "data", output_dir=tmp_path / "out", runtime_root=tmp_path,
                       control_token="fixture", ollama_base_url="http://127.0.0.1:11435")
    app = create_app(cfg, start_services=False)
    runtime = app.state.jarvis
    local = local_spy(runtime.ollama, monkeypatch)
    monkeypatch.setattr(runtime, "_chat_job_inner", lambda job: {"answer": runtime.ollama.chat("작업 지휘")})
    path = "/v1/settings/model-api"
    hdr = {"X-Jarvis-Token": "fixture"}
    with fake_api([(200, completion()), (402, {})]) as (url, calls):
        with TestClient(app, client=("127.0.0.1", 50000)) as client:
            assert client.get(path).status_code == 401
            assert client.post(path + "/test", json={"key": KEY}).status_code == 401
            assert client.get(path, headers=hdr).json()["enabled"] is False
            body = {"enabled": True, "custom": True, "endpoint": url, "model": "fixture/model",
                    "key": KEY, "consent": True, "version": byok.CONSENT_VERSION}
            refused = client.put(path, json={**body, "consent": False}, headers=hdr)
            assert refused.status_code == 400 and KEY not in refused.text and not calls
            assert client.put(path, json=body, headers=hdr).json()["enabled"] is True
            assert client.get(path, headers=hdr).json()["selection"]["model"] == "fixture/model"
            job = {"id": "fixture", "payload": {"prompt": "일을 해줘"}}
            assert runtime._chat_job(job)["answer"] == "응답"
            assert runtime._chat_job(job)["answer"] == "로컬 응답"
            assert runtime.ollama.chat("작업 밖") == "로컬 응답"
            assert client.put(path, json={"enabled": False}, headers=hdr).json()["enabled"] is False
        assert len(calls) == 2 and len(local) == 2


def test_anthropic_endpoint_omits_temperature(pair, monkeypatch):
    # Claude API 호환 길은 Claude 4.7 이후 모델에 temperature 를 1 아래로 주면 400 이라 빼고 보낸다.
    from alture_jarvis.byok import Selection, _selection, chat

    assert _selection({"custom": True, "endpoint": "https://api.anthropic.com/v1",
                       "model": "claude-haiku-5-5"}).anthropic is True
    assert _selection({"model": "qwen/qwen4-35b-a3b"}).anthropic is False
    cloud, _, _ = pair
    for anthropic in (False, True):
        monkeypatch.setattr(Selection, "anthropic", property(lambda self, on=anthropic: on))
        with fake_api([(200, completion())]) as (url, calls):
            enable(cloud, url)
            with cloud.job("temperature", lambda reason: None):
                chat([{"role": "user", "content": "안녕"}], role="chat", tools=None, temperature=0.1)
            assert ("temperature" in calls[0][2]) is (not anthropic)