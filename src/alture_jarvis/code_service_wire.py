"""시간·프로세스 경계 안에서만 도는 표준 입출력 클라이언트."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit
from urllib.request import url2pathname


class Wire:
    def __init__(self, command, cwd):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "PYTHON", "NODE_", "DEBUGPY_", "PYDEVD_"))}
        env.update(PYTHONSAFEPATH="1", PYTHONNOUSERSITE="1")
        self.proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.seq = 0

    def send(self, obj, *, line=False):
        data = json.dumps(obj).encode()
        packet = data + b"\n" if line else f"Content-Length: {len(data)}\r\n\r\n".encode() + data
        self.proc.stdin.write(packet)
        self.proc.stdin.flush()

    def read(self):
        length = 0
        for _ in range(32):
            raw = self.proc.stdout.readline(1024)
            if not raw:
                raise EOFError
            header = raw.strip().lower()
            if not header and length:
                if not 0 < length <= 8_000_000:
                    raise ValueError
                return json.loads(self.proc.stdout.read(length))
            if header.startswith(b"content-length:"):
                length = int(header.split(b":", 1)[1])
        raise ValueError

    def request(self, method, params, *, ts=False):
        self.seq += 1
        seq = self.seq
        if ts:
            self.send(dict(seq=seq, type="request", command=method, arguments=params), line=True)
        else:
            self.send(dict(jsonrpc="2.0", id=seq, method=method, params=params))
        while True:
            msg = self.read()
            if ts:
                if msg.get("type") == "response" and msg.get("request_seq") == seq:
                    if not msg.get("success"):
                        raise ValueError(str(msg.get("message"))[:200])
                    return msg.get("body")
            elif "method" in msg and "id" in msg:
                count = len((msg.get("params") or {}).get("items", []))
                self.send(dict(jsonrpc="2.0", id=msg["id"],
                               result=[None]*count if msg["method"] == "workspace/configuration" else None))
            elif msg.get("id") == seq:
                if "error" in msg:
                    raise ValueError
                return msg["result"]


def location(file, line, column, root, allowed):
    try:
        rel = Path(file).resolve().relative_to(root).as_posix()
    except ValueError:
        return None
    if rel in allowed:
        return {"file": rel, "line": line, "column_utf16": column}
    return None


def configure_project(q, original, mirror):
    python = q["protocol"] == "python"
    names = ("pyrightconfig.json", "pyproject.toml") if python else ("tsconfig.json", "jsconfig.json", "package.json")
    parent = (original / q["file"]).parent
    while parent.is_relative_to(original):
        for name in names:
            path = parent / name
            if not path.is_file():
                continue
            if not q.get("configs_allowed") or path.resolve() != path or path.stat().st_size > 256000:
                return False
            try:
                body = path.read_text("utf-8-sig")
                if name == "pyproject.toml":
                    import tomllib
                    config = tomllib.loads(body).get("tool", {}).get("pyright")
                    if config is None:
                        continue
                else:
                    config = json.loads(body)
                if python:
                    if set(config) - {"typeCheckingMode", "pythonVersion", "pythonPlatform", "extraPaths"}:
                        return False
                    paths = config.get("extraPaths", [])
                elif name == "package.json":
                    # 의존 패키지는 복사하지 않는다. 패키지 해석이 필요한 경우 후보로 남긴다.
                    return False
                else:
                    opts = config.get("compilerOptions", {})
                    if (set(config) - {"compilerOptions", "include", "exclude", "files"} or
                            set(opts) - {"baseUrl", "paths", "strict", "target", "module", "moduleResolution",
                                         "allowJs", "checkJs", "noEmit", "jsx", "skipLibCheck", "esModuleInterop"}):
                        return False
                    paths = [opts.get("baseUrl", "."), *config.get("include", []), *config.get("exclude", []),
                             *config.get("files", [])]
                    for targets in opts.get("paths", {}).values():
                        paths.extend(targets)
                if any(Path(item).anchor or ".." in Path(item).parts for item in paths):
                    return False
                target = mirror / parent.relative_to(original) / ("pyrightconfig.json" if python else name)
                target.write_text(json.dumps(config), encoding="utf-8")
                return True
            except (AttributeError, TypeError, OSError, ValueError):
                return False
        if parent == original:
            break
        parent = parent.parent
    return True


def symbols(q):
    # Compare server locations and the private mirror using the same physical path spelling.
    root = Path.cwd().resolve() / "sources"
    root.mkdir()
    original = Path(q["root"])
    allowed = set(q["files"])
    total = 0
    for rel in allowed:
        path = original / rel
        if Path(rel).is_absolute() or path.resolve() != path or not path.is_relative_to(original) or ".." in Path(rel).parts:
            raise ValueError
        with path.open("rb") as stream:
            data = stream.read(2_000_001)
        if len(data) > 2_000_000:
            return {"status": "source_limit"}
        total += len(data)
        if total > 16_000_000:
            return {"status": "source_limit"}
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    file = root / q["file"]
    body = file.read_text("utf-8-sig")
    line, col = q["line"], q["column"]
    content = body.splitlines()[line-1]
    symbol = q["symbol"]
    # 서버에 준 위치와 모델이 짚은 이름이 같은 토큰일 때만 그 정의를 쓴다.
    def identifier_char(ch):
        return ("a" + ch).isidentifier() or (ch == "$" and q["protocol"] == "ts")
    start = col - 1
    end = start
    while start > 0 and start <= len(content) and identifier_char(content[start-1]):
        start -= 1
    while end < len(content) and identifier_char(content[end]):
        end += 1
    if col > len(content) or not identifier_char(content[col-1]) or content[start:end] != symbol:
        return {"status": "position_mismatch"}
    offset = len(content[:col-1].encode("utf-16-le")) // 2
    configured = configure_project(q, original, root)
    if q["protocol"] == "ts" and not any((root / name).exists() for name in ("tsconfig.json", "jsconfig.json")):
        (root / "tsconfig.json").write_text(json.dumps({"compilerOptions": {"allowJs": True},
                                                        "include": ["**/*"]}), encoding="utf-8")
    conn = Wire(q["command"], root)
    groups = {}
    if q["protocol"] == "ts":
        conn.request("open", {"file": str(file), "projectRootPath": str(root)}, ts=True)
        pos = dict(file=str(file), line=line, offset=offset+1)
        refs = conn.request("references", pos, ts=True)["refs"]
        defs = conn.request("definition", pos, ts=True)
        for key, rows in (("definitions", defs), ("references", refs)):
            groups[key] = [location(r["file"], r["start"]["line"], r["start"]["offset"], root, allowed)
                           for r in rows if not (key == "references" and r.get("isDefinition"))]
    else:
        conn.request("initialize", dict(processId=os.getpid(), rootUri=root.as_uri(),
                                        capabilities={}, workspaceFolders=[dict(uri=root.as_uri(), name="sources")]))
        conn.send(dict(jsonrpc="2.0", method="initialized", params={}))
        conn.send(dict(jsonrpc="2.0", method="textDocument/didOpen", params=dict(
            textDocument=dict(uri=file.as_uri(), languageId="python", version=1, text=body))))
        pos = dict(textDocument=dict(uri=file.as_uri()), position=dict(line=line-1, character=offset))
        for key, method in (("definitions", "definition"), ("references", "references")):
            params = {**pos, "context": {"includeDeclaration": True}} if key == "references" else pos
            rows = conn.request("textDocument/"+method, params) or []
            groups[key] = []
            for row in ([rows] if isinstance(rows, dict) else rows):
                uri = urlsplit(row.get("uri") or row["targetUri"])
                start = (row.get("range") or row["targetSelectionRange"])["start"]
                if uri.scheme == "file" and not uri.netloc:
                    groups[key].append(location(url2pathname(uri.path.replace("%3A", ":").replace("%3a", ":")), start["line"]+1, start["character"]+1, root, allowed))
    if not any(groups["definitions"]):
        return {"status": "unresolved"}
    definitions = {(r["file"], r["line"], r["column_utf16"]) for r in groups["definitions"] if r}
    groups["references"] = [r for r in groups["references"] if r and (r["file"], r["line"], r["column_utf16"]) not in definitions]
    for key, rows in list(groups.items()):
        scoped = [row for row in rows if row]
        groups[key] = scoped[:q["limit"]]
        groups[key+"_truncated"] = len(scoped) > q["limit"]
    # 허용한 소스만 복사한다. 실제 프로젝트의 경로 매핑을 읽지 못한 결과에는 확정 표시를 붙이지 않는다.
    if not configured:
        return {"status": "candidates", "scope": "project_configuration_not_loaded", **groups}
    return {"status": "resolved", "scope": "allowed_source_files", **groups}


def debug(q):
    conn = Wire(q["command"], Path.cwd())

    def send(name, args):
        conn.seq += 1
        conn.send(dict(seq=conn.seq, type="request", command=name, arguments=args))

    send("initialize", dict(adapterID="debugpy", clientID="sonjari", pathFormat="path",
                            linesStartAt1=True, columnsStartAt1=True))
    while True:
        msg = conn.read()
        if msg.get("type") == "response":
            if not msg.get("success"):
                raise ValueError
            if msg["command"] == "initialize":
                send("launch", dict(program=q["file"], cwd=q["root"], python=[q["python"]],
                                    console="internalConsole", justMyCode=True, subProcess=False,
                                    redirectOutput=False, args=q["args"]))
            elif msg["command"] == "stackTrace":
                frames = []
                for f in msg["body"]["stackFrames"]:
                    path = (f.get("source") or {}).get("path")
                    if path:
                        loc = location(path, f["line"], f["column"], Path(q["root"]), q["files"])
                        if loc:
                            frames.append({"file": loc["file"], "line": loc["line"], "function": f["name"][:160]})
                if frames:
                    return {"status": "exception", "exception": exception, "stack": frames}
                send("continue", {"threadId": thread})
        elif msg.get("event") == "initialized":
            send("setExceptionBreakpoints", {"filters":["raised"]})
            send("configurationDone", {})
        elif msg.get("event") == "stopped":
            thread = msg["body"]["threadId"]
            if msg["body"].get("reason") == "exception":
                exception = str(msg["body"].get("text") or "")[:160]
                send("stackTrace", {"threadId": thread, "levels": 12})
            else:
                send("continue", {"threadId": thread})
        elif msg.get("event") in {"terminated", "exited"}:
            return {"status": "no_exception"}


if __name__ == "__main__":
    try:
        if sys.stdin.buffer.readline(8) != b"start\n":
            raise ValueError
        request = json.loads(Path("request.json").read_text(encoding="utf-8"))
        result = debug(request) if request["protocol"] == "debug" else symbols(request)
    except (KeyError, IndexError, ValueError, EOFError, OSError, TypeError):
        result = {"status": "unavailable"}
    print(json.dumps(result))

