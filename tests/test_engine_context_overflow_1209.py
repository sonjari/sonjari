"""엔진이 「창을 넘쳤다」고 거절하면 하네스가 한 번 접고 다시 부른다 (2026-12-09).

운영 판 f7dcc30e(PC · Qwen4 엔진 · 창 100,000): 엔진 다리가 「새로 읽은 몫」만 알려(706토큰 등) 하네스가 글자 예산을
128,531 → 306,283자로 넓혔다. 접기가 한 번도 안 일어났고 실제 99,063토큰에서 창을 넘어 7걸음째
`ollama_400: {"error": "engine request failed"}` 로 끝났다. Ollama 는 넘치면 앞을 잘라 조용히 이어 가지만 llama.cpp 는 400 으로 끊는다.

뿌리(다리가 전체 크기를 알림)는 `test_llama_engine_w1` 이 지키고, 여기서는 그래도 넘쳤을 때의 안전망을 본다.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from alture_jarvis.agent import _context_overflow
from alture_jarvis.transcript import transcript_chars

from test_transcript_budget_follows_the_real_prompt_1011 import _agent, _call, _conversation, _job

_LLAMA_OVERFLOW = (
    'ollama_400: {"error": "engine request failed: {\\"error\\":{\\"code\\":400,\\"message\\":'
    '\\"the request exceeds the available context size, try increasing it\\",\\"type\\":\\"exceed_context_size_error\\"}}"}'
    " (model=qwen4-35b-a3b)"
)


@pytest.mark.parametrize("text", [
    _LLAMA_OVERFLOW,
    'api_400: {"error": {"message": "prompt is too long: 210000 tokens > 200000 maximum"}}',
    "ollama_413: context length exceeded",
])
def test_overflow_refusals_are_recognised(text: str) -> None:
    assert _context_overflow(RuntimeError(text))


@pytest.mark.parametrize("text", [
    'ollama_400: {"error": "engine request failed"}',                     # 까닭 없는 옛 다리 답 — 넘침인지 모른다
    "ollama_404: {\"error\":\"model 'qwen4-35b-a3b' not found\"}",
    "ollama_500: llama runner process has terminated: context canceled",  # 500 은 거절이 아니다
    "timed out reading the context size",                                  # 시간 초과 · 상태 코드 없음
])
def test_other_failures_are_not_overflow(text: str) -> None:
    assert not _context_overflow(RuntimeError(text))


class _Overflowing:
    """첫 `fail` 번은 창 넘침으로 거절하고, 그다음부터 답한다."""

    def __init__(self, fail: int, error: str = _LLAMA_OVERFLOW) -> None:
        self.fail, self.error, self.sent = fail, error, []

    def chat_messages(self, messages, **kwargs):  # noqa: ANN001, ANN003, ANN201
        self.sent.append([dict(item) for item in messages])
        if len(self.sent) <= self.fail:
            raise RuntimeError(self.error)
        return {"role": "assistant", "content": "다음 걸음", "_metrics": {"prompt_eval_count": 1_000}}


def _rig(tmp_path: Path, model: _Overflowing):
    agent, _, store = _agent(tmp_path, [])
    agent.ollama = model
    return agent, store


def _overflow_records(tmp_path: Path) -> list[str]:
    import sqlite3

    with sqlite3.connect(tmp_path / "jarvis.db") as connection:
        return [row[0] for row in connection.execute(
            "select payload_json from audit_log where event = 'agent_context_overflow_refolded'")]


def test_an_overflow_folds_once_and_retries(tmp_path: Path) -> None:
    model = _Overflowing(fail=1)
    agent, store = _rig(tmp_path, model)
    job = _job(store)
    messages = _conversation(6)

    _call(agent, messages, job)

    assert len(model.sent) == 2, "한 번 거절당하고 한 번 다시 불렀다"
    assert transcript_chars(model.sent[1]) < transcript_chars(model.sent[0]), "다시 부를 때는 접어서 적게 보낸다"
    assert len(_overflow_records(tmp_path)) == 1, "접고 다시 부른 사실이 기록에 남는다"

    _call(agent, messages, job)
    assert transcript_chars(model.sent[2]) <= transcript_chars(model.sent[1]) + 200, "그 판의 다음 걸음도 묶인 예산을 넘지 않는다"


def test_a_second_overflow_is_not_retried_forever(tmp_path: Path) -> None:
    model = _Overflowing(fail=99)
    agent, store = _rig(tmp_path, model)
    with pytest.raises(RuntimeError, match="exceeds the available context"):
        _call(agent, _conversation(6), _job(store))
    assert len(model.sent) == 2, "다시 부르기는 한 번뿐이다"


def test_other_errors_are_raised_without_a_retry(tmp_path: Path) -> None:
    model = _Overflowing(fail=1, error='ollama_400: {"error": "engine request failed"}')
    agent, store = _rig(tmp_path, model)
    with pytest.raises(RuntimeError):
        _call(agent, _conversation(6), _job(store))
    assert len(model.sent) == 1 and not _overflow_records(tmp_path)
