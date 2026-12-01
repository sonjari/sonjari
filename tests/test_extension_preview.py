"""사용자가 지정한 합성 폴더만 검사한다. 두 본보기 서버도 바이트로만 읽는다."""
import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess

import pytest

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "extensions"
MANIFEST = "sonjari-ext.json"


def pin(data, license="MIT"):
    return {"sha256": hashlib.sha256(data).hexdigest(), "license": license}


def write_manifest(root, manifest):
    (root / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")


@pytest.fixture
def package(tmp_path):
    root = tmp_path / "local-counter" / "1.0.0"
    root.mkdir(parents=True)
    files = {"server.py": b"raise AssertionError('entry ran')\n", "SKILL.md": b"# Count\n"}
    for name, data in files.items():
        (root / name).write_bytes(data)
    m = {
        "schema_version": 1, "id": root.parent.name, "version": root.name,
        "name": "글자 수", "summary": "글자를 센다.", "license": "MIT",
        "runtime": "python", "entry": "server.py", "skill": "SKILL.md",
        "server": {"executable": "python", "argv": ["server.py"], "cwd": "."},
        "permissions": {"read": ["SKILL.md"], "write": [], "network": [], "exec": []},
        "limits": {"seconds": 10}, "dependencies": [],
        "checks": [{"arguments": {"text": "가"}, "expected": "1"},
                   {"arguments": {"text": ""}, "expected": "0"}],
        "files": {name: pin(data) for name, data in files.items()},
    }
    write_manifest(root, m)
    return root, m


@pytest.fixture
def inspect(monkeypatch):
    from alture_jarvis.mcp_hub import McpHub

    calls = []

    def forbidden(*args, **kwargs):
        calls.append(1)
        pytest.fail("검사 중 실행·불러오기·허브 접근")

    def inspect_folder(folder):
        with monkeypatch.context() as guard:
            for module, names in (
                (subprocess, ("Popen", "run")), (os, ("system", "popen")),
                (McpHub, ("add_server", "refresh_tools", "call")),
            ):
                for name in names:
                    guard.setattr(module, name, forbidden)
            original = importlib.machinery.SourceFileLoader.exec_module

            def host_only(loader, module):
                if Path(loader.path).is_relative_to(folder):
                    forbidden()
                return original(loader, module)

            guard.setattr(importlib.machinery.SourceFileLoader, "exec_module", host_only)
            from alture_jarvis.extension_check import inspect_extension
            guard.setattr(importlib, "import_module", forbidden)
            guard.setattr(importlib.util, "spec_from_file_location", forbidden)
            guard.setattr(importlib.machinery.SourceFileLoader, "exec_module", forbidden)
            return inspect_extension(folder)

    yield inspect_folder
    assert calls == []


def rejected(report, keyword=None):
    assert report["execution"] == report["fixture_results"] == report["model_result"] == "not_run"
    assert report["status"] == "blocked" and report["errors"]
    if keyword:
        assert keyword in " ".join(report["errors"])


@pytest.mark.parametrize("language", ["node", "python"])
def test_example_preview_without_execution(inspect, language):
    root = EXAMPLES / f"{language}-text-count" / "1.0.0"
    report = inspect(root)
    assert report["status"] == "preview", report
    assert report["execution"] == report["fixture_results"] == report["model_result"] == "not_run"
    assert report["isolation"] == "unverified" and report["effective_permissions"] == []
    assert report["server"]["executable"] == language
    assert set(report["file_hashes"]) == {"LICENSE", "SKILL.md", report["server"]["argv"][0]}
    assert report["limits"]["seconds"] == 10
    assert len(report["package_digest"]) == 64
    assert report["package_digest"] == inspect(root)["package_digest"]
    for label in ("읽기", "쓰기", "망", "실행", "시간"):
        assert any(label in line for line in report["permission_lines"])


@pytest.mark.parametrize(("where", "key", "value"), [
    ("", "id", name) for name in
    ("sonjari", "sonjari-mcp", "jarvis", "alture-jarvis", "ontelic", "game", "gen3d",
     "genvideo", "gensong", "video", "animator", "UPPER")
] + [
    ("", "install", "run"), ("", "version", "01.0.0"), ("", "schema_version", True),
    ("", "schema_version", 2), ("", "version", "1.0.1"),
    ("server", "env", {}), ("server", "cwd", ".."), ("server", "argv", ["-c", "pass"]),
    ("server", "executable", "cmd.exe"), ("permissions", "writes", []),
    ("permissions", "write", ["Documents"]), ("permissions", "write", ["~"]),
    ("permissions", "write", ["C:/"]), ("permissions", "write", ["local"]),
    ("permissions", "exec", ["python"]), ("permissions", "network", ["example.test"]),
    ("limits", "seconds", 0), ("limits", "seconds", 999999),
    ("", "skill", "missing/SKILL.md"), ("", "entry", "SKILL.md"),
])
def test_manifest_rejections(inspect, package, where, key, value):
    root, m = package
    (m[where] if where else m)[key] = value
    if key == "id" and value.islower():
        new = root.parents[1] / value / root.name
        new.parent.mkdir()
        root.rename(new)
        root = new
    write_manifest(root, m)
    rejected(inspect(root))


def test_parser_diagnostic_stays_out_of_preview(monkeypatch, package):
    from alture_jarvis import extension_check

    def fail(*_):
        raise ValueError("fixture parser diagnostic")

    monkeypatch.setattr(extension_check, "parse_manifest", fail)
    report = extension_check.inspect_extension(package[0])
    assert report["status"] == "blocked"
    assert report["errors"] == ["manifest_validation_failed"]


@pytest.mark.parametrize("path", [
    "../secret", "/secret", "C:/secret", "C:secret", "//host/share", "file:stream",
    "SKILL.MD", "LONGNA~1.md", "NUL.txt", "server.py.", r"..\secret", "./SKILL.md",
])
def test_declared_paths(inspect, package, path):
    root, m = package
    m["permissions"]["read"] = [path]
    write_manifest(root, m)
    rejected(inspect(root))


@pytest.mark.parametrize("change", ["added", "removed", "bytes", "duplicate", "case", "unknown-field"])
def test_closed_file_lock(inspect, package, change):
    root, m = package
    if change == "duplicate":
        path = root / MANIFEST
        path.write_text('{"id":"hidden",' + path.read_text()[1:], encoding="utf-8")
    elif change == "added":
        (root / "extra").write_bytes(b"x")
    elif change == "removed":
        (root / "SKILL.md").unlink()
    elif change == "bytes":
        (root / "server.py").write_bytes(b"changed")
    else:
        if change == "case":
            m["files"]["Server.py"] = m["files"]["server.py"]
        else:
            m["files"]["server.py"]["postinstall"] = True
        write_manifest(root, m)
    rejected(inspect(root))


def test_shared_hardlink(inspect, package):
    root, _ = package
    os.link(root / "server.py", root.parents[1] / "outside.py")
    rejected(inspect(root))


def test_directory_link_in_ancestor(inspect, package, tmp_path):
    root, _ = package
    alias = tmp_path / "alias" / root.parent.name
    alias.parent.mkdir()
    if os.name == "nt":
        # 시험용 디렉터리 정션만 생성한다. 확장 명령을 호출하지 않는다.
        import _winapi
        _winapi.CreateJunction(str(root.parent), str(alias))
    else:
        alias.symlink_to(root.parent, target_is_directory=True)
    rejected(inspect(alias / root.name), "링크")


def test_updated_pin_changes_digest(inspect, package):
    root, m = package
    first = inspect(root)
    assert first["status"] == "preview"
    data = b"changed contents\n"
    (root / "server.py").write_bytes(data)
    m["files"]["server.py"] = pin(data)
    write_manifest(root, m)
    second = inspect(root)
    assert second["status"] == "preview"
    assert second["package_digest"] != first["package_digest"]
    m["limits"]["seconds"] = 1
    write_manifest(root, m)
    assert inspect(root)["package_digest"] != second["package_digest"]


def dep(name, license, children=()):
    return {"name": name, "version": "1.0.0", "license": license,
            "files": [name + ".py"], "dependencies": list(children)}


@pytest.mark.parametrize("license", ["GPL-3.0-only", "AGPL-3.0-or-later"])
@pytest.mark.parametrize("depth", [1, 2])
def test_locked_dependency_chain(inspect, package, license, depth):
    root, m = package
    leaf = dep("leaf", license)
    m["dependencies"] = [leaf] if depth == 1 else [dep("parent", "MIT", [leaf])]
    for name in (["leaf"] if depth == 1 else ["parent", "leaf"]):
        filename = name + ".py"
        (root / filename).write_bytes(b"# data")
        m["files"][filename] = pin(b"# data")
    write_manifest(root, m)
    report = inspect(root)
    rejected(report, license)
    assert "leaf" in " ".join(report["errors"])
    if depth == 2:
        assert "parent" in " ".join(report["errors"])


@pytest.mark.parametrize(("license", "status"), [
    ("GPL-2.0-only", "blocked"), ("MIT AND AGPL-3.0-only", "blocked"),
    ("GPL-3.0-only OR MIT", "blocked"), ("NOASSERTION", "blocked"),
    ("MIT", "preview"), ("BSD-3-Clause AND Apache-2.0", "preview"),
    ("LGPL-2.1-or-later", "preview"),
])
def test_package_license(inspect, package, license, status):
    root, m = package
    m["license"] = license
    write_manifest(root, m)
    report = inspect(root)
    assert report["status"] == status
    if "LGPL" in license:
        assert "LGPL" in " ".join(report["warnings"])


@pytest.mark.parametrize("license", [None, "unknown", "MIT OR GPL-3.0-only"])
def test_bundled_unknown_or_unproven(inspect, package, license):
    root, m = package
    data = b"opaque"
    (root / "bundle.bin").write_bytes(data)
    m["files"]["bundle.bin"] = pin(data, license)
    write_manifest(root, m)
    rejected(inspect(root))


@pytest.mark.parametrize("evidence", ["missing", "wrong", "empty", "real"])
def test_or_requires_selected_branch_and_notice(inspect, package, evidence):
    root, m = package
    notice = (EXAMPLES / "python-text-count" / "1.0.0" / "LICENSE").read_bytes()
    if evidence == "empty":
        notice = b"MIT"
    (root / "LICENSE").write_bytes(notice)
    m["files"]["LICENSE"] = pin(notice)
    m["license"] = "GPL-3.0-only OR MIT"
    m["license_choice"] = {"selected": "MIT" if evidence != "wrong" else "Apache-2.0",
                           "notice": "LICENSE" if evidence != "missing" else "other"}
    write_manifest(root, m)
    report = inspect(root)
    assert report["status"] == ("preview" if evidence == "real" else "blocked")


def test_bundle_header_contradicts_permissive_lock(inspect, package):
    root, m = package
    data = b"# SPDX-License-Identifier: AGPL-3.0-only\n"
    (root / "helper.py").write_bytes(data)
    m["files"]["helper.py"] = pin(data, "MIT")
    write_manifest(root, m)
    rejected(inspect(root), "AGPL")


def test_locked_subdirectory_and_relative_server_cwd(inspect, package):
    root, m = package
    (root / "source").mkdir()
    (root / "server.py").rename(root / "source" / "server.py")
    m["entry"] = "source/server.py"
    m["files"][m["entry"]] = m["files"].pop("server.py")
    m["server"]["cwd"] = "source"
    write_manifest(root, m)
    assert inspect(root)["status"] == "preview"


def test_locked_directory_replaced_by_link(inspect, package):
    root, m = package
    target = root.parents[1] / "external"
    target.mkdir()
    data = b"outside"
    (target / "data").write_bytes(data)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(root / "assets"))
    else:
        (root / "assets").symlink_to(target, target_is_directory=True)
    m["files"]["assets/data"] = pin(data)
    write_manifest(root, m)
    rejected(inspect(root), "링크")


