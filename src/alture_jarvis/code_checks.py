"""저장한 두 스냅샷을 같은 검사기로 비교한다. 결과는 편집 영수증에만 붙인다."""
from __future__ import annotations

from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from . import project_env
from .code_search import executable

_JS = {".js", ".jsx", ".cjs", ".mjs", ".ts", ".tsx", ".cts", ".mts", ".json", ".jsonc"}
_FORMAT = _JS | {".html", ".css", ".scss", ".md", ".yaml", ".yml", ".vue"}
_LIMIT = 512_000


def _command(name, root):
    path = executable(name, root)
    if not path and name == "ruff":
        try:
            from ruff.__main__ import find_ruff_bin
            path = find_ruff_bin()
        except (ImportError, OSError):
            return None
    if path and not Path(path).resolve().is_relative_to(root):
        return [str(path)]
    # npm의 윈도우 .cmd 대신 설치된 JS 진입점을 node로 직접 연다.
    if os.name == "nt" and name in {"biome", "prettier"}:
        node = executable("node", root)
        if node and not Path(node).resolve().is_relative_to(root):
            for prefix in os.get_exec_path():
                if not os.path.isabs(prefix):
                    continue
                script = Path(prefix) / "node_modules" / (
                    "@biomejs/biome/bin/biome" if name == "biome" else "prettier/bin/prettier.cjs")
                if script.is_file() and not script.resolve().is_relative_to(root):
                    return [node, str(script)]
    return None


def _same(message):
    return re.sub(r"\b(line|row|column|col)\s+\d+", r"\1 #", message, flags=re.I)


