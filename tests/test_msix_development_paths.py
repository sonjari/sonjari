import json
import runpy
import zipfile
from pathlib import Path

import pytest


GATE = Path(__file__).resolve().parents[1] / "packaging" / "msix" / "check_bundle.py"


@pytest.mark.parametrize("name, literal, encoding", [
    ("backend/python/Lib/site-packages/alture_jarvis/example.py", r"D:\private-work\result.json", "utf-8"),
    ("backend/python/Lib/capabilities/sample.md", "E:/private-work/result.json", "utf-8"),
    ("Sonjari.exe", r"C:\Users\example\project", "utf-16-le"),
    ("backend/python/Lib/site-packages/widget.dist-info/direct_url.json", "file:///C:/RoboMetaFit/example", "utf-8"),
])
def test_msix_rejects_development_paths_without_logging_the_path(tmp_path, capsys, name, literal, encoding):
    package = tmp_path / "test.msix"
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr(name, literal.encode(encoding))
    check = runpy.run_path(str(GATE))["check_msix_development_paths"]
    assert check(package) == 1
    output = capsys.readouterr().out
    assert name in output
    assert literal not in output


def test_msix_accepts_product_identity_and_relative_paths(tmp_path):
    package = tmp_path / "test.msix"
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("AppxManifest.xml", '<Identity Name="RoboMetaFit.Sonjari"/>')
        bundle.writestr("backend/python/Lib/site-packages/alture_jarvis/example.py", 'source = "bench/public/results.json"')
    check = runpy.run_path(str(GATE))["check_msix_development_paths"]
    assert check(package) == 0


def test_msix_ignores_only_path_placeholders_and_drive_only_examples(tmp_path, capsys):
    package = tmp_path / "test.msix"
    examples = [r"path (D:/)", r"Example E:\…\file.txt", r"C:\Users\...\report.txt", r"E:/<project>/src"]
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("examples.md", "\n".join(examples))
        bundle.writestr("real.py", "\n".join([*examples, r"E:\.cargo\registry\source.rs"]))
    check = runpy.run_path(str(GATE))["check_msix_development_paths"]
    assert check(package) == 1
    output = capsys.readouterr().out
    assert "real.py" in output
    assert "examples.md" not in output


def test_model_catalog_has_no_internal_record_paths():
    from alture_jarvis.model_catalog import CATALOG

    assert all(source.startswith(("https://", "git ")) for model in CATALOG for source in model.sources)


def test_store_staging_removes_local_defaults_and_keeps_explicit_overrides(tmp_path):
    stage = runpy.run_path(str(GATE.with_name("store_exclusions.py")))["remove_local_paths"]
    scan = runpy.run_path(str(GATE))["check_msix_development_paths"]
    source = GATE.parents[2] / "src" / "alture_jarvis"
    site = tmp_path / "site-packages" / "alture_jarvis"
    files = ("strata_runtime.py", "genimage/runner.py", "blender_host/find.py", "gen3d/runner.py",
             "settings.py", "ui_i18n_en.json")
    for name in files:
        target = site / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source / name).read_bytes())
    stage(site)
    package = tmp_path / "stage.zip"
    with zipfile.ZipFile(package, "w") as bundle:
        for name in files:
            content = (site / name).read_text(encoding="utf-8")
            if name.endswith(".py"):
                compile(content, name, "exec")
            bundle.writestr(f"backend/python/Lib/site-packages/alture_jarvis/{name}", content)
    assert scan(package) == 0
    assert 'setting("JARVIS_STRATA_CMD"' in (site / files[0]).read_text(encoding="utf-8")
    assert "SONJARI_FLUX3_KLEIN_DIR" in (site / files[1]).read_text(encoding="utf-8")
    assert r"D:\Strata" in (source / files[0]).read_text(encoding="utf-8")
    labels = json.loads((site / "ui_i18n_en.json").read_text(encoding="utf-8"))
    label = next(key for key in labels if "(예: SonjariPacks)" in key)
    assert label in (site / "settings.py").read_text(encoding="utf-8")
