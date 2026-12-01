"""코드 판이 이미 허용한 파일·도구에서만 위치 조회와 예외 확인을 시작한다."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import importlib.util
from itertools import islice
import os
from pathlib import Path
import sys

from . import code_search
from .code_service_process import exchange

code_job = ContextVar("code_service_job", default="")
debug_job = ContextVar("code_debug_job", default="")
cancel_check = ContextVar("code_service_cancel", default=None)


@contextmanager
def job_tools(job_id, prompt, *, code, cancelled):
    from .skills import match_skills

    debugging = code and (("local_debug" in prompt.split()) or bool(
        match_skills(prompt, available={"systematic-debugging"})))
    scope = code_job.set(job_id if code else "")
    token = debug_job.set(job_id if debugging else "")
    check = cancel_check.set(cancelled)
    try:
        yield
    finally:
        cancel_check.reset(check)
        debug_job.reset(token)
        code_job.reset(scope)


def _package(name):
    spec = importlib.util.find_spec(name)
    return Path(spec.origin).parent if spec and spec.origin else None


def adapter():
    package = _package("debugpy")
    path = package / "adapter" if package else None
    return [sys.executable, "-I", str(path)] if path and (path / "__main__.py").is_file() else None


def debug_visible():
    return bool(debug_job.get() and adapter())


def server(protocol, root):
    node = code_search.executable("node", root)
    if not node:
        return None
    dirs = [Path(p) for p in os.get_exec_path() if os.path.isabs(p)]
    if protocol == "python":
        package = _package("pyright")
        paths = [package / "dist/langserver.index.js"] if package else []
        paths.extend(base / "node_modules/pyright/langserver.index.js" for base in dirs)
        paths.append(Path(node).resolve().parent.parent / "lib/node_modules/pyright/langserver.index.js")
    else:
        paths = [base / "node_modules/typescript/lib/tsserver.js" for base in dirs]
        paths += [Path(node).resolve().parent.parent / "lib/node_modules/typescript/lib/tsserver.js",
                  Path(__file__).resolve().parents[2] / "ui/node_modules/typescript/lib/tsserver.js"]
    for path in paths:
        if path.is_file() and not path.resolve().is_relative_to(code_search._project_top(root)):
            return [node, str(path), *(["--stdio"] if protocol == "python" else ["--disableAutomaticTypingAcquisition"])]
    return None


def semantic(root, file, args, paths, *, configs_allowed=False):
    if not args.get("symbol") or not file or file.suffix.lower() not in {".py", ".pyi", ".ts", ".tsx", ".js", ".jsx"}:
        return {"status": "source_file_required"}
    protocol = "python" if file.suffix.lower() in {".py", ".pyi"} else "ts"
    cmd = server(protocol, root)
    if not cmd:
        return {"status": "unavailable"}
    extensions = {".py", ".pyi"} if protocol == "python" else {".ts", ".tsx", ".js", ".jsx"}
    sources = (p for p in paths if p.suffix.lower() in extensions)
    files = [p.relative_to(root).as_posix() for p in islice(sources, 1001)]
    if len(files) > 1000:
        return {"status": "source_limit"}
    if file.relative_to(root).as_posix() not in files:
        return {"status": "file_not_in_scope"}
    line, col = args.get("line"), args.get("column")
    if any(type(n) is not int or n < 1 for n in (line, col)):
        return {"status": "position_required"}
    return exchange(dict(protocol=protocol, command=cmd, files=files, root=str(root), configs_allowed=configs_allowed,
                         file=file.relative_to(root).as_posix(), symbol=args["symbol"], line=line,
                         column=col, limit=max(5, min(200, int(args.get("max_references") or 60)))),
                    timeout=6, cancelled=cancel_check.get())


def debug(root, file, args, paths):
    cmd = adapter()
    if cmd and Path(cmd[-1]).resolve().is_relative_to(code_search._project_top(root)):
        raise PermissionError("debug_adapter_in_workspace")
    if not cmd:
        return {"status": "debugpy_unavailable"}
    files = {p.relative_to(root).as_posix() for p in islice(paths, 4000)}
    if not file.is_relative_to(root) or file.relative_to(root).as_posix() not in files:
        raise PermissionError("debug_file_not_in_scope")
    arguments = args.get("args", [])
    if not isinstance(arguments, list) or not all(isinstance(a, str) for a in arguments):
        raise ValueError("debug_args_must_be_strings")
    return exchange(dict(protocol="debug", command=cmd, python=sys.executable, root=str(root),
                         file=str(file), args=arguments, files=sorted(files)), timeout=12, cancelled=cancel_check.get())
