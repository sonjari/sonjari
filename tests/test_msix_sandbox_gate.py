import json
import runpy
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest


GATE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/msix/sandbox_gate.py"))


def sample(key="clean", **evidence):
    return GATE["result"](key, "pass", "visible_window_health_setup_and_route", 2,
                          verified=True, backend_ok=True, window={"pid": 41, "title": "Sonjari"},
                          setup_completed=False, **evidence)


@pytest.mark.parametrize("verdict, exit_code", [("pass", 0), ("fail", 1), ("unmeasurable", 1)])
def test_gate_fails_closed_and_keeps_known_model_gap_outside_gate(verdict, exit_code):
    row = GATE["result"]("clean", verdict, "창 | 상태\n근거", 2.3)
    assert GATE["exit_code"]([row]) == exit_code
    assert GATE["exit_code"]([]) == 1
    summary = GATE["markdown"]([row], 4.2)
    assert r"창 \| 상태 근거" in summary
    assert "모델 보존 | 알려진 미구현" in summary
    assert "2.3초" in summary


def test_positive_and_negative_results_require_current_execution_and_evidence(tmp_path):
    path = tmp_path / "result.json"
    read = GATE["read_result"]
    row = sample(recommendation={"mode": "no_gpu"}, free_providers=["kilo"])
    row["nonce"] = "current"
    path.write_text(json.dumps(row), encoding="utf-8")
    assert GATE["exit_code"]([read(path, "clean", "current")]) == 0
    with pytest.raises(ValueError, match="실행 식별자"):
        read(path, "clean", "stale")
    row["evidence"]["backend_ok"] = False
    path.write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError, match="통과 근거"):
        read(path, "clean", "current")
    row["status"] = "fail"
    row["reason"] = "backend_exited_negative_fixture"
    path.write_text(json.dumps(row), encoding="utf-8")
    assert GATE["exit_code"]([read(path, "clean", "current")]) == 1


def test_no_gpu_and_shutdown_require_actual_branch_and_observed_deadline():
    verify = GATE["confirms_pass"]
    no_gpu = sample("no_gpu", recommendation={"mode": "no_gpu"}, free_providers=["kilo"])["evidence"]
    assert verify("no_gpu", no_gpu)
    no_gpu["recommendation"]["model_key"] = "local"
    assert not verify("no_gpu", no_gpu)
    quit_ = sample("shutdown", second_workspace_pid=41, tray_workspace_pid=41, window_close_s=0.3,
                   quit_s=4.8, quit_remaining=[])["evidence"]
    assert verify("shutdown", quit_)
    assert not verify("shutdown", {**quit_, "quit_s": 5.1})
    assert not verify("shutdown", {**quit_, "quit_remaining": ["python"]})
    assert not verify("shutdown", {**quit_, "tray_workspace_pid": 42})


def test_generated_wsb_has_separate_readonly_input_and_bounded_scenario_memory(tmp_path):
    no_gpu = next(row for row in GATE["SCENARIOS"] if row.key == "no_gpu")
    low_ram = next(row for row in GATE["SCENARIOS"] if row.key == "low_ram")
    inputs, outputs = tmp_path / "in & artifacts", tmp_path / "out"
    cfg = GATE["sandbox_xml"]
    doc = ET.fromstring(cfg(no_gpu, inputs, outputs))
    assert doc.findtext("vGPU") == "Disable"
    assert doc.findtext("Networking") == "Disable"
    mapped = [(row.findtext("HostFolder"), row.findtext("ReadOnly")) for row in doc.findall("MappedFolders/MappedFolder")]
    assert mapped == [(str(inputs), "true"), (str(outputs), "false")]
    assert ET.fromstring(cfg(low_ram, inputs, outputs)).findtext("MemoryInMB") == "4096"


def test_store_identity_and_unsigned_package_never_enter_test_guest(tmp_path):
    package = tmp_path / "sample.msix"

    def write(name, signed):
        with zipfile.ZipFile(package, "w") as bundle:
            bundle.writestr("AppxManifest.xml", f'<Package xmlns="urn:sample"><Identity Name="{name}" Publisher="CN=RoboMetaFit" Version="0.4.77.0"/></Package>')
            if signed:
                bundle.writestr("AppxSignature.p7x", "fixture")

    write("RoboMetaFit.Sonjari", True)
    with pytest.raises(ValueError, match="본판"):
        GATE["manifest"](package)
    write(GATE["IDENTITY"], False)
    with pytest.raises(ValueError, match="서명"):
        GATE["manifest"](package)
    write(GATE["IDENTITY"], True)
    assert GATE["manifest"](package)[2] == (0, 4, 77, 0)
