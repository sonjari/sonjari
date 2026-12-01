"""Dependency-free stdio MCP example. The previewer reads this file as bytes."""
import json
import sys


def reply(request):
    if not isinstance(request, dict) or "id" not in request:
        return None
    response = {"jsonrpc": "2.0", "id": request["id"]}
    method = request.get("method")
    params = request.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "python-text-count", "version": "1.0.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": "text_count", "description": "Count Unicode code points.",
                  "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}},
                                  "required": ["text"], "additionalProperties": False}}]}
    elif method == "tools/call" and isinstance(params, dict) and params.get("name") == "text_count":
        args = params.get("arguments")
        valid = isinstance(args, dict) and set(args) == {"text"} and isinstance(args["text"], str)
        value = str(len(args["text"])) if valid else "expected one text string"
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
