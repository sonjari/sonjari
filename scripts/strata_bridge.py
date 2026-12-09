"""Strata 다리 실행 껍데기 (2026-12-09).

본체는 `src/alture_jarvis/ollama_bridge.py` 다 — 제품 엔진(`engine_bridge.codec`)이 같은 변환 코드를 쓰므로
스토어 · 맥 판에 실리는 패키지 안으로 옮겼다(12-09: 손님 판에 이 파일이 없어 엔진 다리가 못 떴다).
이 껍데기는 개발 PC 의 Strata 켜기(`strata_runtime.bridge_command`)와 옛 시험이 부르는 경로를 그대로 지킨다.
본체를 이 모듈의 이름 공간에서 그대로 실행하므로, 이 파일을 불러 값을 바꾸는 시험도 예전처럼 듣는다.
"""
from pathlib import Path as _Path

_BODY = _Path(__file__).resolve().parents[1] / "src" / "alture_jarvis" / "ollama_bridge.py"
exec(compile(_BODY.read_text(encoding="utf-8"), str(_BODY), "exec"))