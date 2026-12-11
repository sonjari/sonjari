"""11-26 밤 개발 PC 실물에서 나온 그림 굽기 네 갈래.

1. 자리 판정이 두 군데서 갈림 — 러너는 모델을 찾아 띄웠는데 받기 카드는 「없다 · 받을까요」(`runner.locate` 한 곳으로).
2. 「그림 모델을 올리는 중」만 280초 — 진행 없음 감시(`ImageRunner._watched`) · 실행기 순위 「보통」으로(`lift_to_normal`).
3. 모델이 없으면 그리기 **전에** 채팅 안 「받을까요?」 카드(`gen_image` 동적 등급 L2 + 카드 칸).
4. 굽는 동안 언어 모델을 도로 올리는 길(노는 시간 일 · 예열 · 데우기 · 점검 · 워치독 상태칸)을 한 문(`heavy_busy`)으로 막고,
   끝나면 한 번만 다시 올린다.

양방향: 「있는데 없다」 · 「없는데 있다」 반례를 둘 다 넣는다. 고침을 빼면 떨어지는지는 보고서에 적었다.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alture_jarvis import pack_ram
from alture_jarvis.genimage import commands
from alture_jarvis.genimage import fetch
from alture_jarvis.genimage.runner import GenImageError, ImageRunner, locate
from alture_jarvis.models import RiskLevel
from alture_jarvis.pack_models import READY_FILE, ModelFetcher, _fingerprint


# ── 공통: 개발 PC 꼴의 자리 ───────────────────────────────────────────────

class _Config:
    def __init__(self, tmp: Path, *, pack_root: Path | None = None) -> None:
        self.data_dir = tmp / "data"
        self.pack_files_dir = str(pack_root) if pack_root else ""
        self.genimage_models_dir = ""
        self.genvideo_bin_dir = ""
        self.genvideo_models_dir = ""
        self.genvideo_ltx_dir = ""
        self.model_mirror = ""
        self.data_dir.mkdir(parents=True, exist_ok=True)


def _video_runner(root: Path) -> None:
    """영상 팩이 받아 둔 실행기 · CUDA 런타임(개발 PC: D:/SonjariPacks/tools/genvideo/sdcpp · sdcpp-cudart)."""
    (root / "tools" / "genvideo" / "sdcpp").mkdir(parents=True, exist_ok=True)
    (root / "tools" / "genvideo" / "sdcpp" / "sd-cli.exe").write_bytes(b"x")
    (root / "tools" / "genvideo" / "sdcpp-cudart").mkdir(parents=True, exist_ok=True)
    (root / "tools" / "genvideo" / "sdcpp-cudart" / "cudart64_12.dll").write_bytes(b"x")


def _three(folder: Path, vae: str = "flux2-vae.safetensors") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("flux-2-klein-4b-Q8_0.gguf", "Qwen3-4B-Q8_0.gguf", vae):
        (folder / name).write_bytes(b"x")


def _status(config: Any) -> dict[str, Any]:
    f = ModelFetcher(fetch.BuiltinModels(), Path(config.data_dir), root=config.pack_files_dir or None,
                     free_bytes=lambda _p: 10**12, platform=("win", "x64"),
                     configured=fetch.configured_finder(config, platform="win32"))
    return f.status(fetch.PACK_ID)


def _runner_ready(config: Any) -> bool:
    from alture_jarvis.genimage_tools import make_image_runner

    return bool(make_image_runner(config, Path(config.data_dir) / "out").ready()["ok"])


@pytest.fixture(autouse=True)
def _windows(monkeypatch):
    import alture_jarvis.genvideo.commands as vc
    import alture_jarvis.genimage.fetch as fm

    monkeypatch.setattr(vc.sys, "platform", "win32")
    monkeypatch.setattr(fm.sys, "platform", "win32")


# ── 1. 자리 판정 한 곳 ─────────────────────────────────────────────────

def test_hand_placed_models_in_data_count_for_runner_and_card_alike(tmp_path):
    """「있는데 없다」 반례 — 11-26 밤 개발 PC 그대로: 팩 파일 자리 따로 · 데이터 폴더 models/genimage 에 손으로 둔 셋.
    옛 판: 러너 ready · 카드 「받을까요」(데이터 폴더를 자기 자리로 보고 통째로 뺐다)."""
    packs = tmp_path / "SonjariPacks"
    config = _Config(tmp_path, pack_root=packs)
    _video_runner(packs)
    _three(Path(config.data_dir) / "models" / "genimage")
    assert _runner_ready(config)
    st = _status(config)
    assert st["all_ready"] and not st["needs_fetch"], [(m["id"], m["state"]) for m in st["models"]]
    assert st["to_download_bytes"] == 0


def test_hand_placed_models_count_when_data_is_the_pack_root(tmp_path):
    """팩 파일 자리를 안 정한 손님(자리 = 데이터 폴더)도 같다 — 칸 폴더(`klein/`)가 아닌 자리에 둔 파일은 「이미 있음」."""
    config = _Config(tmp_path)
    _video_runner(Path(config.data_dir))
    _three(Path(config.data_dir) / "models" / "genimage")
    assert _runner_ready(config) and _status(config)["all_ready"]


def test_half_fetched_file_is_not_ready_for_either(tmp_path):
    """「없는데 있다」 반례 — 받는 중(해시 대조 전 · `.ready.json` 없음) 파일이 칸 폴더에 있다.
    옛 판: 러너는 파일 이름만 보고 ready → 잘린 파일로 굽기."""
    packs = tmp_path / "SonjariPacks"
    config = _Config(tmp_path, pack_root=packs)
    _video_runner(packs)
    for model_id, name in (("klein-4b-q8", "flux-2-klein-4b-Q8_0.gguf"), ("klein-text-q8", "Qwen3-4B-Q8_0.gguf"),
                           ("klein-vae", "full_encoder_small_decoder.safetensors")):
        model = next(m for m in fetch.MODELS if m["id"] == model_id)
        folder = packs / "models" / "genimage" / model["dir"]
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"x")
    assert not _runner_ready(config)
    assert not _status(config)["all_ready"]


def test_fetched_and_verified_files_are_ready_and_used_first(tmp_path):
    """두 벌(받아서 대조 끝난 것 + 손으로 둔 것) — 둘 다 「있음」 · 쓰는 것은 앞 자리(받은 것) 하나. 지우지 않는다."""
    packs = tmp_path / "SonjariPacks"
    config = _Config(tmp_path, pack_root=packs)
    _video_runner(packs)
    _three(Path(config.data_dir) / "models" / "genimage")
    for model_id, name in (("klein-4b-q8", "flux-2-klein-4b-Q8_0.gguf"), ("klein-text-q8", "Qwen3-4B-Q8_0.gguf"),
                           ("klein-vae", "full_encoder_small_decoder.safetensors")):
        model = next(m for m in fetch.MODELS if m["id"] == model_id)
        folder = packs / "models" / "genimage" / model["dir"]
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"x")
        (folder / READY_FILE).write_text(json.dumps({"fingerprint": _fingerprint(model)}), encoding="utf-8")
    found = fetch.locate_for(config, platform="win32")
    assert found["files"]["klein"].parent.parent == packs / "models" / "genimage"
    assert _runner_ready(config) and _status(config)["all_ready"]
    assert (Path(config.data_dir) / "models" / "genimage" / "flux-2-klein-4b-Q8_0.gguf").is_file()  # 남는 벌은 그대로


def test_missing_cuda_runtime_is_missing_for_both(tmp_path):
    """CUDA 런타임이 없으면 둘 다 「없다」(옛 판: 러너는 안 봐서 ready · 카드는 받을까요 — 또 하나의 갈림)."""
    packs = tmp_path / "SonjariPacks"
    config = _Config(tmp_path, pack_root=packs)
    _video_runner(packs)
    (packs / "tools" / "genvideo" / "sdcpp-cudart" / "cudart64_12.dll").unlink()
    _three(Path(config.data_dir) / "models" / "genimage")
    assert not _runner_ready(config)
    st = _status(config)
    rows = {m["id"]: m["state"] for m in st["models"]}
    assert rows["sdcpp-cudart-win"] != "ready" and rows["klein-4b-q8"] == "ready"


def test_nothing_anywhere_is_missing_for_both(tmp_path):
    config = _Config(tmp_path, pack_root=tmp_path / "SonjariPacks")
    assert not _runner_ready(config)
    st = _status(config)
    assert st["needs_fetch"] and st["to_download_bytes"] > 0


# ── 2. 진행 없음 감시 · 순위 올리기 ──────────────────────────────────────

class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Proc:
    """끝나지 않는(또는 n 번 뒤 끝나는) 가짜 과정 — wait 마다 시계를 1초 민다."""

    def __init__(self, clock: _Clock, *, ends_after: int | None = None, out: str = "") -> None:
        self.clock, self.ends_after, self.waits, self.killed = clock, ends_after, 0, False
        self.pid = 4242
        self.stdout = _Stream(out)
        self.stderr = _Stream("")

    def wait(self, timeout: float | None = None) -> int:
        if self.killed:
            return -9
        self.waits += 1
        self.clock.now += 1.0
        if self.ends_after is not None and self.waits >= self.ends_after:
            return 0
        raise subprocess.TimeoutExpired("sd-cli", timeout or 0)

    def kill(self) -> None:
        self.killed = True


class _Stream:
    def __init__(self, text: str) -> None:
        self.text = text

    def read(self, _n: int) -> str:
        text, self.text = self.text, ""
        return text


def _watch_runner(tmp_path: Path, proc: _Proc, activity, clock: _Clock, monkeypatch, lifted: list) -> ImageRunner:
    def fake_lift(p):
        lifted.append(p)
        return {"cpu_class": 32, "memory": 5, "io": 2}

    monkeypatch.setattr(pack_ram, "lift_to_normal", fake_lift)
    return ImageRunner(tmp_path / "out", [], [], popen=lambda *a, **k: proc, activity=activity, stall_sec=120, clock=clock)


def test_silent_frozen_process_is_stopped_with_a_human_reason(tmp_path, monkeypatch):
    clock, lifted = _Clock(), []
    proc = _Proc(clock)
    r = _watch_runner(tmp_path, proc, lambda _pid: (5.0, 1000), clock, monkeypatch, lifted)
    with pytest.raises(GenImageError, match="stalled: 그림 실행기가 1[2-9][0-9]초 동안 아무 진행이 없어"):
        r._watched(["sd-cli"], cwd=".", env={}, preview_dir=None, info={})
    assert proc.killed and lifted == [proc]
    assert 120 <= clock.now <= 125


def test_slow_but_reading_process_is_not_stopped(tmp_path, monkeypatch):
    """반례: 디스크를 계속 읽는(느린 올리기) 판은 멈춤이 아니다 — 11-26 밤 280초 판이 이 꼴이었을 수 있다."""
    clock, lifted = _Clock(), []
    proc = _Proc(clock, ends_after=300)
    reads = iter(range(0, 10**12, 4 << 20))
    r = _watch_runner(tmp_path, proc, lambda _pid: (5.0, next(reads)), clock, monkeypatch, lifted)
    done = r._watched(["sd-cli"], cwd=".", env={}, preview_dir=None, info={})
    assert done.returncode == 0 and not proc.killed


def test_new_preview_steps_count_as_progress(tmp_path, monkeypatch):
    clock, lifted = _Clock(), []
    preview = tmp_path / "preview"
    preview.mkdir()

    class Stepping(_Proc):
        def wait(self, timeout=None):
            if self.waits and self.waits % 60 == 0:
                (preview / f"step_{self.waits:03d}.png").write_bytes(b"p")
            return super().wait(timeout)

    proc = Stepping(clock, ends_after=400)
    r = _watch_runner(tmp_path, proc, lambda _pid: (5.0, 0), clock, monkeypatch, lifted)
    assert r._watched(["sd-cli"], cwd=".", env={}, preview_dir=preview, info={}).returncode == 0


def test_unmeasurable_machine_never_kills_on_silence_alone(tmp_path, monkeypatch):
    """CPU · 디스크를 못 재면(psutil 없음) 침묵만으로 끊지 않는다 — 긴 올리기를 멈춤으로 오인하지 않게."""
    clock, lifted = _Clock(), []
    proc = _Proc(clock, ends_after=400, out="")
    r = _watch_runner(tmp_path, proc, lambda _pid: None, clock, monkeypatch, lifted)
    assert r._watched(["sd-cli"], cwd=".", env={}, preview_dir=None, info={}).returncode == 0


def test_output_is_collected_and_priority_is_reported(tmp_path, monkeypatch):
    clock, lifted = _Clock(), []
    proc = _Proc(clock, ends_after=3, out="[INFO] loading\n")
    info: dict[str, Any] = {}
    r = _watch_runner(tmp_path, proc, lambda _pid: (1.0, 0), clock, monkeypatch, lifted)
    done = r._watched(["sd-cli"], cwd=".", env={}, preview_dir=None, info=info)
    assert "loading" in done.stdout and info["lifted"] == {"cpu_class": 32, "memory": 5, "io": 2}


def test_runner_without_fake_run_uses_the_watched_path(tmp_path, monkeypatch):
    """운영 길(가짜 `run` 없음)은 `_watched`(순위 올리기 + 감시)로 간다 — 옛 판은 `subprocess.run` 으로 본체 순위를 물려받았다."""
    models = tmp_path / "m"
    _three(models, vae="full_encoder_small_decoder.safetensors")
    bins = tmp_path / "bin"
    bins.mkdir()
    (bins / "sd-cli.exe").write_bytes(b"x")
    seen: list = []

    def watched(self, line, **kw):
        seen.append(line)
        Path(line[line.index("-o") + 1]).write_bytes(b"png")
        kw["info"]["lifted"] = {"cpu_class": 32, "memory": 5, "io": 2}
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ImageRunner, "_watched", watched)
    import contextlib

    @contextlib.contextmanager
    def slot(*a, **k):
        yield {"busy_wait_sec": 0.0}

    monkeypatch.setattr(pack_ram, "heavy_slot", slot)
    r = ImageRunner(tmp_path / "out", [bins], [models], gpus=lambda: [{"index": 1, "free_mib": 11000}, {"index": 0, "free_mib": 2000}],
                    memory_probe=lambda: {"free_mib": 60000})
    out = r.generate("a cat", seed=1)
    assert out["ok"] and seen and out["priority"] == {"cpu_class": 32, "memory": 5, "io": 2}


# ── 3. 모델이 없으면 그리기 전에 채팅 안 받기 카드 ─────────────────────────

class _Gateway:
    def __init__(self) -> None:
        self.specs: dict[str, Any] = {}
        self.approval_describers: dict[str, Any] = {}
        self.bypass_still_asks: dict[str, Any] = {}

    def register(self, spec) -> None:
        self.specs[spec.name] = spec


class _Models:
    def __init__(self) -> None:
        self.fetched = 0

    def fits(self, model) -> bool:
        return not str(model.get("platform") or "").startswith("macos")

    def status(self, _pack):
        return {"models": [{"id": "klein-4b-q8", "size": 4300629440, "license": "Apache-2.0", "license_url": "https://x",
                            "state": "missing"},
                           {"id": "sdcpp-metal-mac", "state": "not_for_this_machine"}],
                "to_download_bytes": 9_400_000_000, "disk_needed_bytes": 10**10, "disk_free_bytes": 10**12,
                "disk_ok": True, "root": "D:/SonjariPacks", "state": "idle"}

    def fetch(self, _pack):
        self.fetched += 1
        return {"ok": True, "started": True, "to_download_bytes": 9_400_000_000, "root": "D:/SonjariPacks"}


def _tools(tmp_path: Path, *, ready: bool):
    from alture_jarvis.genimage_tools import GenImageTools

    t = GenImageTools(SimpleNamespace(data_dir=tmp_path, output_dir=tmp_path), lambda raw: Path(raw))
    t._runner = SimpleNamespace(ready=lambda: {"ok": ready, "problems": [] if ready else ["그림 모델 파일이 없다: klein"]},
                                generate=lambda *a, **k: {"ok": True, "drew": True})
    t.models = _Models()
    gw = _Gateway()
    t.register(gw)
    return t, gw


def test_missing_models_raise_the_call_to_a_card_before_drawing(tmp_path):
    t, gw = _tools(tmp_path, ready=False)
    spec = gw.specs["gen_image"]
    assert spec.effective_risk({"prompt": "a lake"}) == RiskLevel.L2       # 사람 카드
    card = gw.approval_describers["gen_image"]({"prompt": "a lake"})
    assert card["kind"] == "genimage_models" and card["download_bytes"] == 9_400_000_000 and card["place"] == "D:/SonjariPacks"
    assert [row["id"] for row in card["rows"]] == ["klein-4b-q8"]          # 다른 기계용 줄은 안 싣는다
    assert gw.bypass_still_asks["gen_image"]({}) is True                    # 권한 무시여도 묻는다
    assert t.active_ollama_tools                                           # 모델이 없어도 목록에 — 부르면 카드
    out = t.gen_image({"prompt": "a lake"})                                # 카드에서 눌렀다 = 받기 동의
    assert out["fetching"] and "models_fetching" in out["error"] and t.models.fetched == 1


def test_ready_models_draw_without_a_card(tmp_path):
    t, gw = _tools(tmp_path, ready=True)
    assert gw.specs["gen_image"].effective_risk({"prompt": "a lake"}) == RiskLevel.L1
    assert gw.approval_describers["gen_image"]({"prompt": "a lake"}) == {}
    assert gw.bypass_still_asks["gen_image"]({}) is False
    assert t.gen_image({"prompt": "a lake"}).get("drew") and t.models.fetched == 0


def test_a_machine_that_cannot_fetch_keeps_the_tool_hidden(tmp_path):
    t, _ = _tools(tmp_path, ready=False)
    t.models = None
    assert t.active_ollama_tools == []
    assert "not_ready" in t.gen_image({"prompt": "x"})["error"]


# ── 4. 굽는 동안 언어 모델을 도로 올리는 길 ─────────────────────────────

def test_background_work_rests_while_baking(tmp_path):
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.ollama import OllamaClient

    client = OllamaClient(JarvisConfig(runtime_root=tmp_path))
    assert client.background_held() is False
    with pack_ram.heavy_work():
        assert client.background_held() is True        # 서기 · 제목 짓기 · 데우기 차례가 다 이 문을 본다
        assert client.background_chat("s", "u", model="m", options={}) is None
        assert client.prime_front("asked")["skipped"] == "heavy_work"
    assert client.background_held() is False


def test_warmup_does_not_load_the_model_while_baking(tmp_path, monkeypatch):
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.ollama import OllamaClient
    import alture_jarvis.ollama as om

    client = OllamaClient(JarvisConfig(runtime_root=tmp_path))
    monkeypatch.setattr(client, "_resident_names", lambda: [])
    posts: list = []

    class Http:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *e): return None
        def post(self, url, json=None):  # noqa: A002
            posts.append(json)
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"load_duration": 0, "total_duration": 0})

    monkeypatch.setattr(om.httpx, "Client", Http)
    monkeypatch.setattr(client, "_make_room_for", lambda *_a: None)
    with pack_ram.heavy_work():
        assert client.warmup()["skipped"] == "heavy_work"
    assert posts == []                                  # 카드 1장: 굽는 중엔 안 올림
    client.warmup()
    assert len(posts) == 1                              # 끝나면 올림


def test_self_check_does_not_measure_the_model_while_baking(tmp_path):
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.events import EventBus
    from alture_jarvis.self_care import SelfCare

    care = SelfCare(JarvisConfig(runtime_root=tmp_path), EventBus(), tts=lambda: None, browser=lambda: None, google=lambda: None)
    with pack_ram.heavy_work():
        organ = care._check_model()
        reload = care._reload_model()
    assert organ["state"] == "unknown" and "굽는 중" in organ["detail"]
    assert reload["skipped"] == "heavy_work"


def _loop_once(self_like: Any, rounds: int = 1) -> None:
    from alture_jarvis.runtime import JarvisRuntime

    waits = iter([False] * rounds + [True])
    self_like._warmup_stop = SimpleNamespace(wait=lambda sec: next(waits))
    JarvisRuntime._front_prime_loop(self_like)


def test_front_prime_off_still_reloads_once_after_an_unload() -> None:
    """앞부분 데우기를 꺼 둔 PC(카드 1장 손님): 굽는 중엔 안 올리고, 끝나면 **한 번만** 다시 올린다."""
    from alture_jarvis.runtime import JarvisState

    calls: list[str] = []
    rt = SimpleNamespace(
        config=SimpleNamespace(front_prime_enabled=False),
        state=SimpleNamespace(snapshot=lambda: SimpleNamespace(state=JarvisState.IDLE)),
        ollama=SimpleNamespace(warmup=lambda: calls.append("warmup")),
        events=SimpleNamespace(publish=lambda *a: None), _front_now=lambda: [],
    )
    pack_ram.take_reprime()
    pack_ram.note_unloaded()
    with pack_ram.heavy_work():
        _loop_once(rt)
    assert calls == []
    _loop_once(rt)
    assert calls == ["warmup"]
    _loop_once(rt)
    assert calls == ["warmup"]


def test_health_reports_heavy_work_for_the_watchdog() -> None:
    from alture_jarvis.ollama import _heavy_busy_safe

    assert _heavy_busy_safe() is False
    with pack_ram.heavy_work():
        assert _heavy_busy_safe() is True


def test_watchdog_script_skips_probing_while_heavy() -> None:
    """워치독(작업 스케줄러 5분)이 `/health` 의 heavy_work 를 읽고 찌르기 전에 쉰다 — 글자로 확인(파워셸은 시험에서 안 돌린다)."""
    script = Path(__file__).resolve().parents[3] / "scripts" / "watchdog_ollama.ps1"
    if not script.is_file():
        pytest.skip("저장소 밖에서 돈다")
    text = script.read_text(encoding="utf-8-sig")
    assert "$h.heavy_work -eq $true" in text and "if ($script:SonjariHeavy)" in text
    check = text[text.index("function Invoke-OllamaWatchdogCheck"):]
    assert check.index("if ($script:SonjariHeavy)") < check.index("if (Test-OllamaServing)")
