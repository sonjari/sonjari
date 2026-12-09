"""허용된 확장 부르기 — 본체 도구 `extension_call` (ADR-SDK-1 · 12-03).

새 MCP 도구 이름은 만들지 않는다: 클로드는 고정 문 `sonjari_tool(name="extension_call", ...)` 으로, 손자리 모델은 본체 도구로
같은 길을 쓴다. 부르는 순간마다 다시 본다 — ① 이 PC 가두개가 증명돼 있나 ② 사람이 앱 창에서 허용했나 ③ 허용한 지문과 지금 파일
지문이 같나. 하나라도 아니면 실행 0회. 실행은 늘 가둔 상자 안(`extension_jail.call_tool`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import RiskLevel
from .tool_gateway import ToolGateway, ToolSpec

TOOL_NAME = "extension_call"
SPEC = {
    "name": "extension_call",
    "description": ("Call a tool of a Sonjari extension that a person allowed in the app. It runs inside this PC's "
                    "sandbox (no access to user files, network or other programs). Use extension_id, version, tool, "
                    "arguments as listed in Settings > Extensions."),
    "parameters": {"type": "object", "additionalProperties": False, "required": ["extension_id", "version", "tool"],
                   "properties": {"extension_id": {"type": "string"}, "version": {"type": "string"},
                                  "tool": {"type": "string"}, "arguments": {"type": "object"}}},
}


def register(gateway: ToolGateway, data_dir: Path, documents_dir: Path) -> None:
    def handler(arguments: dict[str, Any]) -> dict[str, Any]:
        from . import extension_jail
        from .extension_check import inspect_extension
        from .extension_manifest import parse_manifest, relative_path
        from .extension_run_api import isolation_view, load_allowed

        ext_id, version = str(arguments.get("extension_id") or ""), str(arguments.get("version") or "")
        tool = str(arguments.get("tool") or "")
        args = arguments.get("arguments") or {}
        if not isinstance(args, dict):
            return {"ok": False, "error": "arguments 는 객체여야 합니다"}
        try:
            relative_path(ext_id)
            relative_path(version)
        except ValueError:
            return {"ok": False, "error": "확장 ID · 판 형식 오류"}
        if not isolation_view(data_dir)["isolation_proven"]:
            return {"ok": False, "error": "이 PC 에서 가두개가 증명되지 않아 확장을 실행하지 않습니다"}
        allowed = load_allowed(data_dir).get(f"{ext_id}@{version}")
        if not allowed:
            return {"ok": False, "error": "사람이 앱의 설정 › 확장에서 허용하지 않은 확장입니다"}
        folder = Path(documents_dir) / "extensions" / ext_id / version
        report = inspect_extension(folder)
        if report.snapshot is None or report.snapshot.digest != allowed.get("digest"):
            return {"ok": False, "error": "허용한 뒤 파일이 바뀌었습니다 — 앱에서 다시 시험하고 허용해야 합니다"}
        m = parse_manifest(report.snapshot.files["sonjari-ext.json"], folder)
        files = {k: v for k, v in report.snapshot.files.items() if k != "sonjari-ext.json"}
        return extension_jail.call_tool(
            data_dir, extension_id=m.id, version=m.version, files=files, entry=m.entry, cwd=m.server.cwd,
            tool=tool, arguments=args, seconds=m.limits.seconds, memory_mib=m.limits.memory_mib,
            response_bytes=m.limits.response_bytes)

    # L1 — 가둔 상자 안이라 사용자 파일 · 망 · 다른 프로그램에 닿지 않는다(이 PC 탐침으로 증명된 때만 돈다).
    gateway.register(ToolSpec(name=TOOL_NAME, description=SPEC["description"], risk_level=RiskLevel.L1,
                              handler=handler, parameters=dict(SPEC["parameters"])))
