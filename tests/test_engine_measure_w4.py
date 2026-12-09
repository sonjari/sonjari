"""Offline tests for the 8098 measurement driver."""
import importlib.util
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import time
from unittest.mock import Mock

import pytest
from test_llama_engine_w1 import serving


@pytest.mark.parametrize(("answer", "expected"), [
    ("손자리", True),
    ("기록에 등장하는 도우미 이름은 **“손자리”**입니다.", True),
    ("**답: 손자리** — 작업 기록에 등장합니다.", True),
    ("도우미 이름은 **손다리**입니다. 원문에 '손자리'가 보입니다.", False),
    ("이름은 손자리입니다. 다른 문장에서는 이름은 손다리입니다.", False),
    ("손자리는 사용자의 PC에서 도구를 씁니다.", False),
    ("이름은 손자리가 아닙니다.", False),
    ("본문에는 “도우미 이름은 손자리입니다.”라고 쓰여 있지만 정답은 손다리입니다.", False),
    ("본문에는 “도우미 이름은 손다리입니다.”라고 쓰여 있지만 정답은 손자리입니다.", True),
    ("손자리라고 합니다", True),
    ("손자리입니다!", True),
    ("손자리입니다😊", True),
    ("손_자리", False),
    ("", False),
])
def test_helper_name_scores_the_answer_not_a_source_mention(driver, answer, expected):
    assert driver.correct_helper_name(answer) is expected


@pytest.fixture
def driver():
    path = Path(__file__).resolve().parents[1] / "scripts" / "measure_engine_w4.py"
    spec = importlib.util.spec_from_file_location("w4", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_window_and_single_axis(driver, tmp_path):
    configs = driver.matrix()
    base = configs["base"]
    for key, case in configs.items():
        assert sum(base[field] != case[field] for field in base) == int(key != "base")
        args = driver.argv(case, tmp_path)
        assert args[args.index("--port") + 1] == "8098"
        assert args[args.index("-c") + 1] == "262144"
        assert "--cache-reuse" not in args
    assert set(c["slots"] for c in configs.values()) == {1, 2, 3, 4}


def test_marker_wrong_home_and_cleanup(driver, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(driver, "account_home", lambda: tmp_path, raising=False)
    with pytest.raises(RuntimeError), driver.heartbeat(tmp_path / "wrong"):
        pytest.fail("entered with wrong marker directory")
    folder = tmp_path / ".sonjari" / "heavy"
    with pytest.raises(KeyError), driver.heartbeat(folder, interval=.02) as marker:
        mtime = marker.stat().st_mtime_ns
        time.sleep(.10)
        assert marker.stat().st_mtime_ns > mtime
        raise KeyError("stop")
    assert not list(folder.iterdir())


def test_inherited_home_cannot_impersonate_watchdog_user(driver, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(driver, "account_home", lambda: tmp_path / "different", raising=False)
    with pytest.raises(RuntimeError), driver.heartbeat(tmp_path / ".sonjari" / "heavy"):
        pytest.fail("accepted a different Windows account")


def test_timed_workload_pairs_identical_disk_control(driver, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    upstream_requests = []
    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            if self.path.startswith("/slots/"):
                saved = cache / "engine_slots" / req["filename"]
                if self.path.endswith("=save"):
                    saved.write_bytes(b"state")
                else:
                    assert saved.read_bytes() == b"state"
                self.wfile.write(b'{"n_saved": 99, "n_restored": 99}')
                return
            upstream_requests.append(req)
            for frame in [{"choices":[{"delta":{"content":"ok"}}]},
                          {"choices":[{"delta":{},"finish_reason":"stop"}],
                           "timings":{"prompt_n":1000,"cache_n":60000,"prompt_ms":50,"predicted_per_second":87}}]:
                self.wfile.write(b"data: " + json.dumps(frame).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
    front = {"system":{"role":"system", "content":"data " * 2500},
             "options":{}, "think":False, "tools":[{"type":"function","function":{"name":"local_edit_spreadsheet"}}]}
    monkeypatch.setattr(driver.eb.shutil, "disk_usage", lambda p: Mock(free=32 * 1024**3))
    with serving(Upstream) as url:
        monkeypatch.setattr(driver, "NATIVE", url)
        case = driver.matrix()["base"]
        bridge = driver.TrialBridge(case, cache, tmp_path)
        turns = driver.workload(case, bridge, tmp_path, front, 1)
    assert upstream_requests[-1] == upstream_requests[-2]
    assert turns[-1]["restored"] > 0 and turns[-2]["restore_s"] == 0
    assert driver.summarize(turns)["long_both"]


def test_stop_before_each_launch_and_no_launch_on_dirty_card(driver, monkeypatch):
    calls = []
    monkeypatch.setattr(driver.subprocess, "run", lambda *a, **kw: calls.append(a[0]))
    monkeypatch.setattr(driver, "gpu_info", lambda: ("GPU-fake", 1536))
    with pytest.raises(RuntimeError, match="1024"):
        driver.clear_card(lambda: None, timeout=0)
    assert len(calls) == 1 and calls[0][1:] == ["stop", driver.OLLAMA_MODEL]


def test_summarize_keeps_cold_switch_and_long_both_ways(driver):
    rows = [dict(key=k, phase=phase, first_chunk_s=t, total_tokens=n, gen_tps=90,
                 queue_s=0, save_s=0, restore_s=0, prefill_s=.3)
            for k, phase, t, n in [("A","first",8,21000),("B","first",7,22000),
                                    ("A","switch",.8,60200),("B","switch",.9,60100)]]
    result = driver.summarize(rows)
    assert result["median"] == 3.95 and result["p90"] == 8
    assert result["switch_max"] == 7 and result["repeat_p90"] == .9
    assert result["long_both"]
    assert not driver.summarize(rows[:-1])["long_both"]


def test_guard_detects_orphan_and_low_ram(driver, tmp_path):
    log = tmp_path / "watchdog.log"
    log.write_bytes(b"orphan: old\n")
    offset = log.stat().st_size
    assert driver.watchdog_offset(log, offset) == offset
    with log.open("ab") as f:
        f.write(b"orphan: new\n")
    with pytest.raises(RuntimeError, match="orphan"):
        driver.watchdog_offset(log, offset)
    with pytest.raises(RuntimeError, match="RAM"):
        driver.require_ram(5.9 * 1024**3)


def test_quality_rejects_wrong_extra_or_missing_digits(driver):
    assert driver.exact_needles(["4719", "8352", "2608"])
    assert not driver.exact_needles(["4719 or 2608", "8352", "2608"])
    assert not driver.exact_needles(["4719", "8352"])


def test_marker_is_checked_before_ollama_stop(driver, monkeypatch):
    stop = Mock()
    monkeypatch.setattr(driver.subprocess, "run", stop)
    def expired():
        raise RuntimeError("heartbeat")
    with pytest.raises(RuntimeError, match="heartbeat"):
        driver.clear_card(expired)
    stop.assert_not_called()

