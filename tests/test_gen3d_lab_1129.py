"""3D 팩 초고도화 1차(설계 docs/설계_3D팩초고도화_2026-11-29.ko.md) — 클로드가 먼저 쓴 시험. 구현은 아스트라.

1. 토큰 효율 기본값: 코드가 「눈이 필요하다」(needs_eye)고 판정할 때만 클로드에 그림을 준다 · 준 양을 센다(host_view_cost).
2. 카드 임대: 같은 카드를 두 작업이 잡지 않는다 · 죽은 주인의 임대는 무효.
3. 램 실측: 윈도우에서 굽는 동안 남은 램 최저값을 영수증에 · 「어림 8,000MiB」 대신 실측 기록을 남긴다.

이 시험은 아스트라가 고치지 않는다(고칠 일이 있으면 클로드에게 보고).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from test_gen3d_1114 import _Config, _Packs, _cube, _FakeProcess, _platform_runner, _ready_dirs, _runner, _wait  # noqa: F401
from test_gen3d_1114 import FIXTURES  # noqa: F401

from alture_jarvis.gen3d import eyes, gpu_lease
from alture_jarvis.gen3d.memory import pick_gpu
from alture_jarvis.gen3d.runner import Gen3DRunner
from alture_jarvis.gen3d_tools import Gen3DTools


# ── 1. needs_eye — 코드 판정이 다 통과하면 그림을 안 본다 · 모르면 본다 ──────────────────

def _done_receipt(**over: Any) -> dict[str, Any]:
    receipt = {"did": "3D 초안 1개 · 512", "files": {"glb": "x.glb"}, "measured": {"faces": 12, "watertight": True},
               "printable": {"ok": True, "why": []}, "not_done": [], "model": {"name": "trellis2", "res": 512}}
    receipt.update(over)
    return receipt


def test_all_checks_pass_means_no_eye_needed() -> None:
    verdict = eyes.needs_eye(_done_receipt())
    assert verdict["needed"] is False
    assert verdict["why"], "안 봐도 되는 까닭도 한 줄"


@pytest.mark.parametrize("over, word", [
    ({"printable": {"ok": False, "why": ["바닥이 좁다"]}}, "출력"),
    ({"not_done": ["색칠이 512 로 떨어졌다"]}, "못 한"),
    ({"measured": {"faces": 12, "color": {"ok": False}}}, "색"),
    ({"eye_request": True}, "요청"),
])
def test_a_doubtful_receipt_needs_an_eye(over: dict[str, Any], word: str) -> None:
    verdict = eyes.needs_eye(_done_receipt(**over))
    assert verdict["needed"] is True
    assert any(word in why for why in verdict["why"]), verdict


def test_unknown_means_look() -> None:
    receipt = _done_receipt()
    receipt.pop("printable")
    assert eyes.needs_eye(receipt)["needed"] is True  # 모르면 본다(설계 §7-1)


def test_no_receipt_means_nothing_to_look_at() -> None:
    assert eyes.needs_eye(None)["needed"] is False
    assert eyes.needs_eye({})["needed"] is False


def test_view_cost_counts_pixels_and_estimates_tokens(tmp_path: Path) -> None:
    from PIL import Image
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    Image.new("RGB", (750, 100)).save(a)   # 100 토큰
    Image.new("RGB", (300, 250)).save(b)   # 100 토큰
    cost = eyes.view_cost([str(a), str(b), str(tmp_path / "없음.png")])
    assert cost["images"] == 2 and cost["px"] == 75_000 + 75_000
    assert cost["tokens_est"] == 200
    assert "짐작" in cost["basis"]


# ── 1-2. 도구 문: gen_3d_views 는 눈이 필요 없으면 그림 경로를 안 준다 ──────────────────

class _StubRunner:
    def __init__(self, receipt: dict[str, Any] | None, sheet: Path) -> None:
        self.receipt, self.sheet, self.view_calls = receipt, sheet, []

    def get(self, job_id: str) -> dict[str, Any] | None:
        return {"job_id": job_id, "state": "done", "stage": None, "stages": [], "receipt": self.receipt, "error": None}

    def views(self, job_id: str, **kwargs: Any) -> dict[str, Any]:
        self.view_calls.append(kwargs)
        return {"job_id": job_id, "source": "model", "file": str(self.sheet)}


def _tools(tmp_path: Path, receipt: dict[str, Any] | None) -> tuple[Gen3DTools, _StubRunner]:
    from PIL import Image
    sheet = tmp_path / "sheet.png"
    Image.new("RGB", (1500, 500)).save(sheet)  # 1,000 토큰
    tools = Gen3DTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs(True))
    stub = _StubRunner(receipt, sheet)
    tools.runner = stub
    return tools, stub


def test_views_are_skipped_when_no_eye_is_needed(tmp_path: Path) -> None:
    tools, stub = _tools(tmp_path, _done_receipt())
    out = tools.gen_3d_views({"job_id": "g3_x"})
    assert out["ok"] is True and out.get("skipped") is True
    assert "file" not in out, "볼 필요 없으면 그림 경로를 주지 않는다(안내문 대신 도구가 막음)"
    assert out["needs_eye"]["needed"] is False
    assert stub.view_calls == [], "그림을 굽지도 않는다"


def test_views_come_with_their_cost_when_needed_or_forced(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path, _done_receipt(not_done=["바닥 확인"]))
    out = tools.gen_3d_views({"job_id": "g3_x"})
    assert out["ok"] is True and out.get("file")
    assert out["view_cost"]["tokens_est"] == 1000
    (tmp_path / "f").mkdir(exist_ok=True)
    forced_tools, _ = _tools(tmp_path / "f", _done_receipt())
    forced = forced_tools.gen_3d_views({"job_id": "g3_x", "force_view": True})
    assert forced.get("file") and forced["view_cost"]["images"] == 1


def test_status_reports_needs_eye_and_what_claude_has_seen(tmp_path: Path) -> None:
    tools, _ = _tools(tmp_path, _done_receipt(not_done=["바닥 확인"]))
    tools.gen_3d_views({"job_id": "g3_x"})
    tools.gen_3d_views({"job_id": "g3_x", "force_view": True})
    status = tools.gen_3d_status({"job_id": "g3_x"})
    assert status["needs_eye"]["needed"] is True
    assert status["host_view_cost"]["images"] == 2 and status["host_view_cost"]["tokens_est"] == 2000


# ── 2. 카드 임대 ─────────────────────────────────────────────────────────

def test_lease_acquire_list_release(tmp_path: Path) -> None:
    lease = gpu_lease.acquire(tmp_path, 1, what="gen3d g3_a")
    assert gpu_lease.leased(tmp_path) == {1}
    gpu_lease.release(lease)
    assert gpu_lease.leased(tmp_path) == set()


def test_a_dead_owner_does_not_hold_the_card(tmp_path: Path) -> None:
    # 끝난 프로세스의 PID 로 임대 파일을 남긴다 — 비정상 종료 흉내
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True, check=True)
    dead_pid = int(done.stdout.strip())
    (tmp_path / "gpu_0.json").write_text(json.dumps({"index": 0, "pid": dead_pid, "what": "죽은 주인", "started": 0}), encoding="utf-8")
    assert gpu_lease.leased(tmp_path) == set()


def test_pick_skips_leased_cards() -> None:
    cards = [{"index": 0, "name": "3090", "free_mib": 5000, "total_mib": 24576},
             {"index": 1, "name": "3060", "free_mib": 11000, "total_mib": 12288}]
    assert pick_gpu(cards)["index"] == 1
    assert pick_gpu(cards, leased={1})["index"] == 0
    assert pick_gpu(cards, leased={0, 1}) is None


def test_the_runner_holds_a_lease_while_baking_and_lets_go(tmp_path: Path) -> None:
    image = tmp_path / "ship.png"
    image.write_bytes(b"png")
    lease_dir = tmp_path / "leases"
    seen: list[set[int]] = []
    bin_dir, models = _ready_dirs(tmp_path)
    log = (FIXTURES / "ship_color_512.log.txt").read_bytes()

    def popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        seen.append(gpu_lease.leased(lease_dir))
        return _FakeProcess(cmd, log, _cube(), 0)

    runner = Gen3DRunner(tmp_path / "out", bin_dir, models, popen=popen, vram_probe=lambda gpu: 2000, poll_sec=0.01,
                         lease_dir=lease_dir)
    found = _wait(runner, runner.submit(image, res=512, gpu=1))
    assert found["state"] == "done", found
    assert seen and seen[0] == {1}, "굽는 동안 그 카드를 임대해 둔다"
    assert gpu_lease.leased(lease_dir) == set(), "끝나면 놓는다"


def test_the_runner_picks_around_a_card_someone_else_leased(tmp_path: Path) -> None:
    image = tmp_path / "ship.png"
    image.write_bytes(b"png")
    lease_dir = tmp_path / "leases"
    other = gpu_lease.acquire(lease_dir, 1, what="영상 팩(다른 작업)")
    cards = [{"index": 0, "name": "3090", "free_mib": 5000, "total_mib": 24576},
             {"index": 1, "name": "3060", "free_mib": 11000, "total_mib": 12288}]
    bin_dir, models = _ready_dirs(tmp_path)
    log = (FIXTURES / "ship_color_512.log.txt").read_bytes()
    runner = Gen3DRunner(tmp_path / "out", bin_dir, models, popen=lambda cmd, **kw: _FakeProcess(cmd, log, _cube(), 0),
                         vram_probe=lambda gpu: 2000, poll_sec=0.01, lease_dir=lease_dir,
                         gpu_picker=lambda leased=frozenset(): pick_gpu(cards, leased=leased))
    found = _wait(runner, runner.submit(image, res=512))
    gpu_lease.release(other)
    assert found["state"] == "done", found
    assert found["receipt"]["measured"]["gpu_pick"]["index"] == 0, "다른 작업이 쥔 3060 을 피해 3090 으로"


# ── 3. 램 실측 ─────────────────────────────────────────────────────────

def test_windows_receipt_records_the_lowest_free_ram_while_baking(tmp_path: Path) -> None:
    image = tmp_path / "ship.png"
    image.write_bytes(b"png")
    runner = _platform_runner(tmp_path, "win32", frees=[30000, 30000, 26000, 21000, 24000])
    found = _wait(runner, runner.submit(image, res=512, gpu=1))
    assert found["state"] == "done", found
    measured = found["receipt"]["measured"]
    assert measured["ram_free_min_mib"] is not None and measured["ram_free_before_mib"] is not None
    assert measured["ram_used_mib"] == measured["ram_free_before_mib"] - measured["ram_free_min_mib"]
    assert measured["ram_used_mib"] > 0


def test_each_bake_appends_a_need_record(tmp_path: Path) -> None:
    image = tmp_path / "ship.png"
    image.write_bytes(b"png")
    runner = _platform_runner(tmp_path, "win32", frees=[30000, 30000, 26000, 21000, 24000])
    _wait(runner, runner.submit(image, res=512, gpu=1))
    log = tmp_path / "out" / "need_log.jsonl"
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rows and rows[-1]["res"] == 512 and rows[-1]["ram_used_mib"] > 0
    assert set(rows[-1]) >= {"model", "res", "ram_used_mib", "vram_peak_mib", "vram_base_mib", "gpu", "at"}


# ── 2차(클로드 교차 검토에서 나온 것) ────────────────────────────────────────

def test_a_lease_older_than_the_longest_bake_expires_even_if_the_pid_is_alive(tmp_path: Path) -> None:
    # 윈도우는 죽은 프로세스의 번호를 다른 프로그램에 다시 준다 — 번호만 보면 그 카드가 영영 「사용 중」이 된다.
    from alture_jarvis.gen3d.runner import RUN_TIMEOUT_SEC
    import time as _time
    old_ns = _time.time_ns() - int((RUN_TIMEOUT_SEC * 2) * 1e9)
    (tmp_path / "gpu_1.json").write_text(json.dumps({"index": 1, "pid": os.getpid(), "what": "옛 판", "started": old_ns}), encoding="utf-8")
    assert gpu_lease.leased(tmp_path) == set()
    fresh = gpu_lease.acquire(tmp_path, 0, what="새 판")
    assert gpu_lease.leased(tmp_path) == {0}
    gpu_lease.release(fresh)


def test_what_claude_saw_reaches_the_stage_receipt(tmp_path: Path) -> None:
    # 무대(화면)는 러너의 판 기록을 받는다 — 도구가 센 「Claude 로 간 그림」이 거기까지 가야 화면 장부가 그린다.
    image = tmp_path / "ship.png"
    image.write_bytes(b"png")
    runner = _runner(tmp_path)
    job_id = runner.submit(image, res=512, gpu=1)
    found = _wait(runner, job_id)
    assert found["state"] == "done", found
    runner.note_view_cost(job_id, {"images": 2, "px": 150_000, "tokens_est": 200})
    receipt = runner.get(job_id)["receipt"]
    assert receipt["host_view_cost"] == {"images": 2, "px": 150_000, "tokens_est": 200}
    runner.note_view_cost(job_id, {"images": 1, "px": 75_000, "tokens_est": 100})
    assert runner.get(job_id)["receipt"]["host_view_cost"]["images"] == 3, "판마다 더한다"


def test_the_tool_hands_its_view_cost_to_the_runner(tmp_path: Path) -> None:
    tools, stub = _tools(tmp_path, _done_receipt(not_done=["바닥 확인"]))
    noted: list = []
    stub.note_view_cost = lambda job_id, cost: noted.append((job_id, cost))  # type: ignore[attr-defined]
    tools.gen_3d_views({"job_id": "g3_x"})
    assert noted and noted[0][0] == "g3_x" and noted[0][1]["images"] == 1
