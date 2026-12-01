"""-I -S 자식에서 호스트 검사기만 로드한다. 확장에 기인한 실행 시도는 동작 전에 중단한다."""
import json
import site
import sys
from pathlib import Path


def main():
    root = Path(sys.argv[1])
    paths = json.loads(sys.argv[2])
    if not sys.flags.isolated or not sys.flags.no_site:
        raise RuntimeError("격리된 시험 인터프리터가 필요합니다.")
    sys.path.extend(p for p in paths if not Path(p).is_relative_to(root))
    observed = []
    inspecting = False

    def deny(kind):
        observed.append(kind)
        raise RuntimeError("audit: " + kind)

    def audit(event, args):
        if event in ("subprocess.Popen", "_winapi.CreateProcess", "os.system", "os.exec",
                     "os.spawn", "os.posix_spawn", "os.fork", "os.startfile", "os.startfile/2"):
            deny("process")
        if event == "exec" and (inspecting or Path(args[0].co_filename).is_relative_to(root)):
            deny("bytecode")
        if event == "import" and len(args) > 1 and args[1] and Path(args[1]).is_relative_to(root):
            deny("import")

    def profile(frame, event, arg):
        if event != "call":
            return
        fn = frame.f_code.co_name
        mod = frame.f_globals.get("__name__", "")
        if mod == "site" and fn in ("addsitedir", "addpackage"):
            deny("pth")
        if mod in ("_frozen_importlib_external", "importlib._bootstrap_external"):
            loader = frame.f_locals.get("self")
            if fn in ("get_code", "exec_module") and Path(getattr(loader, "path", "")).is_relative_to(root):
                deny("bytecode")

    sys.addaudithook(audit)
    sys.setprofile(profile)
    controls = []
    # audit 음성 대조에는 이벤트만 발행한다. 표본 코드 실행·프로세스 생성은 0회다.
    probes = (lambda: sys.audit("exec", compile("pass", str(root / "sample.py"), "exec")),
              lambda: site.addsitedir(str(root.parent / "absent-control")),
              lambda: sys.audit("subprocess.Popen", None, None, None, None))
    for probe in probes:
        try:
            probe()
        except RuntimeError:
            controls.extend(observed)
            observed.clear()
            # CPython은 예외를 발생시킨 프로파일 함수를 해제한다.
            sys.setprofile(profile)
        else:
            raise AssertionError("실행 감시가 대조 신호를 놓쳤습니다.")

    from alture_jarvis.extension_check import inspect_extension

    inspecting = True
    report = inspect_extension(root)
    inspecting = False
    sys.setprofile(None)
    print(json.dumps({"status": report["status"], "observed": observed, "controls": controls}))


if __name__ == "__main__":
    main()
