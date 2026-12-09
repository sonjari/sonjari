"""Run only PowerShell function definitions with temporary leases and synthetic processes."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows watchdog")
CLEANERS = ["scripts/clean_orphan_llama.ps1", "tools/alture-jarvis/scripts/clean_orphan_llama.ps1"]


def powershell(tmp_path, scripts, check):
    # No script entry points, scheduler, CIM queries, process control or network.
    load = """
    $ErrorActionPreference = 'Stop'
    foreach ($file in ($env:TEST_PS_FILES -split ';')) {
        $ast = [Management.Automation.Language.Parser]::ParseFile($file, [ref]$null, [ref]$null)
        foreach ($f in $ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst]}, $false)) {
            . ([scriptblock]::Create($f.Extent.Text))
        }
    }
    """
    env = dict(os.environ, LOCALAPPDATA=str(tmp_path), JARVIS_DATA_DIR=str(tmp_path / "data"),
               JARVIS_LLAMA_EXE=r"C:\engine\llama-server.exe",
               TEST_PS_FILES=";".join(str(ROOT / s) for s in scripts))
    run = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", load + check],
                         env=env, capture_output=True, timeout=25)
    assert run.returncode == 0, run.stderr.decode(errors="replace")
    return run.stdout.decode("ascii").strip().splitlines()


@pytest.mark.parametrize("cleaner", CLEANERS)
def test_cleanup_uses_path_or_pid_and_birth(tmp_path, cleaner):
    data = tmp_path / "data"
    data.mkdir()
    (data / "engine_card_lease.json").write_text(json.dumps({"child": {"pid": 12, "created": 1700000000.75}}))
    got = powershell(tmp_path, [cleaner], r"""
    function Get-CimInstance($ClassName, $Filter, $ErrorAction) {
        if ($Filter) { return }
        foreach ($row in @(@(11,'C:\ENGINE\llama-server.exe',0), @(12,$null,0),
                           @(12,'C:\other\llama-server.exe',2), @(13,'C:\engine2\llama-server.exe',0))) {
            [pscustomobject]@{Name='llama-server.exe';ProcessId=$row[0];ExecutablePath=$row[1];
                ParentProcessId=99;CreationDate=([datetimeoffset]::FromUnixTimeMilliseconds(
                    1700000000750 + 1000 * $row[2])).LocalDateTime}
        }
    }
    (Get-OrphanLlamaServer).ProcessId
    """)
    assert got == ["12", "13"]


@pytest.mark.parametrize(("content", "skip"), [
    ('{"child":{"pid":12}}', True), ("{", True), ('{"phase":"restoring"}', False), (None, False),
])
def test_watchdog_cycle_before_cleanup_and_check(tmp_path, content, skip):
    data = tmp_path / "data"
    data.mkdir()
    if content:
        (data / "engine_card_lease.json").write_text(content)
    got = powershell(tmp_path, [CLEANERS[0], "scripts/watchdog_ollama.ps1"], """
    function Write-OllamaLog($msg) { [Console]::WriteLine(($msg -split ':')[0]) }
    function Invoke-OrphanCleanup { [Console]::WriteLine('cleanup') }
    function Invoke-OllamaWatchdogCheck { [Console]::WriteLine('check'); return 3 }
    # Exercise the actual dispatch under the mutex, without acquiring the real global mutex.
    $cycle = $ast.Find({param($n) $n -is [Management.Automation.Language.TryStatementAst] -and
        $n.Finally -and $n.Finally.Extent.Text.Contains('$mutex.ReleaseMutex()')}, $true)
    . ([scriptblock]::Create(($cycle.Body.Statements.Extent.Text -join [Environment]::NewLine)))
    [Console]::WriteLine($exitCode)
    """)
    assert got == (["ENGINE", "0"] if skip else ["cleanup", "check", "3"])


def test_standalone_cleaner_recognizes_default_exe_and_smoke_lease(tmp_path):
    locator = tmp_path / "Sonjari" / "engine_card_lease.path"
    locator.parent.mkdir()
    journal = tmp_path / "private smoke data" / "engine_card_lease.json"
    journal.parent.mkdir()
    journal.write_text('{"phase":"active","engine_exe":"C:/custom/llama-server.exe"}')
    locator.write_text(str(journal), encoding="utf8")
    got = powershell(tmp_path, [CLEANERS[0]], r"""
    $env:JARVIS_LLAMA_EXE = ''
    $lease = Get-EngineCardLease
    $lease.phase
    foreach ($path in @('D:\tools\llama.cpp-b12973\llama-server.exe',
                        'C:\custom\llama-server.exe', 'C:\unrelated\llama-server.exe')) {
        [string](Test-EngineLlamaProcess ([pscustomobject]@{ExecutablePath=$path}) $lease)
    }
    """)
    assert got == ["active", "True", "True", "False"]
