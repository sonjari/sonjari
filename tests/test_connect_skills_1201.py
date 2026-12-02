import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from alture_jarvis.guide_skill import render_skill
from test_connect2 import setup_profile, target_for

ROOT = Path(__file__).resolve().parents[1]
FOREIGN = b"\xef\xbb\xbf# notes\r\n\r\nunchanged  "


@pytest.mark.parametrize("client", ["hermes", "antigravity", "gemini", "codex", "claude_code"])
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_host_skill_uses_current_tool_list(client, lang):
    labels = {"hermes": "Hermes", "antigravity": "Antigravity", "gemini": "Gemini CLI",
              "codex": "Codex", "claude_code": "Claude Code"}
    def guide(name):
        return render_skill([{"name": name, "description": "fixture"}], lang, agent=client)
    old, new = guide("fixture_old"), guide("fixture_new")
    assert "fixture_new" in new and "fixture_old" not in new and "fixture_old" in old
    assert labels[client] in new
    for other, label in labels.items():
        if other != client:
            assert label not in new
    if client != "claude_code":
        assert not re.search("Claude|클로드", new, re.I)
    assert "unsupported_numbers" in new


@pytest.mark.parametrize("client", ["hermes", "antigravity", "gemini", "codex"])
def test_receipt_installs_and_removes_guides(tmp_path, monkeypatch, client):
    manager, config = setup_profile(tmp_path, monkeypatch, client)
    svc = manager.service
    config.write_bytes(b"" if client in {"hermes", "codex"} else b"{}")
    root = config.parent / "skills"
    guide = root / "sonjari-guide/SKILL.md" if client != "codex" else config.parent / "sonjari-guide.md"
    note = (svc.home / ".codex/AGENTS.md" if client == "codex" else svc.home / ".gemini/GEMINI.md")
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_bytes(FOREIGN)
    target = target_for(manager, client)["profile_id"]
    svc.exported_tools = lambda: [{"name": "fixture_action"}]
    for _ in range(2):
        result = manager.connect(manager.preview(target)["plan_id"])
        assert result["ok"], result
        assert "fixture_action" in guide.read_text(encoding="utf-8-sig")
    data = note.read_bytes()
    if client != "hermes":
        assert data.count(b"<!-- sonjari-guide:start -->") == 1 and data.startswith(FOREIGN)
        assert "<!-- sonjari-guide:start -->" in data.decode("utf-8-sig").splitlines()
        assert b"unsupported_numbers" in data
    assert manager.disconnect(result["receipt_id"])["ok"]
    assert not guide.exists() and note.read_bytes() == FOREIGN


def test_shared_note_survives_either_order(tmp_path, monkeypatch):
    manager, path = setup_profile(tmp_path, monkeypatch, "antigravity")
    note = manager.service.home / ".gemini/GEMINI.md"
    note.write_bytes(FOREIGN)
    for first, second in [("gemini", "antigravity"), ("antigravity", "gemini")]:
        ids = []
        for client in (first, second):
            plan = manager.preview(target_for(manager, client)["profile_id"])
            ids.append(manager.connect(plan["plan_id"])["receipt_id"])
        assert note.read_bytes().count(b"<!-- sonjari-guide:start -->") == 1
        assert manager.disconnect(ids[0])["ok"] and b"unsupported_numbers" in note.read_bytes()
        assert manager.disconnect(ids[1])["ok"] and note.read_bytes() == FOREIGN


def test_foreign_skill_conflict_is_retryable(tmp_path, monkeypatch):
    manager, path = setup_profile(tmp_path, monkeypatch, "antigravity")
    skill = path.parent / "skills/sonjari-guide/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(FOREIGN)
    plan = manager.preview(target_for(manager, "antigravity")["profile_id"])
    result = manager.connect(plan["plan_id"])
    assert not result["ok"] and skill.read_bytes() == FOREIGN
    skill.unlink()
    assert manager.connect(plan["plan_id"])["ok"] and skill.is_file()


