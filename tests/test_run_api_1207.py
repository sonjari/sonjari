"""답 속 「▶ 실행」 문 (12-07) — 확인표 · 등급 · 도구 목록 부재.

파괴적인 명령은 **돌리지 않는다**. 등급 시험은 `prepare` 까지만 보고, 실제 실행은 `Get-Date` · `echo` 같은 보기만 하는 명령이나 가짜 `run_shell` 로 한다.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from alture_jarvis import run_api
from alture_jarvis.api import create_app
from alture_jarvis.code_consent import identity
from alture_jarvis.config import JarvisConfig
from alture_jarvis.models import JobStatus

H = {"X-Jarvis-Token": "t"}
LOCAL = ("127.0.0.1", 50000)
SHELL = "powershell" if os.name == "nt" else "sh"
SRC = Path(__file__).resolve().parents[1] / "src" / "alture_jarvis"


@pytest.fixture()
def app_and_client(tmp_path):
    cfg = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                       documents_dir=tmp_path / "docs", control_token="t")
    app = create_app(cfg, start_services=False)
    return app, TestClient(app, client=LOCAL)


@pytest.fixture()
def client(app_and_client):
    return app_and_client[1]


@pytest.fixture()
def spy(app_and_client, monkeypatch):
    """`run_shell` 을 가짜로 — 무엇이 돌려지는지 기록하고 실제로는 아무것도 안 돌린다."""
    runtime = app_and_client[0].state.jarvis
    calls: list[dict] = []

    def fake(arguments):
        calls.append(dict(arguments))
        return {"stdout": "ok\n", "stderr": "", "exit_code": 0, "verified": True, "timed_out": False, "took_ms": 3}

    monkeypatch.setattr(runtime.local_computer, "run_shell", fake)
    return calls


def prep(client, command="Get-Date", shell=SHELL):
    return client.post("/v1/run/prepare", headers=H, json={"command": command, "shell": shell})


def run(client, ticket, **extra):
    return client.post("/v1/run/execute", headers=H, json={"ticket": ticket, **extra})


# ── 문이 토큰 · 이 기기 안으로 막힌다 ───────────────────────────────────────────────────────────────
def test_doors_need_token_and_loopback(app_and_client):
    app, client = app_and_client
    for path in ("/v1/run/prepare", "/v1/run/execute", "/v1/settings-page"):
        assert client.post(path, json={}).status_code == 401           # 토큰 없음
    # 테일넷(다른 내 기기)은 앱 전체 가드는 지나가지만 이 문은 이 기기 안에서만 받는다.
    tail = TestClient(app, client=("100.64.1.2", 5000))
    for path, body in (("/v1/run/prepare", {"command": "Get-Date", "shell": SHELL}), ("/v1/run/execute", {"ticket": "x"}),
                       ("/v1/settings-page", {"name": "ms-settings:display"})):
        r = tail.post(path, headers=H, json=body)
        assert r.status_code == 403 and r.json()["detail"] == "loopback_only", path
    assert tail.get("/v1/settings-pages", headers=H).json()["detail"] == "loopback_only"


# ── prepare ─────────────────────────────────────────────────────────────────────────────────────────
def test_prepare_returns_ticket_bound_to_command(client):
    r = prep(client, "Get-Date")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["category"] == "read" and body["risk"] == "L1" and body["high"] is False
    assert body["command"] == "Get-Date" and body["expires_in_sec"] == 60
    assert body["command_sha256"] == run_api.command_hash("Get-Date", SHELL)
    assert len(body["ticket"]) >= 32


def test_risk_comes_from_shell_risk_not_a_second_classifier(app_and_client, monkeypatch):
    """`_shell_risk` 가 정한 등급이 표에 그대로 나온다 — 가짜로 L2 를 돌려주면 보기만 하는 명령도 「설정 바꿈」."""
    app, client = app_and_client
    local = app.state.jarvis.local_computer
    assert prep(client, "Get-Date").json()["category"] == "read"
    seen: list[str] = []

    def fake(arguments):
        seen.append(arguments["command"])
        return run_api.RiskLevel.L2

    monkeypatch.setattr(local, "_shell_risk", fake)
    body = prep(client, "Get-Date").json()
    assert seen == ["Get-Date"] and body["category"] == "change" and body["risk"] == "L2"


def test_change_and_destructive_categories(client):
    assert prep(client, "powercfg /change monitor-timeout-ac 30").json()["category"] == "change"
    # 지우는 명령은 prepare 까지만 — 돌리지 않는다.
    high = prep(client, r"Remove-Item C:\Users\me\Downloads\setup.exe").json()
    assert high["category"] == "high" and high["high"] is True


def test_autorun_setting_cannot_make_a_mutating_command_look_read_only(app_and_client):
    """셸 자동 실행을 켜면 `_shell_risk` 가 L1 을 돌려준다(모델 승인 생략). 사람 화면의 표까지 「읽기만」이 되면 안 된다."""
    app, client = app_and_client
    app.state.jarvis.local_computer.config.shell_autorun_enabled = True
    try:
        assert prep(client, "powercfg /change monitor-timeout-ac 30").json()["category"] == "change"
        assert prep(client, r"Remove-Item C:\x\y.txt").json()["category"] == "high"
    finally:
        app.state.jarvis.local_computer.config.shell_autorun_enabled = False


def test_code_runner_is_not_labelled_read_only(client):
    """`python x.py` 는 이름만으로 「보기만」 목록에 있지만 자기 코드를 돈다 — 화면에서는 읽기만이 아니다."""
    assert prep(client, "python build.py").json()["category"] == "change"
    assert prep(client, "git status").json()["category"] == "read"


def test_prepare_refuses_what_run_shell_would_refuse(client):
    assert prep(client, "Set-MpPreference -DisableRealtimeMonitoring $true").status_code == 403   # 보안 설정
    assert prep(client, r"Get-ChildItem C:\Windows\System32").status_code == 403                   # 시스템 폴더


@pytest.mark.parametrize("command", ["Get-Date\u202e", "Get-Date\u200b; Remove-Item x", "Get-Date\x00", "a" * 2001, "  ", ""])
def test_prepare_refuses_hidden_characters_empty_and_long(client, command):
    assert prep(client, command).status_code == 400


def test_prepare_shell_must_match_this_pc(client):
    assert prep(client, "Get-Date", "cmd").status_code == 409                      # cmd 는 어디서도 안 돌린다
    other = "bash" if os.name == "nt" else "powershell"
    assert prep(client, "echo hi", other).status_code == 409
    assert prep(client, "echo hi", "ruby").status_code == 400


# ── execute: 확인표 ────────────────────────────────────────────────────────────────────────────────
def test_execute_runs_the_remembered_command_once(client, spy):
    ticket = prep(client, "Get-Date").json()["ticket"]
    r = run(client, ticket)
    assert r.status_code == 200 and r.json() == {"ok": True, "exit_code": 0, "timed_out": False, "output": "ok\n", "took_ms": 3, "secrets_hidden": 0}
    assert [c["command"] for c in spy] == ["Get-Date"]
    assert spy[0]["__job_id"] == run_api.RUN_JOB_ID and spy[0]["timeout_sec"] == 120
    again = run(client, ticket)                                                     # 재사용
    assert again.status_code == 409 and again.json()["detail"] == "ticket_used"
    assert len(spy) == 1


@pytest.mark.parametrize("shell", ["auto", SHELL])
def test_http_server_command_returns_a_loopback_preview_without_running_shell(app_and_client, spy, shell):
    from urllib.request import urlopen

    app, client = app_and_client
    local = app.state.jarvis.local_computer
    workspace = local.job_workspace(run_api.RUN_JOB_ID, create=True)
    (workspace / "index.html").write_text("preview content", encoding="utf-8")
    command = "python -m http.server 0"
    prepared = prep(client, command, shell)
    assert prepared.status_code == 200, prepared.text
    try:
        response = run(client, prepared.json()["ticket"], command=command)
        assert response.status_code == 200, response.text
        started = response.json()
        assert started["ok"] and started["exit_code"] is None
        assert started["preview_url"].startswith("http://127.0.0.1:")
        with urlopen(started["preview_url"], timeout=2) as page:
            assert page.read() == b"preview content"
        assert spy == []
    finally:
        local.stop_serving()


def test_http_preview_from_a_delegated_answer_uses_the_saved_workspace(app_and_client, tmp_path, spy):
    from urllib.request import urlopen

    app, client = app_and_client
    runtime = app.state.jarvis
    job = runtime.store.create_job("agent", "preview", {"origin": "mcp"})
    workspace = tmp_path / "delegated" / "project"
    workspace.mkdir(parents=True)
    (workspace / "index.html").write_text("delegated page", encoding="utf-8")
    runtime.store.save_delegated_workspace(job["id"], {
        "scope": {"workspace": str(workspace)}, "workspace_id": identity(workspace),
    })
    runtime.store.set_status(job["id"], JobStatus.COMPLETED)
    command = "python -m http.server 0"
    prepared = client.post("/v1/run/prepare", headers=H, json={
        "command": command, "shell": SHELL, "job_id": job["id"],
    }).json()
    try:
        response = run(client, prepared["ticket"], job_id="different-job")
        assert response.status_code == 200, response.text
        with urlopen(response.json()["preview_url"], timeout=2) as page:
            assert page.read() == b"delegated page"
        assert spy == []
    finally:
        runtime.local_computer.stop_serving()


def test_execute_without_or_with_unknown_ticket(client, spy):
    assert run(client, "").json()["detail"] == "ticket_unknown"
    assert run(client, "x" * 43).json()["detail"] == "ticket_unknown"
    assert spy == []


def test_execute_expired_ticket(client, spy, monkeypatch):
    ticket = prep(client, "Get-Date").json()["ticket"]
    clock = [run_api._now() + 61]
    monkeypatch.setattr(run_api, "_now", lambda: clock[0])
    r = run(client, ticket)
    assert r.status_code == 409 and r.json()["detail"] == "ticket_expired"
    assert spy == []


def test_execute_just_before_expiry_still_works(client, spy, monkeypatch):
    ticket = prep(client, "Get-Date").json()["ticket"]
    base = run_api._now()
    monkeypatch.setattr(run_api, "_now", lambda: base + 59)
    assert run(client, ticket).status_code == 200


def test_execute_with_swapped_command_is_refused_and_burns_the_ticket(client, spy):
    ticket = prep(client, "Get-Date").json()["ticket"]
    r = run(client, ticket, command="Remove-Item C:\\x")
    assert r.status_code == 409 and r.json()["detail"] == "command_changed"
    assert spy == []
    assert run(client, ticket).json()["detail"] == "ticket_used"                    # 태웠다 — 같은 표로 다시 못 한다


def test_execute_with_same_command_echoed_is_fine(client, spy):
    ticket = prep(client, "Get-Date").json()["ticket"]
    assert run(client, ticket, command="Get-Date").status_code == 200


def test_ticket_store_tamper_is_caught(app_and_client, spy):
    """장부 속 명령이 발급 때와 달라졌다면(메모리를 건드렸다면) 돌리지 않는다."""
    app, client = app_and_client
    body = prep(client, "Get-Date").json()
    app.state.run_tickets._rows[body["ticket"]]["command"] = "Remove-Item C:\\x"
    assert run(client, body["ticket"]).json()["detail"] == "command_changed"
    assert spy == []


def test_ticket_is_not_valid_for_another_prepare(client, spy):
    a = prep(client, "Get-Date").json()["ticket"]
    prep(client, "echo hi")
    assert run(client, a).status_code == 200 and spy[-1]["command"] == "Get-Date"   # 각자 자기 명령


# ── 고위험 ──────────────────────────────────────────────────────────────────────────────────────────
def test_high_risk_requires_confirmed_high(client, spy):
    ticket = prep(client, r"Remove-Item C:\Users\me\x.txt").json()["ticket"]
    for bad in ({}, {"confirmed_high": False}, {"confirmed_high": "true"}, {"confirmed_high": 1}):
        r = run(client, ticket, **bad)
        assert r.status_code == 403 and r.json()["detail"] == "high_risk_confirmation_required"
    assert spy == []
    ok = run(client, ticket, confirmed_high=True)                                   # 확인표는 살아 있었다
    assert ok.status_code == 200 and len(spy) == 1


def test_confirmed_high_is_not_needed_for_read_only(client, spy):
    assert run(client, prep(client, "Get-Date").json()["ticket"]).status_code == 200


def test_run_shell_refusal_is_returned_not_swallowed(app_and_client, monkeypatch):
    app, client = app_and_client
    ticket = prep(client, "Get-Date").json()["ticket"]

    def refuse(arguments):
        raise PermissionError("own_install_blocked: x")

    monkeypatch.setattr(app.state.jarvis.local_computer, "run_shell", refuse)
    r = run(client, ticket)
    assert r.status_code == 403 and "own_install_blocked" in r.json()["detail"]


def test_real_harmless_command_end_to_end(client):
    """가짜 없이 `echo` 한 줄을 실제로 돌린다(보기만 하는 명령)."""
    ticket = prep(client, "echo run_api_1207_ok").json()["ticket"]
    r = run(client, ticket)
    assert r.status_code == 200, r.text
    assert "run_api_1207_ok" in r.json()["output"] and r.json()["exit_code"] == 0 and r.json()["ok"] is True


def test_ticket_book_does_not_grow_without_bound():
    book = run_api.RunTickets()
    for i in range(200):
        book.issue(f"echo {i}", SHELL, {"high": False})
    assert len(book._rows) <= run_api._MAX_TICKETS


# ── 설정 열기 ───────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(os.name != "nt", reason="ms-settings 는 윈도우만")
def test_settings_page_only_known_names(client, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(run_api.os, "startfile", lambda p: opened.append(p), raising=False)
    for bad in ("ms-settings:../../x", "ms-settings:privacy-webcam", "ms-settings:powersleep?x=1", "calc.exe",
                "https://evil.example", "file:///c:/x", "javascript:1", ""):
        r = client.post("/v1/settings-page", headers=H, json={"name": bad})
        assert r.status_code == 400 and r.json()["detail"] == "settings_page_not_allowed", bad
    assert opened == []
    for good in ("ms-settings:powersleep", "ms-settings:display", "전원 및 절전 설정"):
        assert client.post("/v1/settings-page", headers=H, json={"name": good}).json()["ok"] is True
    assert opened == ["ms-settings:powersleep", "ms-settings:display", "ms-settings:powersleep"]


def test_settings_pages_list_matches_settings_page(client):
    pages = client.get("/v1/settings-pages", headers=H).json()["pages"]
    assert "ms-settings:powersleep" in pages and "ms-settings:" not in pages
    from alture_jarvis.local_computer import settings_page
    assert all(settings_page(p) == p for p in pages)


# ── 사람 화면 전용: 어떤 도구 목록에도 없다 ──────────────────────────────────────────────────────────
FORBIDDEN = re.compile(r"run[_/.-]?(prepare|execute|ticket)|settings[_-]page|human[_-]run", re.IGNORECASE)


def test_run_doors_absent_from_every_model_facing_tool_list(app_and_client):
    from alture_jarvis.mcp_server import DELEGATION_TOOLS  # noqa: F401  (이름만 확인)
    app, _ = app_and_client
    runtime = app.state.jarvis
    names: list[str] = []
    blob: list[str] = []
    for tool in runtime.gateway.list_tools():
        names.append(str(tool.get("name")))
        blob.append(str(tool))
    from alture_jarvis import mcp_server
    for attr in ("DELEGATION_TOOLS",):
        for tool in getattr(mcp_server, attr, []):
            names.append(str(tool.get("name")))
            blob.append(str(tool))
    assert len(names) > 20, "도구 목록을 못 읽었다"
    assert not [n for n in names if FORBIDDEN.search(n)]
    assert not [b for b in blob if "/v1/run/" in b or "/v1/settings-page" in b]


def test_run_doors_are_referenced_only_by_run_api_and_its_mount():
    """모델이 부르는 쪽(도구 · 에이전트 · MCP) 소스에 이 문 주소가 한 줄도 없다."""
    hits = {p.name for p in SRC.rglob("*.py") if re.search(r"/v1/run/(prepare|execute)|/v1/settings-page", p.read_text(encoding="utf-8", errors="ignore"))}
    assert hits <= {"run_api.py"}, hits
