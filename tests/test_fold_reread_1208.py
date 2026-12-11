"""접힌 본문 다시 읽기(12-08 · 켬/끔 맞대기 켬 1판 0e65ca43 에서 잡음).

그 판에서 모델은 접힌 본문을 `result://5/0` 들로 되읽으려 했는데 여러 개 읽기(`paths`)가 빈 칸을 돌려줬다
(파일 4개 · 합쳐 125자 · 머리줄만). 하나씩 읽기는 한 번에 4,096자까지만 꺼내 6만 자 본문엔 쓸모가 없었다.
그래서 모델은 레딧 글 셋을 브라우저로 세 번씩 다시 열었다(약 18걸음).
"""
import json
from types import SimpleNamespace

from alture_jarvis import transcript
from alture_jarvis.local_computer import LocalComputerTools
from alture_jarvis.result_budget import ResultFiles


def _local(tmp_path):
    local = object.__new__(LocalComputerTools)
    local.config = SimpleNamespace(data_dir=tmp_path)
    return local


def _stored(tmp_path, step, text):
    files = ResultFiles(tmp_path)
    source = {"ok": True, "result": {"action": "extracted", "text": text}}
    files.for_model("j", step, source, source, 2000, retain=True)
    return files


def test_batch_read_returns_archived_bodies(tmp_path):
    _stored(tmp_path, 5, "첫 글 본문 RTX 4080 9 tok/s " + "가" * 3000)
    _stored(tmp_path, 7, "둘째 글 본문 5070 Ti 135 tok/s " + "나" * 3000)
    got = _local(tmp_path).read_text_file(
        {"paths": ["result://5/0", "result://7/0"], "__job_id": "j", "max_chars": 40000})
    assert "RTX 4080 9 tok/s" in got["content"]
    assert "5070 Ti 135 tok/s" in got["content"]
    assert got["file_count"] == 2


def test_batch_read_points_to_the_rest_of_a_long_body(tmp_path):
    _stored(tmp_path, 5, "가" * 50000 + " 끝 금액 95713")
    got = _local(tmp_path).read_text_file({"paths": ["result://5/0", "result://5/0"], "__job_id": "j"})
    entry = got["files"][0]
    assert entry["ok"] and entry["truncated"] and entry["next"].startswith("result://5/")


def _fold_count(body_chars, reads=13):
    messages = [{"role": "system", "content": "s" * 16000}, {"role": "user", "content": "Inspect."}]
    state, breaks, last = {}, 0, None
    for i in range(reads):
        raw = json.dumps({"path": f"page-{i}", "text": "x" * body_chars}, ensure_ascii=False)
        messages.extend([
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "browser_extract", "arguments": {}}}]},
            {"role": "tool", "tool_name": "browser_extract", "content": raw, "_result_ref": f"result://{i + 1}/0"},
        ])
        bounded = transcript.bounded(messages, max_chars=430000, tool_result_max=40000,
                                     fold_state=state, compact_reads=True)
        state.pop("just_folded", None)
        # 앞부분이 바뀌면 엔진은 처음부터 다시 읽는다 — 접기 기록이 아니라 이걸 센다(예전 규칙으로 떨어지면 기록 없이 바뀐다).
        breaks += last is not None and bounded[:len(last)] != last
        last = bounded
        assert transcript.estimate_tokens(bounded) <= 60000
    return breaks


def test_big_reads_do_not_fold_on_every_step():
    """0e65ca43: 3~4만 자 본문 13개. 최근 셋을 다 남기던 때는 11번 앞부분이 바뀌었다(접기 기록은 0).
    최근 본문을 크기 한도로 남기면 둘에 한 번 꼴로 준다."""
    assert _fold_count(35000) <= 6
    assert _fold_count(11000) <= 1


def test_single_read_gives_a_useful_page(tmp_path):
    _stored(tmp_path, 5, "가" * 30000)
    page = _local(tmp_path).read_text_file({"path": "result://5/0", "__job_id": "j", "max_chars": 14744})
    assert len(page["text"]) >= 12000
