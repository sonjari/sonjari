"""맡긴 바깥 AI 가 손자리의 생각 모델 자리를 고른다 — `sonjari_task` 의 `model`(local | free) (12-07 대표).

붙드는 것:
- MCP 문: 정확히 "local" · "free" 만 싣는다 · 그 밖의 값은 버린다 · 코드 일(repo · check)은 free 를 청해도 local
- HTTP 문(`/v1/chat`): 같은 값만 잡 기록에 남는다 · 코드 일은 local 로 눌린다
- `Byok.job(place=)`: local 은 설정이 켜져 있어도 API 를 안 부른다 · free 는 켜 둔 무료 모델일 때만 API ·
  안 켜졌거나 유료 모델이면 로컬 + `free_not_enabled` 알림 · place 없음은 지금 그대로
- 런타임 → 결과 → `summarize_job`: 실제로 일한 자리(`model_place_used` · `model_place_note`)가 호스트에 보인다
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from alture_jarvis import byok
from alture_jarvis.api import ChatRequest, create_app
from alture_jarvis.byok import CONSENT_VERSION, Byok
from alture_jarvis.config import JarvisConfig
from alture_jarvis.delegation import _EN_DESCRIPTIONS, TASK_TOOL, summarize_job
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.mcp_server import JarvisMcpBridge
from alture_jarvis.messaging.credentials import MemoryCredentialStore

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


def turn_on(cloud, model):
    extra = {"free_consent": True} if model == FREE else {"key": KEY}
    cloud.configure(dict(enabled=True, consent=True, version=CONSENT_VERSION, model=model, **extra))


def ask():
    return byok.chat(MESSAGES, tools=None, role="chat", temperature=0)


# ── MCP 문 ─────────────────────────────────────────────────────────────────────

class _Client:
    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []

    async def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> Any:  # noqa: A002
        self.posts.append(json)

        class _R:
            status_code = 200

            @staticmethod
            def json() -> dict[str, Any]:
                return {"id": "j1"}

        return _R()

    async def aclose(self) -> None:
        return None


def posted(**args: Any) -> dict[str, Any]:
    client = _Client()
    text, failed = asyncio.run(JarvisMcpBridge(token="t", client=client).call("sonjari_task", {"task": "공개 웹 조사", **args}))
    assert not failed, text
    return client.posts[0]


@pytest.mark.parametrize("value", ["free", "local"])
def test_mcp_sends_the_exact_place(value):
    assert posted(model=value)["model_place"] == value


@pytest.mark.parametrize("value", ["FREE", " free", "cloud", "", None, True, ["free"], {"a": 1}, 1])
def test_mcp_ignores_anything_else(value):
    assert "model_place" not in posted(model=value)


def test_mcp_without_the_argument_sends_nothing():
    assert "model_place" not in posted()


@pytest.mark.parametrize("args", [{"repo": "C:/x"}, {"check": "pytest"}, {"repo": "C:/x", "check": "pytest"}])
def test_branch_code_jobs_keep_the_hosts_choice(args):
    # 12-07 대표 「코딩도 브랜치에서는 할 수 있게」: repo 일은 새 브랜치에서 고친다 — 맡긴 AI 가 고른 free 를 누르지 않는다.
    assert posted(model="free", **args)["model_place"] == "free"
    assert posted(model="local", **args)["model_place"] == "local"


def test_task_tool_lists_the_argument_in_both_languages():
    spec = TASK_TOOL["parameters"]["properties"]["model"]
    assert spec["enum"] == ["local", "free"] and "model" not in TASK_TOOL["parameters"]["required"]
    assert "local" in spec["description"] and "새 브랜치" in spec["description"]
    assert "new branch" in _EN_DESCRIPTIONS[TASK_TOOL["name"]]["model"]


# ── HTTP 문 ────────────────────────────────────────────────────────────────────

def _app(tmp_path: Path):
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="test-token", camera_enabled=False, vision_enabled=False,
                          voice_enabled=False, tts_enabled=False)
    return create_app(config, start_services=False)


def test_chat_door_keeps_only_valid_places(tmp_path):
    assert ChatRequest(prompt="x").model_dump()["model_place"] == ""
    app = _app(tmp_path)
    runtime = app.state.jarvis
    headers = {"X-JARVIS-TOKEN": "test-token"}
    with TestClient(app) as client:
        def stored(**body):
            made = client.post("/v1/chat", headers=headers, json={"prompt": "날씨", **body})
            assert made.status_code == 200, made.text
            return runtime.store.get_job(made.json()["id"])["payload"]["model_place"]

        assert stored(model_place="free") == "free"
        assert stored(model_place="local") == "local"
        assert stored(model_place="cloud") == ""
        assert stored() == ""


def test_chat_door_presses_code_jobs_to_local(tmp_path, monkeypatch):
    app = _app(tmp_path)
    runtime = app.state.jarvis
    from alture_jarvis import code_consent, delegated_branch

    monkeypatch.setattr(code_consent, "validate", lambda *a, **k: (tmp_path, None))
    monkeypatch.setattr(delegated_branch, "source_root", lambda folder: folder)
    with TestClient(app) as client:
        made = client.post("/v1/chat", headers={"X-JARVIS-TOKEN": "test-token"}, json={
            "prompt": "고쳐", "origin": "mcp", "delegated_repo": str(tmp_path), "delegated_check": "pytest",
            "model_place": "free"})
        assert made.status_code == 200, made.text
        assert runtime.store.get_job(made.json()["id"])["payload"]["model_place"] == "local"


# ── Byok.job ───────────────────────────────────────────────────────────────────

def test_local_never_calls_the_api_even_when_enabled(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    turn_on(cloud, FREE)
    notes: list[str] = []
    with cloud.job("j", notes.append, "local") as report:
        assert ask() is None
    assert seen == [] and notes == [] and report["used"] == "local"


def test_free_uses_the_api_only_when_a_free_model_is_on(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    turn_on(cloud, FREE)
    notes: list[str] = []
    with cloud.job("j", notes.append, "free") as report:
        answer = ask()
    assert answer["content"] == "OK" and len(seen) == 1 and notes == []
    assert report["used"] == "free" and "note" not in report


@pytest.mark.parametrize("setup", ["off", "paid", "never_configured", "no_free_consent"])
def test_free_falls_back_to_local_and_says_why(tmp_path, setup):
    seen: list = []
    cloud = make(tmp_path, seen)
    if setup == "paid":
        turn_on(cloud, PAID)
    elif setup == "off":
        turn_on(cloud, FREE)
        cloud.configure({"enabled": False})
    elif setup == "no_free_consent":
        # 무료 모델을 골랐다고 적혀 있어도 무료 동의 기록이 없으면 켜진 것이 아니다 — 호스트가 동의를 대신하지 않는다.
        cloud.path.write_text(json.dumps({"enabled": True, "consent_version": CONSENT_VERSION, "consented_at": 1.0,
                                          "endpoint": byok.KILO, "model": FREE, "custom": False}), encoding="utf8")
    before = cloud.path.read_text(encoding="utf8") if cloud.path.exists() else None
    notes: list[str] = []
    with cloud.job("j", notes.append, "free") as report:
        assert ask() is None
    assert seen == [] and notes == ["free_not_enabled"]
    assert report == {"requested": "free", "used": "local", "note": "free_not_enabled"}
    # 호스트가 설정 · 동의를 건드리지 않았다.
    assert (cloud.path.read_text(encoding="utf8") if cloud.path.exists() else None) == before


def test_unset_place_is_unchanged(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    notes: list[str] = []
    with cloud.job("j", notes.append) as report:           # 꺼져 있으면 로컬
        assert ask() is None
    assert seen == [] and notes == [] and report == {}
    turn_on(cloud, PAID)
    with cloud.job("j", notes.append, "") as report:        # 켜져 있으면 API(유료도) — 지금 그대로
        assert ask()["content"] == "OK"
    assert len(seen) == 1 and report == {}
    with cloud.job("j", notes.append, "Free") as report:    # 모르는 값은 「없음」과 같다
        assert ask()["content"] == "OK"
    assert len(seen) == 2 and report == {}


def test_free_that_fails_midway_reports_the_reason(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen, status=429)
    turn_on(cloud, FREE)
    notes: list[str] = []
    with cloud.job("j", notes.append, "free") as report:
        assert ask() is None
    assert notes == ["rate_limited"] and report["used"] == "local" and report["note"] == "rate_limited"


def test_free_that_succeeds_then_fails_is_reported_as_mixed(tmp_path):
    seen: list = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply()) if len(seen) == 1 else httpx.Response(429, json={"error": {"code": 429}})

    cloud = Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(handler))
    turn_on(cloud, FREE)
    with cloud.job("j", lambda reason: None, "free") as report:
        assert ask()["content"] == "OK"
        assert ask() is None
    assert report["used"] == "mixed" and report["note"] == "rate_limited"


# ── 런타임 → 결과 → 호스트 요약 ──────────────────────────────────────────────────

def _runtime(tmp_path, cloud):
    runtime = _app(tmp_path).state.jarvis
    runtime.byok = cloud
    runtime._chat_job_inner = lambda job: {"answer": "x", "asked": ask()}
    return runtime


def test_runtime_passes_the_place_and_records_where_it_ran(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    turn_on(cloud, FREE)
    runtime = _runtime(tmp_path, cloud)
    free = runtime._chat_job({"id": "a", "payload": {"prompt": "x", "model_place": "free"}})
    assert free["model_place_used"] == "free" and free["asked"]["content"] == "OK" and len(seen) == 1
    local = runtime._chat_job({"id": "b", "payload": {"prompt": "x", "model_place": "local"}})
    assert local["model_place_used"] == "local" and local["asked"] is None and len(seen) == 1
    plain = runtime._chat_job({"id": "c", "payload": {"prompt": "x"}})
    assert "model_place_used" not in plain and plain["asked"]["content"] == "OK" and len(seen) == 2


# (delegated_repo 는 진짜 가지 준비 길을 타서 여기선 못 돌린다 — api · mcp 시험이 맡는다)
@pytest.mark.parametrize("extra", [{"workspace_mode": "code"}, {"code_workspace": "C:/x"}])
def test_runtime_never_sends_private_code_work_to_the_free_cloud(tmp_path, extra):
    seen: list = []
    cloud = make(tmp_path, seen)
    turn_on(cloud, FREE)
    runtime = _runtime(tmp_path, cloud)
    runtime.ollama.pin_role = lambda role: __import__("contextlib").nullcontext()
    done = runtime._chat_job({"id": "a", "payload": {"prompt": "x", "model_place": "free", **extra}})
    assert seen == [] and done["model_place_used"] == "local"


def test_runtime_reports_the_fallback_note(tmp_path):
    seen: list = []
    cloud = make(tmp_path, seen)
    runtime = _runtime(tmp_path, cloud)
    events: list = []
    runtime.events.publish = lambda name, data=None: events.append((name, data))
    done = runtime._chat_job({"id": "a", "payload": {"prompt": "x", "model_place": "free"}})
    assert done["model_place_used"] == "local" and done["model_place_note"] == "free_not_enabled" and seen == []
    assert ("byok_notice", {"job_id": "a", "reason": "free_not_enabled"}) in events


def test_model_override_keeps_precedence(tmp_path):
    cloud = make(tmp_path, [])
    runtime = _runtime(tmp_path, cloud)
    done = runtime._chat_job({"id": "a", "payload": {"prompt": "x", "model_place": "free", "model_override": "qwen3.5:4b"}})
    assert "model_place_used" not in done


def _finished(**extra):
    return {"id": "j", "status": "completed", "payload": {}, "result": {"answer": "끝", "agent_trace": {}, **extra}}


def test_host_summary_shows_where_it_ran():
    summary = summarize_job(_finished(model_place_used="local", model_place_note="free_not_enabled"))
    assert summary["model_place_used"] == "local" and summary["model_place_note"] == "free_not_enabled"
    summary = summarize_job(_finished(model_place_used="free"))
    assert summary["model_place_used"] == "free" and "model_place_note" not in summary
    assert summarize_job(_finished(model_place_used="mixed", model_place_note="rate_limited"))["model_place_used"] == "mixed"
    summary = summarize_job(_finished(model_place_used="elsewhere"))
    assert "model_place_used" not in summary and "model_place_used" not in summarize_job(_finished())
