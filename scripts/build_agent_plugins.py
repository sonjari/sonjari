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

    # Both marketplaces reference the same root. Only each host's own skill is discovered.
    _json(output / ".claude-plugin/marketplace.json", {
        "name": "sonjari-plugins", "owner": {"name": "Sonjari"},
        "metadata": {"description": metadata["description"]},
        "plugins": [{"name": name, "source": "./plugin"}],
    })
    _json(plugin / ".codex-plugin/plugin.json", {
        **metadata, "repository": "https://github.com/sonjari/sonjari", "license": "Apache-2.0",
        "author": {"name": "Sonjari"}, "skills": "./codex-skills", "requires_local_executor": True,
        "interface": {"displayName": "Sonjari", "shortDescription": "Use your browser and files",
                      "composerIcon": "./assets/icon.png"},
    })
    _json(plugin / ".claude-plugin/plugin.json", manifest)
    for filename in ("README.md", "LICENSE"):
        _text(plugin / filename, (template / filename).read_text(encoding="utf-8"))
    icon = Path(".claude-plugin/icon.png")
    if (template / icon).resolve() != (plugin / icon).resolve():
        shutil.copyfile(template / icon, plugin / icon)
    (plugin / "assets").mkdir(exist_ok=True)
    shutil.copyfile(template / icon, plugin / "assets/icon.png")
    _text(plugin / "skills" / SKILL_NAME / "SKILL.md", claude_skill())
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
                            ("codex", plugin / "codex-skills")):
        _text(directory / SKILL_NAME / "SKILL.md", render_skill(tools, "en", agent=host))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
