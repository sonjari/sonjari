from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from alture_jarvis import msix, ui_i18n
from alture_jarvis.gen3d.runner import _logged_seed
from alture_jarvis.gen3d_tools import finish_note
from test_gen3d_1114 import _FakeProcess, _cube, _wait
from test_gen3d_stage_events_1114 import _image, _tools, _wait_done_event


DLL_MISSING = 0xC0000135


@pytest.fixture
def launch(tmp_path, monkeypatch, request):
    tools, events = _tools(tmp_path)
    runner = tools.runner
    runner.platform = "win32"
    runner._free = lambda: 32768
    if getattr(request, "param", None) == "local_cache":
        physical = tmp_path / "Packages/test_family/LocalCache/Local/bin"
        physical.parent.mkdir(parents=True)
        runner.bin_dir.rename(physical)
        runner.bin_dir = physical
    exe = runner.bin_dir / "trellis-cli.exe"
    (exe.parent / "support.DLL").touch()
    (exe.parent / "folder.dll").mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join(str(tmp_path / str(i)) for i in range(9)))
    monkeypatch.setenv("CUDA_PRIVATE_TOKEN", "inherited-secret")
    monkeypatch.setenv("JARVIS_FAKE_PACKAGE_FULL_NAME", "test_1_x64__family")
    monkeypatch.setenv("JARVIS_FAKE_PACKAGE_FAMILY_NAME", "test_family")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    image = _image(tmp_path)
    calls = []

    def run(*results):
        def popen(cmd, **kw):
            log = (Path(cmd[cmd.index("-o") + 1]).parent / "run.log").read_text(encoding="utf-8")
            child = {key: kw["env"][key] for key in ("PATH", "CUDA_PRIVATE_TOKEN")}
            calls.append((cmd, {"cwd": kw["cwd"], "env": child}, log))
            result = results[len(calls) - 1]
            if isinstance(result, OSError):
                raise result
            code, stdout = result
            return _FakeProcess(cmd, stdout, _cube() if code == 0 else None, code)

        runner._popen = popen
        job_id = runner.submit(image, gpu=1)
        found = _wait(runner, job_id)
        _wait_done_event(events, job_id)
        return found, events[-1][1]

    return run, exe, calls


def test_preflight_is_on_disk_before_spawn_even_if_creation_raises(launch, tmp_path):
    run, exe, calls = launch
    found, _ = run(OSError("creation failed"))
    (cmd, kw, head), = calls
    assert found["error"].startswith("run_failed:")
    assert f"exe={exe}" in head and "exists=True" in head
    assert f"cwd={kw['cwd']}" in head and subprocess.list2cmdline(cmd) in head
    assert "CUDA_VISIBLE_DEVICES=1" in head and "CUDA_DEVICE_ORDER=PCI_BUS_ID" in head
    assert "msix=True" in head and "support.DLL" in head and "folder.dll" not in head
    assert kw["env"]["PATH"].split(os.pathsep)[0] == str(exe.parent)
    assert str(tmp_path / "0") in head and str(tmp_path / "8") not in head
    assert "inherited-secret" not in head and "CUDA_PRIVATE_TOKEN" not in head
    assert "inherited-secret" == kw["env"]["CUDA_PRIVATE_TOKEN"]
    assert str(exe.parent) != os.environ["PATH"].split(os.pathsep)[0]


