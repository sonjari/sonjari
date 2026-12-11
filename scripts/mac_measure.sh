#!/bin/bash
# 맥에서 실행하는 앞부분 비교와 슬롯 저장·복원 측정.
set -eu
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec "${PYTHON_BIN:-.venv/bin/python}" scripts/mac_measure.py "$@"
