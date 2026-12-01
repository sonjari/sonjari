"""합성 호스트가 가이드에서 시작해 실제 HTTP 검사 결과로 같은 확장을 고친다."""
import asyncio
import hashlib
import importlib.machinery
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from alture_jarvis.mcp_server import JarvisMcpBridge, ToolFilter
from test_extension_preview import EXAMPLES, MANIFEST, write_manifest
from test_extension_previews_api_1201 import _client


@pytest.fixture
def host(tmp_path, monkeypatch):
    client, docs = _client(tmp_path, monkeypatch)
    calls = []

    def request(req):
        calls.append(req.url.path)
        assert req.method == "GET" and req.url.path == "/v1/extensions/preview"
        reply = client.get(req.url.raw_path.decode(), headers=dict(req.headers))
        return httpx.Response(reply.status_code, content=reply.content)

    bridge = JarvisMcpBridge(token="t", client=httpx.AsyncClient(transport=httpx.MockTransport(request)))

    def guide(query):
        return asyncio.run(bridge.call("sonjari_guide", {"query": query}))

    yield guide, docs, bridge, calls
    asyncio.run(bridge.aclose())
    client.close()


def copy_example(root):
    shutil.copytree(EXAMPLES / "python-text-count" / "1.0.0", root)
    manifest = json.loads((root / MANIFEST).read_bytes())
    manifest.update(id=root.parent.name, version=root.name, summary="완료")
    write_manifest(root, manifest)
    return manifest


def test_author_loop(host, monkeypatch):
    from alture_jarvis import ui_i18n
    from alture_jarvis.mcp_hub import McpHub

    guide, docs, bridge, calls = host
    root = docs / "extensions" / "local-counter" / "1.0.0"

    def forbidden(*args, **kwargs):
        pytest.fail("확장 실행·import·목록 조회가 발생했다")

    original = importlib.machinery.SourceFileLoader.exec_module

    def host_only(loader, module):
        if Path(loader.path).is_relative_to(root):
            forbidden()
        return original(loader, module)

    monkeypatch.setattr(importlib.machinery.SourceFileLoader, "exec_module", host_only)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(bridge, "list_tools", forbidden)
    for method in ("add_server", "refresh_tools", "_with_session", "call"):
        monkeypatch.setattr(McpHub, method, forbidden)
    monkeypatch.setattr(ui_i18n, "lang", lambda: "en")
    bridge.lang = "en"
    card, failed = guide("손자리 확장 만들기")
    assert not failed and "examples/extensions" in card and MANIFEST in card
    assert not calls and "\nid: game/" not in card
    target = "local-counter/1.0.0"

    def read(command):
        text, failed = guide(command + " " + target)
        assert not failed, text
        return json.loads(text)

    assert Path(read("확장 검사")["folder"]) == root
    copy_example(root)
    manifest = json.loads(card.split("```json\n", 1)[1].split("```", 1)[0])
    manifest["summary"] = "완료"
    write_manifest(root, manifest)
    draft = read("확장 잠금")["manifest"]
    assert json.loads((root / MANIFEST).read_bytes()) == manifest
    assert draft["summary"] == manifest["summary"]
    write_manifest(root, draft)
    (root / "server.py").write_bytes(b"raise AssertionError('entry ran')\n")
    blocked = read("확장 검사")
    assert blocked["status"] == "blocked" and "지문" in str(blocked["errors"])
    write_manifest(root, read("확장 잠금")["manifest"])
    report = read("확장 검사")
    assert report["status"] == "preview" and report["execution"] == "not_run"
    assert report["effective_permissions"] == [] and not report["can_allow"]
    assert report["author_quotes"]["summary"] == manifest["summary"]
    assert manifest["summary"] not in str(report["permission_lines"])
    assert set(calls) == {"/v1/extensions/preview"}


@pytest.mark.parametrize("fault,reason", [
    ("license", "GPL-3.0"), ("path", "상대경로"), ("digest", "지문"), ("game", "예약"),
])
def test_one_target_gives_reason(host, fault, reason):
    guide, docs, _, _ = host
    # 목록의 앞 20개 ID 밖에 둔다.
    root = docs / "extensions" / ("game" if fault == "game" else "local-counter") / "1.0.0"
    m = copy_example(root)
    for index in range(21):
        (root.parents[1] / f"a{index}").mkdir()
    if fault == "license":
        data = b"# SPDX-License-Identifier: GPL-3.0-only\n"
        (root / "server.py").write_bytes(data)
        m["files"]["server.py"]["sha256"] = hashlib.sha256(data).hexdigest()
    if fault == "path":
        m["permissions"]["read"] = ["../outside"]
    if fault == "digest":
        (root / "SKILL.md").write_bytes(b"changed")
    write_manifest(root, m)
    text, failed = guide(f"확장 검사 {m['id']}/{m['version']}")
    assert not failed
    report = json.loads(text)
    assert report["status"] == "blocked" and reason in str(report["errors"])
    assert report["execution"] == "not_run"


def test_target_is_validated_before_inspection(tmp_path, monkeypatch):
    from alture_jarvis import extension_check
    client, _ = _client(tmp_path, monkeypatch)
    monkeypatch.setattr(extension_check, "inspect_extension", lambda *_: pytest.fail("잘못된 경로 검사"))
    for identifier, version in (("../escape", "1.0.0"), ("ok", "../1"), ("CON", "1.0.0"),
                                ("nul", "1.0.0"), ("C:\\outside", "1.0.0"), ("ok", "/outside")):
        reply = client.get("/v1/extensions/preview", params={"extension_id": identifier, "version": version},
                           headers={"X-Jarvis-Token": "t"})
        assert reply.status_code in (400, 422)
    assert client.get("/v1/extensions/preview", params={"extension_id": "ok", "version": "1.0.0"}).status_code == 401


@pytest.mark.parametrize("policy", ["remote", "filter"])
def test_closed_connection_cannot_read(host, policy):
    guide, _, bridge, calls = host
    if policy == "remote":
        bridge.via = "remote"
    else:
        bridge.filter = ToolFilter(exclude=["sonjari_guide"])
    for command in ("확장 검사", "확장 잠금"):
        _, failed = guide(command + " local-counter/1.0.0")
        assert failed and not calls


def test_lock_draft_preserves_license_and_refuses_undeclared_file(tmp_path):
    from alture_jarvis.extension_check import draft_manifest
    root = tmp_path / "local-counter" / "1.0.0"
    m = copy_example(root)
    m["files"]["server.py"] = {"license": "MIT OR GPL-3.0-only",
                               "license_choice": {"selected": "MIT", "notice": "LICENSE"}}
    write_manifest(root, m)
    before = (root / MANIFEST).read_bytes()
    draft = draft_manifest(root)
    assert (root / MANIFEST).read_bytes() == before
    pin = draft["files"]["server.py"]
    assert len(pin.pop("sha256")) == 64 and pin == m["files"]["server.py"]
    (root / "another.py").write_bytes(b"")
    with pytest.raises(ValueError, match="잠금"):
        draft_manifest(root)