def test_missing_dll_twice_stops_with_a_bilingual_receipt(launch, tmp_path):
    run, exe, calls = launch
    # 같은 파일의 두 이름으로 MSIX의 병합 보기를 흉내 낸다.
    physical = tmp_path / "Packages/test_family/LocalCache/Local/bin" / exe.name
    physical.parent.mkdir(parents=True)
    os.link(exe, physical)
    found, event = run((DLL_MISSING, b""), (DLL_MISSING - 2**32, b""))
    assert [call[0][0] for call in calls] == [str(exe), str(physical)]
    _, kw, log = calls[1]
    assert kw["cwd"] == kw["env"]["PATH"].split(os.pathsep)[0] == str(physical.parent)
    assert "route=configured" in log and "route=local_cache" in log
    receipt = found["receipt"]
    assert found["error"] == receipt["error"] == f"exit_{DLL_MISSING}"
    assert receipt["did"] == event["error"] and "DLL" in receipt["did"] and "다시" in receipt["did"]
    assert "DLL" in finish_note("id", found, lang="en") and not re.search("[가-힣]", finish_note("id", found, lang="en"))
    assert receipt["did"] in finish_note("id", found)
    assert [a["exit_code"] for a in receipt["launch_attempts"]] == [DLL_MISSING, DLL_MISSING]
    assert "private_folder" not in repr(event)
    for line in [receipt["did"], receipt["measured"]["stopped_at"], *receipt["not_done"], *receipt["printable"]["why"]]:
        assert not re.search("[가-힣]", ui_i18n.translate_text(line))


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length file name")
@pytest.mark.parametrize("launch", ["local_cache"], indirect=True)
def test_already_physical_path_retries_same_binary_and_keeps_real_seed(launch, tmp_path):
    run, exe, calls = launch
    found, _ = run((DLL_MISSING, b""), (0, b"[trellis] generating model with seed 987 (auto)\n"))
    assert len(calls) == 2 and Path(calls[1][0][0]).samefile(exe) and calls[1][0][0] != str(exe)
    assert found["state"] == "done"
    assert found["receipt"]["launch_attempts"][-1] == {"route": "extended_path", "exit_code": 0}
    assert _logged_seed(tmp_path / "out" / found["job_id"] / "run.log") == 987


@pytest.mark.parametrize(("code", "word", "english"), [
    (0xC0000139, "진입점", "entry point"),
    (0xC000007B, "비트", "bit"),
    (0xC0000005, "메모리", "memory"),
])
def test_other_startup_codes_explain_without_retry(launch, code, word, english):
    run, _, calls = launch
    found, event = run((code, b""))
    assert len(calls) == 1 and found["error"] == f"exit_{code}"
    assert word in event["error"] and event["error"] == found["receipt"]["did"]
    assert english in ui_i18n.translate_text(event["error"]).lower()


def test_partial_debug_output_counts_as_started(launch):
    run, _, calls = launch
    found, _ = run((DLL_MISSING, b"[trellis:dbg] loading"))
    assert len(calls) == 1 and found["receipt"]["did"] == "실행기가 끝까지 못 갔다"


def test_normal_launch_runs_once_outside_msix(launch, monkeypatch):
    run, _, calls = launch
    monkeypatch.setattr(msix, "is_packaged", lambda: False)
    found, _ = run((0, b"[trellis] generating model with seed 23\n"))
    assert found["state"] == "done" and len(calls) == 1
    assert "msix=False" in calls[0][2]
    assert found["receipt"]["launch_attempts"] == [{"route": "configured", "exit_code": 0}]


def test_failed_alternate_process_creation_retains_first_loader_error(launch, tmp_path):
    run, exe, calls = launch
    physical = tmp_path / "Packages/test_family/LocalCache/Local/bin" / exe.name
    physical.parent.mkdir(parents=True)
    os.link(exe, physical)
    found, _ = run((DLL_MISSING, b""), OSError("creation failed"))
    assert len(calls) == 2 and found["error"] == f"exit_{DLL_MISSING}"
    assert found["receipt"]["launch_attempts"][-1]["exit_code"] is None
    log = tmp_path / "out" / found["job_id"] / "run.log"
    assert "spawn_error=OSError" in log.read_text(encoding="utf-8")


def test_different_binary_in_local_cache_cannot_be_launched(launch, tmp_path):
    run, exe, calls = launch
    other = tmp_path / "Packages/test_family/LocalCache/Local/bin" / exe.name
    other.parent.mkdir(parents=True)
    other.write_bytes(b"unrelated binary")
    found, _ = run((DLL_MISSING, b""), (DLL_MISSING, b""))
    assert found["state"] == "failed" and all(Path(call[0][0]).samefile(exe) for call in calls)


def test_old_log_still_yields_its_seed(tmp_path):
    log = tmp_path / "run.log"
    log.write_bytes(b"[trellis] generating model with seed 42 (auto)\r\n")
    assert _logged_seed(log) == 42