def test_verified_or_cannot_skip_a_required_license(inspect, package):
    root, m = package
    notice = (EXAMPLES / "python-text-count" / "1.0.0" / "LICENSE").read_bytes()
    (root / "LICENSE").write_bytes(notice)
    m["files"]["LICENSE"] = pin(notice)
    m["license"] = "(GPL-3.0-only OR MIT) AND AGPL-3.0-only"
    m["license_choice"] = {"notice": "LICENSE", "selected": "MIT"}
    write_manifest(root, m)
    rejected(inspect(root), "AGPL")


@pytest.mark.parametrize("version", ["latest", ">=1.0.0", "1.0.0-01"])
def test_dependency_requires_exact_version(inspect, package, version):
    root, m = package
    m["dependencies"] = [{**dep("helper", "MIT"), "version": version, "files": ["server.py"]}]
    write_manifest(root, m)
    rejected(inspect(root))


def test_transitive_lgpl_warns_with_chain(inspect, package):
    root, m = package
    leaf = {**dep("leaf", "LGPL-3.0-only"), "files": ["SKILL.md"]}
    m["dependencies"] = [{**dep("parent", "ISC", [leaf]), "files": ["server.py"]}]
    write_manifest(root, m)
    report = inspect(root)
    assert report["status"] == "preview"
    assert any(all(s in warning for s in ("parent", "leaf", "LGPL")) for warning in report["warnings"])


def test_sdk_schema_matches_reader():
    from alture_jarvis.extension_manifest import ExtensionManifest

    schema = json.loads((EXAMPLES / "sonjari-ext.schema.json").read_bytes())
    assert schema == ExtensionManifest.model_json_schema()
