"""화면 그림 한 장의 시간 어림은 **새로 덧붙은 토큰**의 읽기 속도로 한다 (2026-11-27 맥 기록).

맥 `agent_page_view` 23번이 모두 est_sec 0.06 이었다. `model_calls.jsonl` 의 `prompt_tokens` 는 캐시에서 꺼낸 앞부분까지 든 전체
토큰(93,105)인데 `prefill_sec` 은 새로 읽은 몫(0.47초)뿐이라, 나누면 평소 속도가 27,005토큰/초로 부풀었다(PC 27B 도 22,189 → 0.07초).
앞 부르기에 이어 붙인 줄에서 늘어난 토큰 ÷ 시간으로 세면 맥 27B 670 · PC 27B 713 → 2.26 · 2.12초(PC 실측 장당 1.3~2.3초).
"""

from __future__ import annotations

import json
from pathlib import Path

from alture_jarvis.gpu_pressure import usual_new_token_rate, usual_prefill_rate
from alture_jarvis.page_view import page_view_sec

MODEL = "t-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf"


def _write(tmp_path: Path, rows: list[dict]) -> Path:
    (tmp_path / "model_calls.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return tmp_path


def _cached_run(start_tokens: int = 80_000, steps: int = 8, added: int = 1_400, seconds: float = 2.0) -> list[dict]:
    """한 판의 걸음들 — 걸음마다 앞 메시지를 그대로 두고(캐시) `added` 토큰이 붙어 `seconds` 초에 읽힌다."""
    rows = []
    messages = 10
    tokens = start_tokens
    for i in range(steps):
        rows.append({
            "model": MODEL, "messages": messages, "prev_messages": messages - 2 if i else 0,
            "prefix_kept": messages - 2 if i else 0, "prompt_tokens": tokens,
            "prefill_sec": 40.0 if i == 0 else seconds, "load_sec": 0.02,
        })
        messages += 2
        tokens += added
    return rows


def test_new_token_rate_ignores_the_cached_prefix(tmp_path: Path) -> None:
    data = _write(tmp_path, _cached_run())
    rate = usual_new_token_rate(data, MODEL)
    assert rate is not None and abs(rate - 700) < 1, rate
    # 그림 한 장 어림은 초 단위다 — 0.06초 같은 값이 나오면 안 된다.
    sec = page_view_sec(rate)
    assert sec is not None and 1.5 <= sec <= 3.0, sec


def test_the_old_whole_prompt_rate_is_what_inflated_it(tmp_path: Path) -> None:
    # 같은 기록을 전체 토큰 ÷ 시간으로 세면 수만 토큰/초 — 0.06초 꼴의 원인(그 함수는 첫 글자 늦음 판정용이라 그대로 둔다).
    data = _write(tmp_path, _cached_run())
    assert usual_prefill_rate(data, MODEL) > 20_000


def test_rows_that_did_not_keep_the_prefix_are_not_used(tmp_path: Path) -> None:
    rows = _cached_run()
    for row in rows:
        row["prefix_kept"] = 0  # 앞을 다시 읽은 부르기 — 늘어난 토큰이 새로 읽은 몫이 아니다
    assert usual_new_token_rate(_write(tmp_path, rows), MODEL) is None


def test_other_models_rows_do_not_mix(tmp_path: Path) -> None:
    rows = _cached_run()
    rows.insert(3, {"model": "other", "messages": 99, "prompt_tokens": 5, "prefill_sec": 9.0})
    rate = usual_new_token_rate(_write(tmp_path, rows), MODEL)
    assert rate is not None and abs(rate - 700) < 1


def test_too_few_rows_is_unknown(tmp_path: Path) -> None:
    assert usual_new_token_rate(_write(tmp_path, _cached_run(steps=3)), MODEL) is None
    assert usual_new_token_rate(tmp_path / "nowhere", MODEL) is None
