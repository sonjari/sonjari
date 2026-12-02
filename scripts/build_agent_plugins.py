"""Generate local plugin directories and a shared marketplace in the supplied public root.

    python scripts/build_agent_plugins.py OUTPUT_DIRECTORY
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from alture_jarvis.guide_skill import SKILL_NAME, profile_rule, render_skill
from build_plugin_skill import public_tools, render as claude_skill


GENERATION_PACK_CARDS = frozenset({"3d"})

def _text(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")


def _json(path, value):
    _text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def build(output: Path):
    template = ROOT / "plugin"
    plugin = output / "plugin"
    manifest = json.loads((template / ".claude-plugin/plugin.json").read_bytes())
    manifest["version"] = json.loads((ROOT / "ui/src-tauri/tauri.conf.json").read_bytes())["version"]
    name = manifest["name"]
    metadata = {"name": name, "version": manifest["version"], "description":
                "Delegate tasks using the local browser and files to the Sonjari desktop app."}
    transport = {"command": "sonjari-mcp", "args": ["-m", "alture_jarvis.mcp_server"]}
    tools = public_tools()

    # 12-03: 클로드와 코덱스는 꾸러미 폴더를 따로 쓴다. OpenAI 제출 규칙(plugin_skills_path_unsupported)은 코덱스 스킬이
    #   꾸러미 뿌리의 skills/ 에 있어야 하는데, 한 폴더(plugin/)를 같이 쓰면 그 skills/ 는 클로드 스킬 자리다(이름도 둘 다
    #   sonjari-guide). 코덱스 0.172.0 은 .agents/plugins/marketplace.json 이 있으면 그것을 먼저 읽는다(임시 CODEX_HOME 실측) —
    #   그래서 코덱스는 codex/ 를, 클로드는 .claude-plugin/marketplace.json 의 plugin/ 을 깐다. 설치 명령은 둘 다 그대로다.
    _json(output / ".claude-plugin/marketplace.json", {
        "name": "sonjari-plugins", "owner": {"name": "Sonjari"},
        "metadata": {"description": metadata["description"]},
        "plugins": [{"name": name, "source": "./plugin"}],
    })
    _json(output / ".agents/plugins/marketplace.json", {
        "name": "sonjari-plugins", "interface": {"displayName": "Sonjari"},
        "plugins": [{"name": name, "source": {"source": "local", "path": "./codex"},
                     "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                     "category": "Productivity"}],
    })
    _json(plugin / ".claude-plugin/plugin.json", manifest)
    for filename in ("README.md", "LICENSE"):
        _text(plugin / filename, (template / filename).read_text(encoding="utf-8"))
    icon = Path(".claude-plugin/icon.png")
    if (template / icon).resolve() != (plugin / icon).resolve():
        shutil.copyfile(template / icon, plugin / icon)
    _text(plugin / "skills" / SKILL_NAME / "SKILL.md", claude_skill())

    codex = output / "codex"
    _json(codex / ".codex-plugin/plugin.json", {
        **metadata, "repository": "https://github.com/sonjari/sonjari", "license": "Apache-2.0",
        "author": {"name": "Sonjari"}, "skills": "./skills/", "requires_local_executor": True,
        "interface": {"displayName": "Sonjari", "shortDescription": "Use your browser and files",
                      "composerIcon": "./assets/icon.png"},
    })
    _text(codex / "LICENSE", (template / "LICENSE").read_text(encoding="utf-8"))
    (codex / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(template / icon, codex / "assets/icon.png")
    _text(codex / "README.md",
          "# Sonjari for Codex\n\nInstall the Sonjari desktop app first, then press **Connect** next to Codex in "
          "**Settings › Connect**. This plugin adds the `sonjari-guide` skill only; the tools come from the app.\n\n"
          "```sh\ncodex plugin marketplace add sonjari/sonjari\ncodex plugin add sonjari@sonjari-plugins\n```\n")
    for src in sorted((ROOT / "capabilities").rglob("*.md")):
        if src.relative_to(ROOT / "capabilities").parts[0] in GENERATION_PACK_CARDS:
            continue  # 생성 팩(3D 등)은 팩을 깐 사람의 앱이 카드를 깐다 — 공개 꾸러미에는 넣지 않는다(12-02)
        dest = plugin / "skills" / SKILL_NAME / "cards" / src.relative_to(ROOT / "capabilities")
        _text(dest, src.read_text(encoding="utf-8-sig"))

    hermes = output / "hermes"
    schema = "https://agent-plugins.org/schemas/1.0.0/"
    _json(hermes / "plugin.json", {
        "$schema": schema + "plugin.schema.json", **metadata,
        "extensions": {"com.nousresearch.hermes": {"servers": {name: {"trust": "untrusted"}}}},
    })
    _json(hermes / "mcp.json", {"$schema": schema + "mcp.schema.json",
                                "mcpServers": {name: {"type": "stdio", **transport}}})
    # 헤르메스 목록 규칙 13: 위험 공개는 PR 설명과 꾸러미 README 둘 다에(12-02)
    _text(hermes / "README.md", (ROOT / "packaging/agent_plugins/hermes-README.md").read_text(encoding="utf-8"))

    agy = output / "antigravity"
    _json(agy / "plugin.json", {"$schema": "https://antigravity.google/schemas/v1/plugin.json",
                                 **metadata, "displayName": "Sonjari"})
    _json(agy / "mcp_config.json", {"mcpServers": {name: transport}})
    _text(agy / "rules/AGENTS.md", profile_rule("en") + "\n")
    _text(agy / "README.md",
          "# Sonjari for Antigravity\n\nInstall the Sonjari desktop app first. "
          "Use the Windows plugin first. On macOS, agy 1.5.5 installs this bundle, "
          "but the desktop app does not put `sonjari-mcp` on PATH, so MCP cannot start.\n\n"
          "```sh\nagy plugin install https://github.com/sonjari/sonjari/tree/main/antigravity\n```\n\n"
          "The subdirectory selects the Antigravity MCP configuration, rules, and skill.\n")

    for host, directory in (("hermes", hermes / "skills"), ("antigravity", agy / "skills"),
                            ("codex", codex / "skills")):
        _text(directory / SKILL_NAME / "SKILL.md", render_skill(tools, "en", agent=host))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