def test_public_packages_and_marketplace(tmp_path):
    dest = tmp_path / "public"
    subprocess.run([sys.executable, str(ROOT / "scripts/build_agent_plugins.py"), str(dest)], check=True)
    def read(path):
        return json.loads((dest / path).read_bytes())
    version = json.loads((ROOT / "ui/src-tauri/tauri.conf.json").read_bytes())["version"]
    for path in ("plugin/.claude-plugin/plugin.json", "codex/.codex-plugin/plugin.json",
                 "hermes/plugin.json", "antigravity/plugin.json"):
        assert read(path)["version"] == version, path
    mcp = read("hermes/mcp.json")
    assert set(mcp) == {"$schema", "mcpServers"} and mcp["$schema"].endswith("/1.0.0/mcp.schema.json")
    assert mcp["mcpServers"]["sonjari"] == {"type": "stdio", "command": "sonjari-mcp", "args": ["-m", "alture_jarvis.mcp_server"]}
    assert read("hermes/plugin.json")["extensions"]["com.nousresearch.hermes"]["servers"]["sonjari"]["trust"] == "untrusted"
    assert read("antigravity/mcp_config.json")["mcpServers"]["sonjari"]["command"] == "sonjari-mcp"
    # 헤르메스 목록 규칙 13: 꾸러미 README 에 위험 공개가 있어야 한다(12-02)
    hermes_readme = (dest / "hermes/README.md").read_text(encoding="utf-8")
    for line in ("hermes plugins install sonjari/sonjari#hermes", "background process", "JARVIS_MCP_MAX_RISK=L1",
                 "No usage telemetry", "Tavily, Exa or Brave"):
        assert line in hermes_readme, line
    assert b"unsupported_numbers" in (dest / "antigravity/rules/AGENTS.md").read_bytes()
    # 공개 저장소에는 packaging/public/ 이 없고 README 가 뿌리에 있다(내보내기가 틀을 뿌리로 옮김) — 두 곳 다에서 돈다(12-03).
    readmes = ROOT / "packaging/public" if (ROOT / "packaging/public/README.md").is_file() else ROOT
    for guide in (dest / "antigravity/README.md", readmes / "README.md", readmes / "README.ko.md"):
        body = guide.read_text(encoding="utf-8")
        assert re.findall(r"agy plugin install ([^\s`]+)", body) == [
            "https://github.com/sonjari/sonjari/tree/main/antigravity"]
        assert "sonjari-mcp" in body and "PATH" in body
    marketplace = read(".claude-plugin/marketplace.json")
    assert marketplace["name"] and marketplace["owner"]["name"]
    [entry] = marketplace["plugins"]
    assert entry["source"] == "./plugin"
    assert entry["name"] == read("plugin/.claude-plugin/plugin.json")["name"] == read("codex/.codex-plugin/plugin.json")["name"]
    # 12-03: 코덱스는 따로 된 꾸러미(codex/)를 코덱스 마켓플레이스로 깐다 — OpenAI 제출 규칙 plugin_skills_path_unsupported:
    #   스킬은 꾸러미 뿌리의 skills/ 여야 한다. 클로드 꾸러미(plugin/)에는 코덱스 것이 남지 않는다(스킬 이름이 같아 부딪힘).
    codex_market = read(".agents/plugins/marketplace.json")
    assert codex_market["name"] == marketplace["name"]  # `codex plugin add sonjari@sonjari-plugins` 그대로
    [codex_entry] = codex_market["plugins"]
    assert codex_entry["name"] == entry["name"] and codex_entry["source"] == {"source": "local", "path": "./codex"}
    assert not (dest / "plugin/.codex-plugin").exists() and not (dest / "plugin/codex-skills").exists()
    manifest = read("codex/.codex-plugin/plugin.json")
    assert manifest["skills"] == "./skills/"
    assert manifest["repository"] == "https://github.com/sonjari/sonjari"
    assert manifest["license"] == "Apache-2.0"
    assert manifest["author"]["name"] == "Sonjari"
    assert manifest["requires_local_executor"] is True
    assert 0 < len(manifest["interface"]["shortDescription"]) <= 30
    icon = manifest["interface"]["composerIcon"]
    assert icon == "./assets/icon.png"
    assert (dest / "codex" / icon).read_bytes() == (ROOT / "plugin/.claude-plugin/icon.png").read_bytes()
    for path in (dest / "antigravity/skills", dest / "hermes/skills", dest / "codex" / manifest["skills"]):
        skill, = path.glob("*/SKILL.md")
        body = skill.read_text(encoding="utf-8")
        assert yaml.safe_load(body.split("---", 2)[1])["name"] == skill.parent.name
        assert "Claude" not in body and "sonjari_tool" in body
        assert not re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]", body)
    for path in dest.rglob("*"):
        if path.suffix in {".json", ".md"}:
            assert b"\r" not in path.read_bytes() and not path.read_bytes().startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize("client", ["hermes", "gemini", "antigravity"])
