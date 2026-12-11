"""Windows Sandbox release gate for the signed, non-Store Sonjari MSIX."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent.parent
IDENTITY = "RoboMetaFit.OntelicMsixTest"
PUBLISHER = "CN=RoboMetaFit"
DEFAULT_PYTHON = Path(r"C:\RoboMetaFit\tools\alture-jarvis\.venv\Scripts\python.exe")
WIN = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
PACKAGE = f"{IDENTITY}.msix"
CERT = "Ontelic-test-signing.cer"
BACKEND_ENTRY = "backend/python/Lib/site-packages/alture_jarvis/__main__.py"
NEGATIVE_ENTRY = 'raise SystemExit("sandbox_negative_fixture")'
GUID = re.compile(r"(?i)\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")
LABELS = {"pass": "통과", "fail": "실패", "unmeasurable": "측정 불가"}
POWERSHELL = WIN / "WindowsPowerShell" / "v1.0" / "powershell.exe"


@dataclass(frozen=True)
class Scenario:
    key: str
    label: str
    seconds: int
    memory: int = 8192
    vgpu: bool = True


SCENARIOS = (
    Scenario("clean", "깨끗한 윈도우 첫 실행", 220),
    Scenario("no_gpu", "그래픽카드 없음", 220, vgpu=False),
    Scenario("low_ram", "작은 램", 250, memory=4096),
    Scenario("korean_user", "한글 사용자 폴더 · 표준 사용자", 360),
    Scenario("proxy", "프록시 켜진 PC", 240),
    Scenario("shutdown", "끄기 · 두 번째 실행 · 트레이", 290),
    Scenario("update", "업데이트", 430),
    Scenario("reinstall", "제거 후 재설치", 390),
)

REASONS = {
    "visible_window_health_setup_and_route": "앱 창, 백엔드 상태, 첫 실행 경로 확인",
    "no_gpu_recommendation_no_local_model_free_provider": "GPU 없음 권고, 로컬 모델 미추천, 무료 공급자 확인",
    "guest_four_gib_physical_ram_blocker_free_provider": "4GB 게스트에서 물리 RAM 차단과 무료 경로 확인",
    "standard_hangul_profile_installed_window_api_and_data": "한글 프로필 표준 사용자의 설치·실행과 데이터 생성 확인",
    "proxy_set_visible_window_health_and_loopback_ollama_version": "프록시 설정 후 앱 창과 두 루프백 요청 확인",
    "second_launch_tray_window_close_and_bounded_exit": "두 번째 실행과 트레이 복원, 창 닫기와 종료 상한 확인",
    "higher_package_version_settings_and_memory_observed": "새 버전에서 옛 설정과 기억 확인",
    "registration_removed_then_reinstalled_window_and_health": "등록 제거 후 재설치, 창과 백엔드 확인",
    "backend_exited_negative_fixture": "고장 표본의 백엔드 조기 종료를 감지",
    "backend_health_timeout": "동봉 백엔드가 허용 시간 안에 응답하지 않음",
    "appx_install_failed": "시험판 설치 실패",
    "app_activation_failed": "패키지 앱 활성화 실패",
    "visible_window_missing": "실제 앱 창을 찾지 못함",
    "no_gpu_cloud_route_missing": "GPU 없는 PC의 무료 경로 또는 엔진 미추천 조건이 누락됨",
    "low_ram_block_or_guidance_missing": "작은 RAM 차단 또는 안내 조건이 누락됨",
    "four_gib_not_observed": "게스트 API에서 4GB RAM을 확인하지 못함",
    "loopback_ollama_probe_failed": "프록시 환경에서 테스트 Ollama의 루프백 응답을 못 받음",
    "standard_user_install_or_interactive_window_unmeasured": "표준 사용자의 설치 또는 대화형 창을 측정하지 못함",
    "quit_exceeded_five_seconds": "종료 뒤 프로세스 정리 시간이 5초를 넘음",
    "no_onboarding_route": "첫 실행에서 사용할 엔진·Ollama·무료 경로가 없음",
}


def result(key: str, status: str, reason: str, elapsed: float = 0, **evidence) -> dict:
    return {"scenario": key, "status": status, "reason": reason, "elapsed_s": round(elapsed, 2),
            "evidence": evidence}


def confirms_pass(key: str, evidence: dict) -> bool:
    if evidence.get("verified") is not True:
        return False
    if key == "korean_user":
        standard = evidence.get("standard") or {}
        return all(standard.get(name) is True for name in
                   ("standard_nonadmin", "hangul_profile", "hangul_data_path", "backend_ok")) and bool(standard.get("window"))
    window = evidence.get("window") or {}
    if evidence.get("backend_ok") is not True or not window.get("title") or not window.get("pid"):
        return False
    if key == "shutdown":
        return (evidence.get("second_workspace_pid") == evidence.get("tray_workspace_pid") == window["pid"]
                and 0 <= evidence.get("window_close_s", -1) <= 3 and 0 <= evidence.get("quit_s", -1) <= 5
                and evidence.get("quit_remaining") == [])
    if key == "update":
        return evidence.get("settings_preserved") is True and evidence.get("memory_preserved") is True
    if key == "reinstall":
        return evidence.get("uninstalled") is True and evidence.get("reinstalled") is True
    rec = evidence.get("recommendation") or {}
    ollama = evidence.get("ollama") or {}
    free = bool({"kilo", "openrouter"}.intersection(evidence.get("free_providers") or ()))
    if key == "no_gpu":
        return rec.get("mode") == "no_gpu" and not rec.get("model_key") and free
    if key == "low_ram":
        blockers = (evidence.get("engine_requirements") or {}).get("blockers") or ()
        return 0 < (evidence.get("ram_gb") or 0) <= 4.25 and "physical_ram" in blockers and free
    if key == "proxy":
        return evidence.get("proxy") == "192.0.2.1:9" and ollama.get("running") is True and ollama.get("version") == "0.99.921"
    return (key == "clean" and evidence.get("setup_completed") is False
            and bool(free or ollama.get("running") or ollama.get("can_install")
                     or (rec.get("mode") == "local" and rec.get("model_key"))))


def read_result(path: Path, key: str, nonce: str) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(data, dict) or data.get("scenario") != key or data.get("nonce") != nonce
            or data.get("status") not in LABELS or not isinstance(data.get("reason"), str)
            or not isinstance(data.get("evidence"), dict)
            or not isinstance(data.get("elapsed_s"), (float, int)) or data["elapsed_s"] < 0):
        raise ValueError("샌드박스 결과 형식 또는 실행 식별자가 다릅니다.")
    try:
        if data["status"] == "pass" and not confirms_pass(key, data["evidence"]):
            raise ValueError("필수 통과 근거가 없습니다.")
    except (AttributeError, TypeError) as exc:
        raise ValueError("필수 통과 근거를 해석할 수 없습니다.") from exc
    return data


def exit_code(rows: list[dict]) -> int:
    return 0 if rows and all(row["status"] == "pass" for row in rows) else 1


def describe(row: dict) -> str:
    reason = row["reason"]
    details = row["evidence"]
    narrative = REASONS.get(reason, reason)
    if reason.startswith("api_"):
        narrative = f"필수 상태 API 응답 실패 ({reason})"
    elif reason.startswith("probe_error_"):
        narrative = f"게스트 대본 오류 ({reason.removeprefix('probe_error_')}, 줄 {details.get('error_line', '?')})"
    values = []
    window = details.get("window") or {}
    if window.get("title"):
        values.append(f'창 {window["title"]} · PID {window["pid"]}')
    if "backend_ok" in details:
        values.append(f'백엔드 응답 {"있음" if details["backend_ok"] else "없음"}')
    if (rec := details.get("recommendation")) and rec.get("mode"):
        values.append(f'권고 {rec["mode"]}')
    if providers := [str(value) for value in details.get("free_providers") or () if value]:
        values.append("무료 " + ", ".join(providers))
    if "ram_gb" in details:
        values.append(f'게스트 RAM {details["ram_gb"]}GB')
    if "quit_s" in details:
        values.append(f'정리 {details["quit_s"]}초')
    if "hangul_data_path_backend_ok" in details:
        values.append(f'한글 데이터 경로 대체 점검 {"성공" if details["hangul_data_path_backend_ok"] else "실패"}')
    if details.get("appx_hresult"):
        values.append(f'설치 오류 {details["appx_hresult"]}')
    return " · ".join((narrative, *values))


def markdown(rows: list[dict], elapsed: float) -> str:
    lines = ["# 스토어 샌드박스 관문", "", f"판정 **{'통과' if not exit_code(rows) else '실패'}** · 총 {elapsed:.1f}초",
             "", "| 시나리오 | 판정 | 근거 | 시간 |", "|---|---|---|---:|"]
    names = {s.key: s.label for s in SCENARIOS}
    for row in rows:
        reason = describe(row).replace("|", r"\|").replace("\r", " ").replace("\n", " ")
        lines.append(f'| {names.get(row["scenario"], row["scenario"])} | {LABELS[row["status"]]}'
                     f' | {reason} | {row["elapsed_s"]:.1f}초 |')
    lines.append("| llama.cpp 모델 보존 | 알려진 미구현 | 이번 관문 판정에서 제외 | — |")
    return "\n".join(lines) + "\n"


def manifest(package: Path, *, signed: bool = True) -> tuple[str, str, tuple[int, ...]]:
    with zipfile.ZipFile(package) as bundle:
        if signed and "AppxSignature.p7x" not in bundle.namelist():
            raise ValueError("서명된 시험 MSIX가 필요합니다.")
        identity = ET.fromstring(bundle.read("AppxManifest.xml")).find("{*}Identity")
    if identity is None or identity.get("Name") != IDENTITY or identity.get("Publisher") != PUBLISHER:
        raise ValueError("시험판 ID와 게시자가 일치해야 합니다. 스토어 본판은 입력할 수 없습니다.")
    version = tuple(map(int, identity.attrib["Version"].split(".")))
    if len(version) != 4:
        raise ValueError("MSIX 버전 형식 오류")
    return IDENTITY, PUBLISHER, version


def sandbox_xml(s: Scenario, inputs: Path, outputs: Path) -> str:
    root = ET.Element("Configuration")
    for tag, value in (("vGPU", "Enable" if s.vgpu else "Disable"), ("MemoryInMB", str(s.memory)),
                       ("Networking", "Disable"), ("ClipboardRedirection", "Disable"),
                       ("AudioInput", "Disable"), ("VideoInput", "Disable"), ("PrinterRedirection", "Disable")):
        ET.SubElement(root, tag).text = value
    mapped = ET.SubElement(root, "MappedFolders")
    for host, guest, readonly in ((inputs, r"C:\SonjariGateIn", "true"),
                                  (outputs, r"C:\SonjariGateOut", "false")):
        row = ET.SubElement(mapped, "MappedFolder")
        for tag, value in (("HostFolder", str(host)), ("SandboxFolder", guest), ("ReadOnly", readonly)):
            ET.SubElement(row, tag).text = value
    ET.SubElement(ET.SubElement(root, "LogonCommand"), "Command").text = (
        r'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\SonjariGateIn\sandbox_gate_guest.ps1')
    return ET.tostring(root, encoding="unicode")


def wsb(*args: str) -> str:
    exe = shutil.which("wsb.exe")
    if not exe:
        raise OSError("Windows Sandbox CLI(wsb.exe)를 찾을 수 없습니다. Windows 11 24H2 이상이 필요합니다.")
    run = subprocess.run([exe, *args, "--raw"], capture_output=True, timeout=30)
    if run.returncode:
        output = (run.stdout + run.stderr).decode("utf-8", errors="replace").strip()
        raise OSError(f"wsb {args[0]} 종료 {run.returncode}: {output[-600:]}")
    return run.stdout.decode("utf-8-sig", errors="replace")


def running_ids() -> set[str]:
    data = json.loads(wsb("list"))
    rows = data.get("WindowsSandboxEnvironments")
    if not isinstance(rows, list):
        raise ValueError("Windows Sandbox 실행 목록을 해석할 수 없습니다.")
    return {value.lower() for value in GUID.findall(json.dumps(rows))}


def host_probe(action: str, client_id: int | None = None) -> str:
    args = [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(HERE / "sandbox_gate_host.ps1"), action]
    if client_id is not None:
        args.append(str(client_id))
    process = subprocess.run(args, capture_output=True, check=True, timeout=8)
    return process.stdout.decode("utf-8-sig", errors="replace").strip()


def clients() -> set[int]:
    return set(json.loads(host_probe("clients")))


@contextmanager
def serial_gate():
    import msvcrt

    with (Path(tempfile.gettempdir()) / "sonjari-sandbox-gate.lock").open("a+b") as stream:
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise OSError("같은 PC에서 관문이 이미 실행 중입니다.") from None
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def run_scenario(s: Scenario, inputs: Path, outputs: Path, recorded: Path) -> dict:
    started = time.monotonic()
    nonce = uuid.uuid4().hex
    (inputs / "scenario.json").write_text(json.dumps({"scenario": s.key, "nonce": nonce}), encoding="utf-8")
    xml = sandbox_xml(s, inputs, outputs)
    config = recorded / f"{s.key}.wsb"
    config.write_text(xml, encoding="utf-8")
    sandbox_id = None
    client_id = None
    launcher = None
    row = None
    try:
        if running_ids() or clients():
            raise OSError("이미 실행 중인 샌드박스가 있어 새 샌드박스를 띄우지 않았습니다.")
        launcher = subprocess.Popen([str(WIN / "WindowsSandbox.exe"), str(config)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = started + s.seconds
        while time.monotonic() < deadline:
            if sandbox_id is None:
                ids = running_ids()
                if len(ids) == 1:
                    sandbox_id = next(iter(ids))
                elif len(ids) > 1:
                    raise OSError("동시에 여러 샌드박스가 떠 실행을 구별할 수 없습니다.")
            if (outputs / "result.json").is_file():
                row = read_result(outputs / "result.json", s.key, nonce)
                break
            if client_id is None:
                found = clients()
                if len(found) == 1:
                    client_id = next(iter(found))
                elif len(found) > 1:
                    raise OSError("샌드박스 창을 하나로 식별할 수 없습니다.")
            if client_id is not None and not (outputs / "phase.txt").is_file():
                if failure := host_probe("error", client_id):
                    row = result(s.key, "unmeasurable", f"Windows Sandbox 초기화 실패 ({failure})",
                                 sandbox_hresult=failure)
                    break
            if launcher.poll() not in (None, 0) and sandbox_id is None:
                raise OSError(f"WindowsSandbox.exe 종료 코드 {launcher.returncode}")
            time.sleep(1)
        if row is None:
            phase_file = outputs / "phase.txt"
            phase = phase_file.read_text(encoding="utf-8-sig").strip() if phase_file.is_file() else "게스트 대본 시작 신호 없음"
            row = result(s.key, "unmeasurable", f"{s.seconds}초 동안 결과를 받지 못함 · {phase}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        row = result(s.key, "unmeasurable", str(exc))
    finally:
        if sandbox_id is not None:
            try:
                if sandbox_id in running_ids():
                    wsb("stop", "--id", sandbox_id)
                stop_deadline = time.monotonic() + 30
                while sandbox_id in running_ids() and time.monotonic() < stop_deadline:
                    time.sleep(1)
                if sandbox_id in running_ids():
                    raise OSError("30초 뒤에도 샌드박스가 닫히지 않았습니다.")
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                if row is None:
                    row = result(s.key, "unmeasurable", str(exc))
                else:
                    row["reason"] += f" · 샌드박스 닫기 확인 실패: {exc}"
                    if row["status"] == "pass":
                        row["status"] = "unmeasurable"
        elif launcher is not None:
            try:
                if client_id is not None and client_id in clients():
                    host_probe("close", client_id)
                    stop_deadline = time.monotonic() + 25
                    while client_id in clients() and time.monotonic() < stop_deadline:
                        time.sleep(1)
                    if client_id in clients():
                        raise OSError("25초 뒤에도 샌드박스 창이 닫히지 않았습니다.")
                elif launcher.poll() is None:
                    launcher.terminate()  # Only this invocation's launcher.
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                if row is None:
                    row = result(s.key, "unmeasurable", str(exc))
                else:
                    row["reason"] += f" · 샌드박스 닫기 확인 실패: {exc}"
                    if row["status"] == "pass":
                        row["status"] = "unmeasurable"
        if (outputs / "screen.png").is_file():
            shutil.copyfile(outputs / "screen.png", recorded / f"{s.key}.png")
    row["elapsed_s"] = round(time.monotonic() - started, 2)
    row["memory_mb"] = s.memory
    row["vgpu"] = s.vgpu
    return row


def ps(script: str | Path, *args: str, timeout: int, env: dict[str, str] | None = None) -> None:
    subprocess.run([str(POWERSHELL), "-NoProfile",
                    "-ExecutionPolicy", "Bypass", "-File", str(HERE / script), *args],
                   check=True, timeout=timeout, env=env)


def stage_input(source: Path, destination: Path) -> None:
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)


def build(work: Path, python: Path, version: str) -> tuple[Path, Path, str]:
    stage, signed = work / "stage", work / "signed"
    repo = APP.parent.parent
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, timeout=20).decode("ascii").strip()
    source = work / "source.zip"
    subprocess.run(["git", "archive", "--format=zip", f"--output={source}", revision, "tools/alture-jarvis"],
                   cwd=repo, check=True, timeout=150)
    subprocess.run([str(WIN / "tar.exe"), "-xf", source, "-C", work], check=True, timeout=150)
    checkout = work / "tools" / "alture-jarvis"
    modules = APP / "ui" / "node_modules"
    if not modules.is_dir():
        raise OSError("시험판을 구울 기존 ui/node_modules가 없습니다.")
    junction = checkout / "ui" / "node_modules"
    env = {**os.environ, "SONJARI_MSIX_TARGET_DIR": str(work / "target"),
           "JARVIS_DATA_DIR": str(work / "build-data"), "CARGO_BUILD_JOBS": "4"}
    junction_env = {**env, "SONJARI_GATE_NODE_LINK": str(junction), "SONJARI_GATE_NODE_TARGET": str(modules)}
    subprocess.run([str(POWERSHELL), "-NoProfile", "-Command",
                    "New-Item -ItemType Junction -Path $env:SONJARI_GATE_NODE_LINK "
                    "-Target $env:SONJARI_GATE_NODE_TARGET -ErrorAction Stop | Out-Null"],
                   env=junction_env, check=True, timeout=30)
    try:
        ps(checkout / "packaging/msix/build_app_package.ps1", "-Stage", str(stage), "-Version", version,
           "-VenvPython", str(python), timeout=2700, env=env)
    finally:
        os.rmdir(junction)
    ps("sign_test_package.ps1", "-Msix", str(stage / PACKAGE), "-OutDir", str(signed), timeout=180)
    return signed / PACKAGE, signed / CERT, revision


def run_makeappx(exe: Path, operation: str, args: list[str | Path], work: Path) -> None:
    log = work / f"makeappx-{operation}.log"
    with log.open("wb") as stream:
        process = subprocess.run([exe, operation, *args], stdout=stream, stderr=subprocess.STDOUT, timeout=180)
    if process.returncode:
        with log.open("rb") as stream:
            stream.seek(max(log.stat().st_size - 1200, 0))
            tail = stream.read().decode("utf-8", errors="replace").strip()
        raise OSError(f"MakeAppx {operation} 실패 ({process.returncode}): {tail}")


def broken_package(package: Path, work: Path) -> tuple[Path, Path]:
    sdk = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10" / "bin"
    makeappx = next(iter(sorted(sdk.glob("*/x64/makeappx.exe"), reverse=True)), None)
    if not makeappx:
        raise OSError("고장 표본을 만들 Windows SDK의 makeappx.exe가 없습니다.")
    loose = work / "broken"
    run_makeappx(makeappx, "unpack", ["/p", package, "/d", loose, "/o"], work)
    entry = loose / BACKEND_ENTRY
    if not entry.is_file():
        raise ValueError("동봉 백엔드 시작 파일을 찾을 수 없습니다.")
    entry.write_text(NEGATIVE_ENTRY + "\n", encoding="utf-8")
    for name in ("AppxSignature.p7x", "AppxBlockMap.xml", "[Content_Types].xml", "AppxMetadata/CodeIntegrity.cat"):
        (loose / name).unlink(missing_ok=True)
    unsigned, signed = work / PACKAGE, work / "broken-signed"
    run_makeappx(makeappx, "pack", ["/d", loose, "/p", unsigned, "/o"], work)
    ps("sign_test_package.ps1", "-Msix", str(unsigned), "-OutDir", str(signed), timeout=180)
    signed_package = signed / PACKAGE
    with zipfile.ZipFile(signed_package) as bundle:
        if bundle.read(BACKEND_ENTRY).decode("utf-8").splitlines() != [NEGATIVE_ENTRY]:
            raise ValueError("서명된 고장 표본에서 강제 종료 시작 코드를 확인하지 못했습니다.")
    return signed_package, signed / CERT


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package", type=Path, help="서명된 시험판 MSIX. 생략하면 현재 커밋에서 시험판을 굽습니다.")
    ap.add_argument("--cert", type=Path, help="시험 인증서. 기본은 MSIX 옆의 Ontelic-test-signing.cer입니다.")
    ap.add_argument("--old-package", type=Path, help="같은 시험판 ID, 새 판보다 낮은 버전의 서명된 MSIX")
    ap.add_argument("--old-cert", type=Path)
    ap.add_argument("--version", default="0.4.77.0", help="새로 굽는 시험판 버전")
    ap.add_argument("--python", type=Path, default=DEFAULT_PYTHON)
    ap.add_argument("--results-dir", type=Path, default=HERE / "sandbox_gate_results")
    ap.add_argument("--scenario", choices=[s.key for s in SCENARIOS], action="append",
                    help="개별 진단만 실행합니다. 빠진 필수 시나리오는 관문을 통과할 수 없습니다.")
    ap.add_argument("--negative-control", action="store_true", help="별도 고장 MSIX를 만들어 초기 실행을 실패시키는 확인")
    args = ap.parse_args(argv)
    started = time.monotonic()
    recorded = (args.results_dir / datetime.now().strftime("%Y%m%d-%H%M%S-%f")).resolve()
    recorded.mkdir(parents=True)
    print(recorded, flush=True)
    rows = {}
    scenarios = SCENARIOS[:1] if args.negative_control else SCENARIOS
    try:
        with serial_gate(), tempfile.TemporaryDirectory(prefix="sonjari-msix-gate-") as tmp:
            if running_ids() or clients():
                raise OSError("이미 실행 중인 샌드박스가 있습니다.")
            work = Path(tmp)
            revision = None
            if args.package:
                package, cert = args.package.resolve(), (args.cert or args.package.with_name(CERT)).resolve()
            else:
                package, cert, revision = build(work, args.python.resolve(), args.version)
            _, _, version = manifest(package)
            if args.negative_control:
                package, cert = broken_package(package, work)
                manifest(package)
            if not cert.is_file():
                raise OSError("시험판의 공개 인증서(.cer)를 찾을 수 없습니다.")
            old_reason = "같은 시험판 ID의 서명된 옛 MSIX와 공개 인증서를 --old-package 및 --old-cert로 공급해야 합니다."
            old_cert = None
            if args.old_package:
                try:
                    if manifest(args.old_package)[2] >= version:
                        raise ValueError("옛 시험판 버전이 새 시험판보다 낮아야 합니다.")
                    old_cert = args.old_cert or args.old_package.with_name(CERT)
                    if not old_cert.is_file():
                        raise ValueError("옛 시험판의 공개 인증서가 없습니다.")
                except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
                    old_reason = str(exc)
                    old_cert = None
            with package.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            (recorded / "package.json").write_text(json.dumps({"version": version, "sha256": digest,
                "source_revision": revision, "negative": args.negative_control,
                "backend_entry": BACKEND_ENTRY if args.negative_control else None}),
                encoding="utf-8")
            inputs = work / "input"
            inputs.mkdir()
            for name in ("sandbox_gate_guest.ps1", "sandbox_gate_win32.cs"):
                shutil.copyfile(HERE / name, inputs / name)
            stage_input(package, inputs / "current.msix")
            shutil.copyfile(cert, inputs / "current.cer")
            if old_cert:
                stage_input(args.old_package, inputs / "old.msix")
                shutil.copyfile(old_cert, inputs / "old.cer")
            for scenario in scenarios:
                if args.scenario and scenario.key not in args.scenario:
                    rows[scenario.key] = result(scenario.key, "unmeasurable", "개별 진단에서 선택되지 않음")
                elif scenario.key == "update" and not old_cert:
                    rows[scenario.key] = result(scenario.key, "unmeasurable", old_reason)
                else:
                    outputs = work / scenario.key
                    outputs.mkdir()
                    rows[scenario.key] = run_scenario(scenario, inputs, outputs, recorded)
                row = rows[scenario.key]
                print(f'{scenario.key} {LABELS[row["status"]]} {row["reason"]}', flush=True)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        for scenario in scenarios:
            rows.setdefault(scenario.key, result(scenario.key, "unmeasurable", str(exc)))
    ordered = list(rows.values())
    if args.negative_control and ordered[0]["status"] == "pass":
        ordered[0]["status"] = "fail"
        ordered[0]["reason"] = "고장 표본이 백엔드 점검을 통과했습니다. 관문을 신뢰할 수 없습니다."
    for row in ordered:
        (recorded / (row["scenario"] + ".json")).write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = markdown(ordered, time.monotonic() - started)
    (recorded / "summary.md").write_text(summary, encoding="utf-8")
    print(summary, flush=True)
    return exit_code(ordered)


if __name__ == "__main__":
    raise SystemExit(main())
