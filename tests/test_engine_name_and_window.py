"""No real engine, watchdog or GPU is used in these design checks."""

import json
import sqlite3
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import measure_engine_name_and_window as bench


@pytest.mark.parametrize(
    ("state", "active"), [("queued", True), ("running", True), ("completed", False)]
)
def test_monitor_confirms_queue_after_http_timeout(tmp_path, state, active):
    db = tmp_path / "jobs.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE jobs (status TEXT)")
        conn.execute("INSERT INTO jobs VALUES (?)", (state,))

    def delayed(_):
        raise TimeoutError("HTTP status delayed")

    assert bench.foreground_jobs(delayed, db) == (
        active,
        "local_store_after_http_delay",
    )


@pytest.mark.parametrize("interrupted", [False, True])
def test_maintenance_removes_own_heartbeat_before_restoring_product(
    tmp_path, monkeypatch, interrupted
):
    events = []

    @contextmanager
    def heartbeat(_):
        events.append("heartbeat-on")
        try:
            yield tmp_path / "marker"
        finally:
            events.append("heartbeat-off")

    class Lease:
        def __init__(self, _):
            pass

        def acquire(self):
            events.append("lease-on")

        def restore(self):
            events.append("lease-off")

    monkeypatch.setattr(bench.w4, "heartbeat", heartbeat)
    monkeypatch.setattr(bench.er, "CardLease", Lease)
    monkeypatch.setattr(bench, "idle", lambda _: True)
    monkeypatch.setattr(bench, "restore_engine", lambda *_: events.append("product-on"))
    expected = pytest.raises(LookupError) if interrupted else nullcontext()
    with (
        expected,
        bench.maintenance(tmp_path, lambda *_: events.append("product-off"), {}),
    ):
        if interrupted:
            raise LookupError("fixture")
    assert events == [
        "heartbeat-on",
        "product-off",
        "lease-on",
        "lease-off",
        "heartbeat-off",
        "product-on",
    ]


def test_paired_seeds_preserve_historical_prompt_and_sampling(tmp_path, monkeypatch):
    requests = []

    def reply(url, body, **_):
        requests.append(body)
        return {"choices": [{"message": {"content": "도우미 이름은 손자리입니다."}}]}

    monkeypatch.setattr(bench, "request", reply)
    bench.names(tmp_path, "IQ3")
    rows = [
        json.loads(x)
        for x in (tmp_path / "answers.jsonl").read_text(encoding="utf8").splitlines()
    ]
    assert [r["seed"] for r in rows if r["temperature"] == 1.0] == list(
        range(12050, 12060)
    )
    assert [r["seed"] for r in rows if r["temperature"] == 0.7] == list(
        range(12050, 12060)
    )
    assert [r["temperature"] for r in rows[:4]] == [1.0, 0.7, 0.7, 1.0]
    assert all(r["correct"] for r in rows)
    assert all(
        q["messages"][0]["content"].count(bench.RECORD) == 600
        and q["max_tokens"] == 200
        for q in requests
    )


def test_historical_long_prompt_and_wrong_needle_remain_visible(tmp_path, monkeypatch):
    prompts = []

    def reply(url, body, **_):
        prompts.append(body["messages"][0]["content"])
        return {
            "choices": [
                {
                    "message": {
                        "content": ("4719", "8352 is the result", "2608")[
                            len(prompts) - 1
                        ]
                    }
                }
            ]
        }

    monkeypatch.setattr(bench, "request", reply)
    bench.needles(tmp_path)
    rows = [
        json.loads(x)
        for x in (tmp_path / "needles.jsonl").read_text(encoding="utf8").splitlines()
    ]
    assert [r["exact"] for r in rows] == [True, False, True]
    assert len({p.split("\n질문:")[0] for p in prompts}) == 1
    records = 460000 // 30
    for row in rows:
        before = prompts[0].split(row["expected"])[0]
        assert before.count(bench.RECORD) == records * row["depth_pct"] // 100