def test_pack_change_refreshes_only_the_connected_profile(tmp_path, monkeypatch, client):
    from alture_jarvis.guide_skill import GuideSkillService

    manager, config = setup_profile(tmp_path, monkeypatch, client)
    svc = manager.service
    if client == "hermes":
        config = config.parent / "profiles/research/config.yaml"
        config.parent.mkdir(parents=True)
    config.write_text("" if client == "hermes" else "{}", encoding="utf-8")
    target = next(p for p in manager.profiles() if p.path == config)
    receipt = manager.connect(manager.preview(target.id)["plan_id"])["receipt_id"]
    rows = [{"id": "music", "name": "music", "text": "---\nname: sonjari-music\n---\n클로드 · 코덱스용 사용서"}]
    guide = GuideSkillService(home=svc.home, state_dir=svc.config.data_dir, pack_guides=lambda: rows)
    result = guide.refresh_packs([{"name": "changed_tool"}])
    assert result[target.id]["ok"], result
    path = config.parent / "skills"
    pack = path / "sonjari-music/SKILL.md"
    assert pack.read_text(encoding="utf-8").count({"hermes": "Hermes", "gemini": "Gemini CLI",
                                                   "antigravity": "Antigravity"}[client]) == 1
    assert "changed_tool" in (path / "sonjari-guide/SKILL.md").read_text(encoding="utf-8")
    if client == "hermes":
        assert not (config.parents[2] / "skills/sonjari-guide/SKILL.md").exists()
    rows.clear()
    guide.refresh_packs([])
    assert not pack.exists()
    assert manager.disconnect(receipt)["ok"]
    guide.refresh_packs([])
    assert not (path / "sonjari-guide/SKILL.md").exists()


def test_failed_note_cleanup_keeps_receipt_for_retry(tmp_path, monkeypatch):
    manager, config = setup_profile(tmp_path, monkeypatch, "gemini")
    config.write_text("{}", encoding="utf-8")
    note = config.parent / "GEMINI.md"
    note.write_bytes(FOREIGN)
    target = target_for(manager, "gemini")["profile_id"]
    rid = manager.connect(manager.preview(target)["plan_id"])["receipt_id"]
    before = note.read_bytes()
    note.write_bytes(before.replace(b"<!-- sonjari-guide:end -->", b""))
    assert not manager.disconnect(rid)["ok"]
    assert rid in [row["receipt_id"] for row in manager.receipts()]
    note.write_bytes(before)
    assert manager.disconnect(rid)["ok"] and note.read_bytes() == FOREIGN
    assert not manager.receipts()


@pytest.mark.parametrize("original", [b"", b"\r\n", b"\xef\xbb\xbf", b"text without newline"])
def test_existing_instruction_file_round_trips_even_when_empty(tmp_path, monkeypatch, original):
    manager, path = setup_profile(tmp_path, monkeypatch, "codex")
    path.write_bytes(b"")
    note = path.with_name("AGENTS.md")
    note.write_bytes(original)
    plan = manager.preview(target_for(manager, "codex")["profile_id"])
    rid = manager.connect(plan["plan_id"])["receipt_id"]
    assert manager.disconnect(rid)["ok"] and note.read_bytes() == original


def test_public_packages_leave_out_generation_cards_and_bot_check_claims(tmp_path):
    """12-02: 공개 꾸러미는 생성 팩(3D) 카드를 싣지 않고, 「국내 사이트 봇 검사에 막힌다」 문구도 싣지 않는다
    (디렉터리 정책 거절 ② AI 생성 미디어 · ③ 방어 뚫기로 읽히는 글). 로그인해야 보이는 화면 이야기만 남긴다."""
    dest = tmp_path / "public"
    subprocess.run([sys.executable, str(ROOT / "scripts/build_agent_plugins.py"), str(dest)], check=True)
    assert not [p for p in dest.rglob("*.md") if "3d" in p.relative_to(dest).parts]
    assert list(dest.rglob("cards/game/*.md"))  # 다른 카드는 그대로 실린다
    for path in dest.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        assert "봇 검사" not in text and "bot check" not in text.lower(), path
