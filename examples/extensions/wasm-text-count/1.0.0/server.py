"""Wasm 견본 — 계산은 count.wasm 안에서, 이 파일은 MCP stdio 껍데기만. 의존성 없음(표준 라이브러리).

두 겹: 손자리 가두개(OS 가 파일 · 망 · 자식 실행을 막음) 안에서, 다시 Wasm 해석기(가져오기 0개 · 연료 상한)가 계산한다.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True    # 손으로 시험할 때 __pycache__ 가 생기면 잠금(지문)이 깨진다
sys.path.insert(0, str(HERE))     # 가두개는 python -I 로 띄운다 — -I 는 스크립트 폴더를 sys.path 에 넣지 않는다
from wasm_mini import Module, WasmError  # noqa: E402

WASM = (HERE / "count.wasm").read_bytes()


def count(text):
    module = Module(WASM)                       # 부를 때마다 새 메모리 — 앞 호출이 남긴 것이 없다
    data = text.encode("utf-8", "surrogatepass")
    if len(data) > len(module.memory):
        raise WasmError("text too long")
    module.memory[:len(data)] = data
    return module.call("count", 0, len(data))


def reply(request):
    if not isinstance(request, dict) or "id" not in request:
        return None
    response = {"jsonrpc": "2.0", "id": request["id"]}
    method = request.get("method")
    params = request.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "wasm-text-count", "version": "1.0.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": "wasm_text_count",
                             "description": "Count Unicode code points (computed inside a WebAssembly module).",
                             "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}},
                                             "required": ["text"], "additionalProperties": False}}]}
    elif method == "tools/call" and isinstance(params, dict) and params.get("name") == "wasm_text_count":
        args = params.get("arguments")
        valid = isinstance(args, dict) and set(args) == {"text"} and isinstance(args["text"], str)
        try:
            value = str(count(args["text"])) if valid else "expected one text string"
        except WasmError as exc:
            valid, value = False, str(exc)
        result = {"content": [{"type": "text", "text": value}], "isError": not valid}
    else:
        return {**response, "error": {"code": -32601, "message": "Unknown method or tool"}}
    return {**response, "result": result}


if __name__ == "__main__":
    for line in sys.stdin.buffer:
        try:
            response = reply(json.loads(line))
        except (ValueError, UnicodeError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if response is not None:
            print(json.dumps(response), flush=True)
