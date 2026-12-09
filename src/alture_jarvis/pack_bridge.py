"""팩의 설명은 요청한 걸음에만 주고 실행은 원래 도구의 관문으로 보낸다."""
from __future__ import annotations

from .code_runtime import CODE_PACK_MENU
from .genimage import builtin_image_hint
from .pack_intent import PACK_OFF, PREFIXES

SCHEMA = {
    "type": "function", "function": {
        "name": CODE_PACK_MENU,
        "description": "설치된 팩을 찾고 사용한다. 빈 인자로 팩 목록, pack으로 도구 이름, "
                       "pack·tool로 인자 설명을 받는다. 실행할 때는 arguments도 준다(없으면 {}).",
        "parameters": {"type": "object", "properties": {
            "pack": {"type": "string"}, "tool": {"type": "string"},
            "arguments": {"type": "object"},
        }},
    },
}


class PackBridge:
    def __init__(self, options, schemas, *, late_tools=False, labels=None, direct=None):
        self.late_tools = late_tools
        self.labels = dict(labels or {})
        self.schemas = {item["function"]["name"]: item["function"] for item in schemas}
        self.groups = {key: sorted(names & self.schemas.keys()) for key, names in options.items()
                       if names & self.schemas.keys()}
        self.direct = {key: sorted(names & self.schemas.keys()) for key, names in (direct or {}).items()}
        self.hidden = {name for names in self.groups.values() for name in names}

    def surface(self, schemas):
        # 호출 권한은 원래 갈래·차례가 판정한다. 여기서는 전송할 스키마만 줄인다.
        kept = [item for item in schemas if item["function"]["name"] not in self.hidden]
        if (self.hidden or self.late_tools) and not any(item["function"]["name"] == CODE_PACK_MENU for item in kept):
            kept.append(self._menu_schema())
        return kept

    def _menu_schema(self):
        # 메뉴 설명에 숨긴 팩의 이름 · 한 줄을 넣는다 — 없으면 모델이 「그림 → 이 메뉴」를 알 길이 없다(11-30 클로드 깨기).
        #   판마다 같은 팩 묶음이면 같은 글이라 앞부분 캐시는 그대로다.
        names = [f"{key}({self.labels[key]})" if self.labels.get(key) else key for key in sorted(self.groups)]
        if not names:
            return SCHEMA
        function = dict(SCHEMA["function"])
        function["description"] = SCHEMA["function"]["description"] + " 설치된 팩: " + ", ".join(names)[:600]
        return {**SCHEMA, "function": function}

    def resolve(self, args, enabled, menu=None, late_names=frozenset()):
        """(원 도구, 인자, 조회 결과). 조회·오류는 실행 대상을 내지 않는다."""
        pack = args.get("pack") or ""
        tool = args.get("tool") or ""
        if not isinstance(pack, str) or not isinstance(tool, str):
            return "", {}, {"error": "invalid_pack_arguments"}
        late = (late_names & self.schemas.keys()) - self.hidden if self.late_tools else set()
        if not pack and not tool and "arguments" not in args:
            return "", {}, {"packs": sorted(enabled), **({"tools": sorted(late)} if late else {}),
                            **builtin_image_hint(self.schemas)}
        owner = next((key for key, names in (self.groups | self.direct).items() if (tool or pack) in names), "")
        if owner and owner != pack and owner in enabled:
            return "", {}, {"pack": owner, "tools": (self.groups | self.direct)[owner],
                            "instruction": f"{owner} 팩이 켜져 있다. 이 팩의 도구를 사용한다."}
        if (tool == "gen_image" or pack in {"genimage", "gen_image"}) and "gen_image" in self.schemas:
            return "", {}, {"builtin_tool": "gen_image", **builtin_image_hint(self.schemas)}
        if pack in enabled and pack in self.direct:
            return "", {}, {"tools": self.direct[pack], "instruction": "이 팩은 켜져 있다. 목록에 있는 도구를 직접 호출한다."}
        if not pack and tool in late:
            if "arguments" not in args:
                return "", {}, {"schema": self.schemas[tool]}
        elif pack not in enabled or pack not in self.groups:
            hint = {}
            if pack in enabled:
                return "", {}, {"error": "pack_tools_unavailable_here", "packs": sorted(enabled),
                                "instruction": "팩이 켜져 있다. 현재 기기와 작업 모드에서 쓸 수 있는 도구를 확인한다."}
            if pack in PREFIXES:
                hint = {"instruction": PACK_OFF}
            result = {"error": "code_pack_unavailable", **hint}
            if enabled:
                result["packs"] = sorted(enabled)
            return "", {}, result
        elif tool and tool not in self.groups[pack]:
            return "", {}, {"error": "unknown_pack_tool"}
        if "arguments" in args and (not tool or not isinstance(args["arguments"], dict)
                                    or any(key.startswith("__") for key in args["arguments"])):
            return "", {}, {"error": "invalid_pack_arguments"}
        if not pack:
            return tool, args["arguments"], {}
        if menu is not None:
            if "arguments" in args:
                if menu.selected != pack:
                    return "", {}, {"error": "select_pack_first"}
            else:
                opened = menu.lookup(pack, enabled)
                if "error" in opened:
                    return "", {}, opened
        if not tool:
            return "", {}, {"opened_code_pack": pack, "tools": self.groups[pack],
                            "instruction": "pack과 tool을 함께 주면 그 도구의 인자 설명을 읽는다."}
        if "arguments" not in args:
            return "", {}, {"opened_code_pack": pack, "schema": self.schemas[tool],
                            "instruction": "같은 pack·tool에 arguments를 넣어 실행한다."}
        return tool, args["arguments"], {}
