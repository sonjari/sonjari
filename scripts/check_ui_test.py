"""손자리 맡긴 코드 일의 통과 명령 — 화면(vitest) 시험 하나 + 타입 검사. 지금 폴더 = 저장소 뿌리.

손자리 작업 가지에는 node_modules 가 없어(git 밖) 본 저장소 것을 연결(정션)해 쓴다. 쓰는 법:
  python tools/alture-jarvis/scripts/check_ui_test.py src/workspace/EngineSection.behavior.test.tsx
"""
import os
import subprocess
import sys
from pathlib import Path

ui = Path.cwd() / "tools" / "alture-jarvis" / "ui"
modules = ui / "node_modules"
if not modules.exists():
    main = Path(r"C:\work\monorepo\tools\alture-jarvis\ui\node_modules")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(modules), str(main)], check=True, capture_output=True)
npx = "npx.cmd" if os.name == "nt" else "npx"
tests = sys.argv[1:] or ["src/workspace/EngineSection.behavior.test.tsx"]
steps = ([npx, "vitest", "run", *tests], [npx, "tsc", "--noEmit", "-p", "."])
for step in steps:
    code = subprocess.run(step, cwd=ui).returncode
    if code:
        sys.exit(code)
