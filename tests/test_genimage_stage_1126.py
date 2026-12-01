"""그림 무대 「현상」(11-26) — 걸음마다 미리보기 · `genimage_stage` 사건 · 파일 문 · 단추 셋 · 대기 무대에서 그리기.

설계 `docs/설계_그림무대_현상_2026-11-26.ko.md`. 실제 sd-cli 대신 가짜 실행(미리보기 파일 · 완성 그림을 쓴다).
"""
from __future__ import annotations

import base64
import contextlib
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alture_jarvis.genimage import commands
from alture_jarvis.genimage.runner import PREVIEW_NAME, GenImageError, ImageRunner, PreviewWatch

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


@pytest.fixture(autouse=True)
def _no_slot(monkeypatch):
    import alture_jarvis.pack_ram as pr

    @contextlib.contextmanager
    def slot(*a, **k):
        yield {"busy_wait_sec": 0.0}

    monkeypatch.setattr(pr, "heavy_slot", slot)


def _files(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for name in ("flux-2-klein-4b-Q8_0.gguf", "Qwen3-4B-Q8_0.gguf", "full_encoder_small_decoder.safetensors"):
        (root / name).write_bytes(b"x")


def _runner(tmp_path: Path, *, knows_preview: bool = True, rc: int = 0, said: str = "") -> tuple[ImageRunner, list]:
    _files(tmp_path / "models")
    bins = tmp_path / "bin"
    bins.mkdir(exist_ok=True)
    (bins / "sd-cli.exe").write_bytes(b"x")
    calls: list = []

    def run(cmd, **kw):
        calls.append(cmd)
        if "--preview" in cmd and not knows_preview:
            return SimpleNamespace(returncode=1, stdout="Usage: sd-cli [options]", stderr="")
        if "--preview" in cmd:
            pattern = cmd[cmd.index("--preview-path") + 1]
            for i in range(commands.STEPS):
                Path(pattern % i).write_bytes(PNG + bytes([i]))
        if rc == 0:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(PNG)
        return SimpleNamespace(returncode=rc, stdout=said, stderr="")

    r = ImageRunner(tmp_path / "out", [bins], [tmp_path / "models"], gpus=lambda: [{"index": 0, "free_mib": 9000}],
                    run=run, memory_probe=lambda: {"free_mib": 60000})
    return r, calls


# ── 명령줄 ─────────────────────────────────────────────────────────────

def test_preview_args_sit_after_measured_line_and_before_refs(tmp_path):
    _files(tmp_path / "m")
    from alture_jarvis.genimage.runner import find_files

    files = find_files([tmp_path / "m"])
    cmd = commands.build(tmp_path / "sd.exe", files, prompt="P", out=tmp_path / "o.png", refs=[tmp_path / "a.png"],
                         preview=tmp_path / "p" / PREVIEW_NAME)
    i = cmd.index("--preview")
    assert cmd[i:i + 6] == ["--preview", "proj", "--preview-path", str(tmp_path / "p" / PREVIEW_NAME), "--preview-interval", "1"]
    assert cmd[i - 1] == "--offload-to-cpu" and cmd.index("-r") > i
    # 미리보기를 안 주면 실측 줄 그대로(옛 시험 `test_command_matches_measured_line` 과 같은 뜻)
    assert "--preview" not in commands.build(tmp_path / "sd.exe", files, prompt="P", out=tmp_path / "o.png")


# ── 미리보기 지켜보기 ──────────────────────────────────────────────────

def test_watch_waits_until_a_preview_stops_growing_and_keeps_order(tmp_path):
    seen: list = []
    w = PreviewWatch(tmp_path, lambda step, name: seen.append((step, name)), poll_sec=99)
    (tmp_path / (PREVIEW_NAME % 0)).write_bytes(b"ab")
    (tmp_path / (PREVIEW_NAME % 2)).write_bytes(b"cd")   # 2 가 1 보다 먼저 보여도
    w.poll()
    assert seen == []                                   # 처음 본 크기는 아직 「쓰는 중」일 수 있다
    (tmp_path / (PREVIEW_NAME % 0)).write_bytes(b"abcd")  # 자라는 중
    w.poll()
    assert seen == []
    w.poll()                                            # 두 번 같은 크기 → 한 걸음
    assert seen == [(1, "step_000.png")]
    w.poll()
    assert seen == [(1, "step_000.png")]                # 1(step_001) 이 없으니 2 는 아직
    (tmp_path / (PREVIEW_NAME % 1)).write_bytes(b"")    # 빈 파일은 걸음이 아니다
    w.poll(final=True)
    assert seen == [(1, "step_000.png")]
    (tmp_path / (PREVIEW_NAME % 1)).write_bytes(b"x")
    w.poll(final=True)                                  # 프로세스가 끝나면 남은 것은 다 쓰인 것
    assert seen == [(1, "step_000.png"), (2, "step_001.png"), (3, "step_002.png")]


# ── 굽기 → 사건 ────────────────────────────────────────────────────────

def test_generate_reports_every_step_then_done(tmp_path):
    r, calls = _runner(tmp_path)
    rows: list = []
    out = r.generate("a fox", seed=5, on_progress=rows.append)
    assert out["ok"] and out["preview"] == "proj" and out["gen_id"] == Path(out["image"]).parent.name
    states = [row["state"] for row in rows]
    assert states == ["loading", "drawing", "drawing", "drawing", "drawing", "done"]
    assert [row["step"] for row in rows if row["state"] == "drawing"] == [1, 2, 3, 4]
    assert rows[1]["preview"] == "step_000.png" and rows[-1]["image"] == Path(out["image"]).name
    assert all(row["total"] == commands.STEPS and row["gen_id"] == out["gen_id"] for row in rows)
    assert rows[-1]["width"] == rows[-1]["height"] == 1024 and rows[-1]["model"] == commands.MODEL_LABEL
    assert rows[-1]["prompt"] == "a fox" and rows[-1]["preview_on"] is True
    # 미리보기 파일은 판 폴더 안 preview/ 에
    assert (Path(out["image"]).parent / "preview" / "step_003.png").is_file()


def test_without_listener_no_preview_is_asked(tmp_path):
    # 뮤비 장면 첫 그림(genvideo) 처럼 무대가 없는 굽기는 실측 줄 그대로
    r, calls = _runner(tmp_path)
    out = r.generate("a fox", seed=5)
    assert out["ok"] and "--preview" not in calls[0] and out["preview"] is None


def test_old_sd_cli_without_preview_bakes_again_without_it(tmp_path):
    r, calls = _runner(tmp_path, knows_preview=False)
    rows: list = []
    out = r.generate("a fox", seed=5, on_progress=rows.append)
    assert out["ok"] and len(calls) == 2 and "--preview" in calls[0] and "--preview" not in calls[1]
    assert out["preview"] is None and rows[-1]["state"] == "done" and rows[-1]["preview_on"] is False
    assert not [row for row in rows if row["state"] == "drawing"]   # 가짜 걸음 그림은 없다


def test_a_real_failure_is_not_baked_twice(tmp_path):
    r, calls = _runner(tmp_path, rc=3, said="CUDA error: out of memory")
    rows: list = []
    out = r.generate("a fox", seed=5, on_progress=rows.append)
    assert out["ok"] is False and len(calls) == 1 and rows[-1]["state"] == "failed" and "sd_cli_failed" in rows[-1]["error"]


# ── 도구 · 화면 문 ─────────────────────────────────────────────────────

def _tools(tmp_path: Path, **kw):
    from alture_jarvis.genimage_tools import GenImageTools

    tools = GenImageTools(SimpleNamespace(), lambda raw: Path(raw))
    tools._runner, calls = _runner(tmp_path, **kw)
    sent: list = []
    tools.publish = lambda name, payload: sent.append((name, payload))
    tools.downloads_dir = lambda: tmp_path / "Downloads"
    return tools, sent, calls


def _wait_idle(tools, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if not tools._ui_busy:
            return
        time.sleep(0.02)
    raise AssertionError("그림이 안 끝남")


def test_model_tool_sends_stage_events_to_its_own_job(tmp_path):
    tools, sent, _ = _tools(tmp_path)
    out = tools.gen_image({"prompt": "a fox", "seed": 1, "__job_id": "job-42"})
    assert out["ok"]
    assert {name for name, _ in sent} == {"genimage_stage"}
    assert {payload["job_id"] for _, payload in sent} == {"job-42"}
    # 판 없이(클로드가 MCP 로 바로) 부르면 그림 판 번호로
    sent.clear()
    out = tools.gen_image({"prompt": "a fox", "seed": 2})
    assert {payload["job_id"] for _, payload in sent} == {f"genimage:{out['gen_id']}"}


def test_file_door_only_opens_files_inside_that_take(tmp_path):
    tools, _, _ = _tools(tmp_path)
    out = tools.gen_image({"prompt": "a fox", "seed": 1})
    gid, name = out["gen_id"], Path(out["image"]).name
    assert tools.file_for(gid, name) == Path(out["image"]).resolve()
    assert tools.file_for(gid, "step_002.png") is not None          # preview/ 안
    (tmp_path / "out" / "secret.png").write_bytes(PNG)
    (tmp_path / "out" / "_refs").mkdir(exist_ok=True)
    (tmp_path / "out" / "_refs" / "ref_1.png").write_bytes(PNG)   # 그림 판이 아닌 폴더(참고 사진 자리)는 문 밖
    assert tools.file_for("_refs", "ref_1.png") is None
    (tmp_path / "out" / gid / "receipt.png").write_bytes(PNG)
    for bad_id, bad_name in [(gid, "../secret.png"), (gid, "..\\secret.png"), (gid, "preview/step_000.png"),
                             (gid, "receipt.json"), (gid, "nope.png"), ("../out", name), ("_refs", name),
                             ("img_1_2_3", name), (gid + "/..", name), ("", name)]:
        assert tools.file_for(bad_id, bad_name) is None, (bad_id, bad_name)
    assert tools.file_for(gid, "receipt.png") is not None           # 반대쪽: 그 판 폴더 안 그림은 연다


def test_download_copies_without_overwriting(tmp_path):
    tools, _, _ = _tools(tmp_path)
    out = tools.gen_image({"prompt": "a fox", "seed": 1, "name": "fox"})
    first = tools.download(out["gen_id"])
    second = tools.download(out["gen_id"])
    assert first["name"] == "fox_s1.png" and second["name"] == "fox_s1 (2).png"
    assert (tmp_path / "Downloads" / "fox_s1.png").read_bytes() == Path(out["image"]).read_bytes()
    with pytest.raises(FileNotFoundError):
        tools.download("img_20990101_000000_1")


def test_reveal_points_at_the_image(tmp_path, monkeypatch):
    import alture_jarvis.file_open as fo

    tools, _, _ = _tools(tmp_path)
    out = tools.gen_image({"prompt": "a fox", "seed": 1})
    got: list = []
    monkeypatch.setattr(fo, "reveal_file", lambda path, **k: got.append(Path(path)) or True)
    assert tools.reveal(out["gen_id"])["ok"] is True and got == [Path(out["image"]).resolve()]


def test_draw_from_the_waiting_stage(tmp_path):
    tools, sent, calls = _tools(tmp_path)
    ref = base64.b64encode(PNG).decode()
    started = tools.draw({"prompt": "  밤바다 위   등대 ", "shape": "wide", "refs": [{"name": "a.png", "data_base64": ref}],
                          "job_id": "genimage:new-1"})
    assert started["ok"] and started["job_id"] == "genimage:new-1"
    _wait_idle(tools)
    cmd = calls[-1]
    assert cmd[cmd.index("-W") + 1] == "1664" and cmd[cmd.index("-H") + 1] == "960"
    ref_path = Path(cmd[cmd.index("-r") + 1])
    assert ref_path.read_bytes() == PNG and ref_path.parent.parent == (tmp_path / "out" / "_refs")
    assert cmd[cmd.index("-p") + 1] == "밤바다 위 등대"
    assert sent[-1][1]["state"] == "done" and {p["job_id"] for _, p in sent} == {"genimage:new-1"}


@pytest.mark.parametrize("body, why", [
    ({"prompt": "", "shape": "square", "job_id": "genimage:1"}, "적어"),
    ({"prompt": "x", "shape": "huge", "job_id": "genimage:1"}, "shape"),
    ({"prompt": "x", "shape": "square", "job_id": "../../x"}, "job_id"),
    ({"prompt": "x", "shape": "square", "job_id": "genimage:1", "refs": [{"data_base64": base64.b64encode(b"MZ" * 9).decode()}]}, "PNG"),
    ({"prompt": "x", "shape": "square", "job_id": "genimage:1", "refs": [{"data_base64": "!!"}]}, "읽지"),
    ({"prompt": "x", "shape": "square", "job_id": "genimage:1", "refs": [{"data_base64": base64.b64encode(PNG).decode()}] * 4}, "3장"),
])
def test_draw_refuses_bad_requests(tmp_path, body, why):
    tools, _, calls = _tools(tmp_path)
    with pytest.raises(ValueError, match=why):
        tools.draw(body)
    assert calls == []


def test_one_ui_drawing_at_a_time(tmp_path):
    tools, _, _ = _tools(tmp_path)
    gate = threading.Event()
    original = tools._runner.generate
    tools._runner.generate = lambda *a, **k: (gate.wait(5), original(*a, **k))[1]
    tools.draw({"prompt": "a", "shape": "square", "job_id": "genimage:1"})
    with pytest.raises(GenImageError, match="busy"):
        tools.draw({"prompt": "b", "shape": "square", "job_id": "genimage:1"})
    gate.set()
    _wait_idle(tools)
    assert tools.draw({"prompt": "c", "shape": "square", "job_id": "genimage:1"})["ok"]
    _wait_idle(tools)


def test_redo_keeps_prompt_size_refs_and_changes_seed(tmp_path):
    tools, sent, calls = _tools(tmp_path)
    tools.draw({"prompt": "lighthouse", "shape": "tall", "job_id": "genimage:1",
                "refs": [{"data_base64": base64.b64encode(PNG).decode()}]})
    _wait_idle(tools)
    first = sent[-1][1]
    tools.redo(first["gen_id"], "genimage:1")
    _wait_idle(tools)
    again = sent[-1][1]
    a, b = calls[-2], calls[-1]
    for flag in ("-W", "-H", "-r", "-p"):
        assert a[a.index(flag) + 1] == b[b.index(flag) + 1], flag
    assert again["state"] == "done" and again["gen_id"] != first["gen_id"]
    with pytest.raises(FileNotFoundError):
        tools.redo("img_20990101_000000_1", "genimage:1")


def test_api_routes(tmp_path):
    from fastapi.testclient import TestClient

    from alture_jarvis.api import create_app
    from alture_jarvis.config import JarvisConfig

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="test-token", camera_enabled=False, vision_enabled=False, voice_enabled=False,
                          tts_enabled=False, packs_dir=tmp_path / "packs")
    app = create_app(config, start_services=False)
    runtime = app.state.jarvis
    assert runtime.genimage_tools.publish is not None                # runtime 이 사건 길을 꽂았다
    runtime.genimage_tools._runner, _ = _runner(tmp_path)
    runtime.genimage_tools.downloads_dir = lambda: tmp_path / "Downloads"
    auth = {"X-JARVIS-TOKEN": "test-token"}
    with TestClient(app) as client:
        assert client.post("/v1/genimage/draw", json={"prompt": "x", "job_id": "genimage:1"}).status_code == 401
        assert client.post("/v1/genimage/draw", json={"prompt": "", "job_id": "genimage:1"}, headers=auth).status_code == 400
        assert client.post("/v1/genimage/draw", json={"prompt": "fox", "job_id": "genimage:1"}, headers=auth).json()["ok"]
        _wait_idle(runtime.genimage_tools)
        rows = list(runtime.genimage_tools._runner.out_root.glob("img_*"))
        gid = rows[0].name
        name = json.loads((rows[0] / "receipt.json").read_text(encoding="utf-8"))["image"]
        got = client.get(f"/v1/genimage/{gid}/file/{Path(name).name}", headers=auth)
        assert got.status_code == 200 and got.headers["content-type"] == "image/png"
        for bad in ["receipt.json", "..%2Freceipt.json", "%2E%2E"]:
            assert client.get(f"/v1/genimage/{gid}/file/{bad}", headers=auth).status_code == 404, bad
        assert client.post(f"/v1/genimage/{gid}/download", headers=auth).json()["ok"]
        assert client.post("/v1/genimage/img_20990101_000000_1/download", headers=auth).status_code == 404
        assert client.post(f"/v1/genimage/{gid}/redo", json={"job_id": "genimage:1"}, headers=auth).json()["ok"]
        _wait_idle(runtime.genimage_tools)
