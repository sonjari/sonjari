"""Keep the selected window when Ollama can generate with a CPU spill."""
from pathlib import Path

from alture_jarvis.config import JarvisConfig
from alture_jarvis.model_setup import SetupService, read_selection


class Rig:
    """창 크기에 따라 GPU 에 올라가는 몫이 다른 PC."""

    def __init__(self, share_by_ctx):
        self.share_by_ctx = share_by_ctx
        self.calls = []
        self.current = ("", 0)

    def post(self, url, body, timeout):
        self.calls.append(dict(body))
        if body.get("keep_alive") == 0:
            self.current = ("", 0)
            return {}
        self.current = (body["model"], int((body.get("options") or {}).get("num_ctx") or 0))
        return {"response": "1, 2, 3", "eval_count": 64, "eval_duration": 1_000_000_000}

    def get(self, url):
        model, ctx = self.current
        if url.endswith("/api/tags"):
            return {"models": [{"name": "qwen3.6:35b-a3b"}]}
        share = self.share_by_ctx.get(ctx, 1.0)
        return {"models": [{"name": model, "size": 10000, "size_vram": int(10000 * share)}] if model else []}

    def stream(self, url, body):
        yield {"status": "success"}


def _service(tmp_path, rig):
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    config.model_roles = {"chat": "qwen3.8:27b-mtp-q4_K_M", "vision": "qwen3.8:27b-mtp-q4_K_M"}
    events = []
    service = SetupService(config, post=rig.post, get=rig.get, stream=rig.stream,
                           publish=lambda e, p: events.append((e, p)))
    return service, events


def _tried(rig):
    return [(c["model"], c["options"]["num_ctx"]) for c in rig.calls if c.get("prompt") and c.get("keep_alive") != 0]


def test_128k_spills_and_keeps_the_selected_window(tmp_path: Path) -> None:
    rig = Rig({131072: 0.925, 65536: 1.0})
    setup, _ = _service(tmp_path, rig)
    result = setup.apply_tag("qwen3.6:35b-a3b", 131072)
    assert result["ok"], result
    saved = read_selection(setup.config.data_dir)
    assert (saved["chat_model"], saved["num_ctx"]) == ("qwen3.6:35b-a3b", 131072)
    assert _tried(rig) == [("qwen3.6:35b-a3b", 131072)]
    assert result["spill"]["gpu_share"] == 0.925


def test_fully_offloaded_smaller_windows_do_not_replace_the_requested_window(tmp_path: Path) -> None:
    rig = Rig({131072: 0.8, 65536: 0.95, 32768: 1.0})
    setup, _ = _service(tmp_path, rig)
    assert setup.apply_tag("qwen3.6:35b-a3b", 131072)["ok"]
    assert read_selection(setup.config.data_dir)["num_ctx"] == 131072


def test_a_fitting_window_is_not_touched(tmp_path: Path) -> None:
    rig = Rig({})
    setup, _ = _service(tmp_path, rig)
    assert setup.apply_tag("qwen3.6:35b-a3b", 65536)["ok"]
    assert _tried(rig) == [("qwen3.6:35b-a3b", 65536)]


def test_heavy_cpu_spill_still_applies_the_requested_model(tmp_path: Path) -> None:
    rig = Rig({131072: 0.5, 65536: 0.6, 32768: 0.7})
    setup, events = _service(tmp_path, rig)
    result = setup.apply_tag("qwen3.6:35b-a3b", 131072)
    assert result["ok"] and result["spill"]["gpu_share"] == 0.5
    assert read_selection(setup.config.data_dir)["chat_model"] == "qwen3.6:35b-a3b"
    assert any(e == "setup_model_applied" for e, _ in events)


def test_a_failed_switch_warms_the_previous_model_back(tmp_path: Path) -> None:
    """실패하면 옛 모델을 도로 올린다 — 안 그러면 다음 질문이 70~90초 기다린다(09-29 밤 네 번)."""
    import threading

    rig = Rig({131072: 0.5, 65536: 0.6, 32768: 0.7})
    setup, _ = _service(tmp_path, rig)
    def no_memory(url, body, timeout):
        if body.get("prompt"):
            raise RuntimeError("model requires more system memory than is available")
        return rig.post(url, body, timeout)

    setup._post = no_memory
    assert setup.apply_tag("qwen3.6:35b-a3b", 131072)["error"] == "model_out_of_memory"

    for thread in threading.enumerate():
        if thread.name == "setup-rewarm-previous":
            thread.join(5)
    rewarm = [c for c in rig.calls if c.get("model") == "qwen3.8:27b-mtp-q4_K_M" and c.get("prompt") == ""]
    assert rewarm and rewarm[-1]["keep_alive"] == setup.config.ollama_keep_alive
    assert rig.current[0] == "qwen3.8:27b-mtp-q4_K_M"


def test_one_empty_ps_read_is_not_a_failure(tmp_path: Path) -> None:
    """★ 2026-09-30: 3.8 이 생성까지 했는데 바로 뒤 `/api/ps` 가 비어 `gpu_measurement_unavailable` 로 세 번 거절됐다.
    상한 재기처럼 다시 읽어야 한다 — 한 번 비었다고 교체를 버리지 않는다."""
    rig = Rig({32768: 1.0})
    empty_reads = {"left": 1}
    real_get = rig.get

    def flaky_get(url):
        if url.endswith("/api/ps") and empty_reads["left"]:
            empty_reads["left"] -= 1
            return {"models": []}
        return real_get(url)

    rig.get = flaky_get
    setup, _ = _service(tmp_path, rig)
    setup._reread_sec = 0
    result = setup.apply_tag("qwen3.6:35b-a3b", 32768)

    assert result["ok"], result
    assert read_selection(setup.config.data_dir)["chat_model"] == "qwen3.6:35b-a3b"