def _run(argv, folder, raw=None):
    env = project_env.without_our_settings(dict(os.environ))
    for name in ("NODE_OPTIONS", "NODE_PATH", "BIOME_CONFIG_PATH", "BIOME_BINARY", "BIOME_BINARY_PATH"):
        env.pop(name, None)
    # 파이프 대신 임시 파일로 받는다. 검사기의 자식이 파이프를 붙잡고 있으면 시간 제한이 지나도 저장 응답이 매달렸다
    #   (11-30 검토 #4: 4초 제한인데 6.1초). 시간을 넘기면 자식까지 통째로 끈다.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as given:
        if raw is not None:
            given.write(raw)
            given.seek(0)
        process = subprocess.Popen(argv, stdin=given if raw is not None else subprocess.DEVNULL, stdout=out,
                                   stderr=err, cwd=folder, env=env,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            code = process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=5,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            process.kill()
            process.wait(timeout=5)
            raise
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(argv, code, out.read(), err.read())


def _issues(tool, cmd, file, content, folder, config):
    if tool == "ruff":
        options = ["--config", str(config)] if config else ["--isolated", "--select=E9,F63,F7,F82"]
        result = _run([*cmd, "check", "--no-cache", "--output-format=json", *options,
                       "--stdin-filename", str(file), "-"], folder, content)
    else:
        file.write_bytes(content)
        if tool == "prettier":
            result = _run([*cmd, "--check", "--config", str(config), "./" + file.relative_to(folder).as_posix()], folder)
            if result.returncode in (0, 1):
                return [("format", "프로젝트의 서식과 다릅니다.", 1)] if result.returncode else []
            raise ValueError("formatter_failed")
        result = _run([*cmd, "lint", "--config-path", str(config), "--reporter=sarif", "--diagnostic-level=error",
                       "--max-diagnostics=none", str(file)], folder)
    if result.returncode not in (0, 1):
        raise ValueError("checker_failed")
    report = json.loads(result.stdout)
    if tool == "ruff":
        return [(r.get("code") or "syntax", r["message"], r["location"]["row"]) for r in report]
    issues = []
    for run in report["runs"]:
        for r in run.get("results", []):
            if r.get("level") == "error":
                region = r["locations"][0]["physicalLocation"].get("region") or {}
                issues.append((r["ruleId"], r["message"]["text"], region.get("startLine", 1)))
    return issues


def _config(path, root, tool):
    """가까운 선언형 설정만 복제한다. 저장만으로 JS 설정·플러그인을 실행하지 않는다."""
    for parent in path.parents:
        if not parent.is_relative_to(root):
            break
        if tool == "ruff":
            for name in (".ruff.toml", "ruff.toml", "pyproject.toml"):
                src = parent / name
                if src.is_file():
                    import tomllib
                    raw = _small_config(src, root)
                    doc = tomllib.loads(raw.decode())
                    cfg = doc.get("tool", {}).get("ruff") if name == "pyproject.toml" else doc
                    if cfg is not None:
                        if "extend" in cfg:
                            raise ValueError("extended_config")
                        return parent, name, raw
        elif tool == "biome":
            for name in ("biome.json", "biome.jsonc"):
                src = parent / name
                if src.is_file():
                    raw = _small_config(src, root)
                    # 문자열은 그대로 두고 JSONC의 주석과 마지막 쉼표만 검사 사본에서 걷는다.
                    tokens = re.sub(rb'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/',
                                    lambda m: m[0] if m[0].startswith(b'"') else b" ", raw)
                    tokens = re.sub(rb'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])',
                                    lambda m: m[0] if m[0] != b"," else b"", tokens)
                    cfg = json.loads(tokens)
                    if re.search(r'"(?:extends|plugins)"\s*:', json.dumps(cfg)):
                        raise ValueError("extended_config")
                    return parent, name, raw
        else:
            if any(parent.glob(".prettierrc.*")) or any(parent.glob("prettier.config.*")) or (parent / ".prettierrc").exists():
                src = next((parent / name for name in (".prettierrc", ".prettierrc.json", ".prettierrc.yaml",
                                                       ".prettierrc.yml", ".prettierrc.toml") if (parent / name).is_file()), None)
                if src is None:
                    raise ValueError("executable_format_config")
                raw = _small_config(src, root)
                if src.suffix == ".toml":
                    import tomllib
                    cfg = tomllib.loads(raw.decode())
                elif src.suffix == ".json":
                    cfg = json.loads(raw)
                else:
                    import yaml
                    cfg = yaml.safe_load(raw)
            elif (parent / "package.json").is_file():
                package = json.loads(_small_config(parent / "package.json", root))
                cfg = package.get("prettier")
                if cfg is None and any(re.fullmatch(r"prettier\s+--check\s+\.", str(v))
                                       for v in package.get("scripts", {}).values()):
                    cfg = {}
            else:
                continue
            if cfg is None:
                continue
            if not isinstance(cfg, dict) or re.search(r'"plugins"\s*:', json.dumps(cfg)):
                raise ValueError("executable_format_config")
            return parent, ".prettierrc.json", json.dumps(cfg).encode()
    return None


def _small_config(src, root):
    if src.resolve() != src or not src.is_relative_to(root) or src.stat().st_size > _LIMIT:
        raise ValueError("unavailable_config")
    return src.read_bytes()


def changes(path, before, after, root):
    suffix = path.suffix.lower()
    if suffix not in _FORMAT | {".py", ".pyi"} or max(len(before or b""), len(after)) > _LIMIT:
        return {}
    root = root if root and path.is_relative_to(root) else path.parent
    tools = ["ruff"] if suffix in {".py", ".pyi"} else (["biome"] if suffix in _JS else []) + ["prettier"]
    new, skipped = [], []
    for tool in tools:
        try:
            cmd = _command(tool, root)
            if not cmd:
                continue
            cfg = _config(path, root, tool)
            if tool == "prettier" and cfg is None:
                continue
            if tool == "biome":
                if path.name in {"biome.json", "biome.jsonc"}:
                    raise ValueError("checker_config_target")
                if cfg is None:
                    cfg = root, "biome.json", b"{}"
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "source"
                file = folder / path.relative_to(root)
                file.parent.mkdir(parents=True, exist_ok=True)
                config = None
                if cfg:
                    config = folder / cfg[0].relative_to(root) / cfg[1]
                    if tool == "prettier":
                        # 검사 대상 자체가 설정 파일이어도 읽을 설정과 검사할 스냅샷이 겹치지 않는다.
                        with tempfile.NamedTemporaryFile(dir=config.parent, suffix=".json", delete=False) as out:
                            config = Path(out.name)
                            out.write(cfg[2])
                    else:
                        config.write_bytes(cfg[2])
                if tool == "prettier":
                    for name in (".prettierignore", ".editorconfig"):
                        if (root / name).is_file():
                            (folder / name).write_bytes(_small_config(root / name, root))
                current = _issues(tool, cmd, file, after, folder, config)
                if not current:
                    continue
                old = _issues(tool, cmd, file, before, folder, config) if before is not None else []
                # 메시지 안의 줄 번호(「from line 2」)는 위에 빈 줄 하나만 넣어도 바뀐다 — 비교에서 뺀다(11-30 검토 #6).
                prior = Counter((rule, _same(msg)) for rule, msg, _ in old)
                for rule, msg, line in current:
                    if prior[rule, _same(msg)]:
                        prior[rule, _same(msg)] -= 1
                    elif len(new) < 20:
                        new.append({"tool": tool, "rule": rule, "line": line, "message": msg[:300]})
        except Exception:  # 이미 저장한 파일의 영수증은 외부 검사기·설정의 실패로 잃지 않는다.
            skipped.append(tool)
    return {**({"new_diagnostics": new} if new else {}), **({"diagnostics_unavailable": skipped} if skipped else {})}


def testmon_database(executable_args, root, project_root, data_dir, env):
    if (executable_args[1:3] != ["-m", "pytest"] or env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD")
            or "testmon" in env.get("PYTEST_ADDOPTS", "") or any("testmon" in arg for arg in executable_args[3:])):
        return None
    python = Path(executable_args[0]).absolute()
    if python == Path(sys.executable).absolute():
        installed = importlib.util.find_spec("testmon") is not None
    else:
        installed = project_env.venv_has_module(python.parent.parent, "testmon")
    if not installed:
        return None
    repo = next((p for p in (root, *root.parents) if (p / ".git").exists()), root)
    cache = (data_dir / "testmon").resolve()
    if cache.is_relative_to(repo) or (project_root and cache.is_relative_to(project_root)):
        return None
    try:
        cache.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(os.fsencode(root) + b"\0" + os.fsencode(python)).hexdigest()
        return str(cache / (key + ".db"))
    except OSError:
        return None
