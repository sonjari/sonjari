"""그림 모델(genimage · 11-24) — 실측 줄과 같은 명령 · 3D 용 꼴 · 모델 없으면 거절 · 카드 하나면 글 모델 내림 · 영수증."""
from __future__ import annotations

import contextlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from alture_jarvis.genimage import commands
from alture_jarvis.genimage.runner import GenImageError, ImageRunner


def _files(root: Path) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    out = {"klein": root / "flux-2-klein-4b-Q8_0.gguf", "klein_text": root / "Qwen3-4B-Q8_0.gguf",
           "klein_vae": root / "full_encoder_small_decoder.safetensors"}
    for p in out.values():
        p.write_bytes(b"x")
    return out


def test_command_matches_measured_line(tmp_path):
    # D:\takhi_3d\mat\run_char.ps1 (11-24 · 3060 · 14~24초)의 인자 그대로
    files = _files(tmp_path / "m")
    exe = tmp_path / "sd-cli.exe"
    cmd = commands.build(exe, files, prompt="P", out=tmp_path / "o.png", size=1024, seed=7)
    assert cmd == [str(exe), "--diffusion-model", str(files["klein"]), "--vae", str(files["klein_vae"]),
                   "--llm", str(files["klein_text"]), "--cfg-scale", "1.0", "--steps", "4", "-W", "1024", "-H", "1024",
                   "--seed", "7", "--offload-to-cpu", "-p", "P", "-o", str(tmp_path / "o.png")]


def test_refs_go_before_prompt_and_are_capped(tmp_path):
    files = _files(tmp_path / "m")
    cmd = commands.build(tmp_path / "sd.exe", files, prompt="P", out=tmp_path / "o.png", refs=[tmp_path / "a.png", tmp_path / "b.png"])
    i = cmd.index("-p")
    assert cmd[i - 4:i] == ["-r", str(tmp_path / "a.png"), "-r", str(tmp_path / "b.png")]
    with pytest.raises(ValueError, match="3장"):
        commands.build(tmp_path / "sd.exe", files, prompt="P", out=tmp_path / "o.png", refs=[tmp_path / "a.png"] * 4)


def test_for_3d_wraps_subject_with_clean_figure_rules():
    text = commands.prompt_for("chubby baby kitten with a cloud tail", "for_3d")
    for must in ("three-quarter view", "no fine surface patterns", "Plain pure white background", "chubby baby kitten"):
        assert must in text
    assert commands.prompt_for("a red apple", "plain") == "a red apple"
    with pytest.raises(ValueError):
        commands.prompt_for("  ", "plain")


class _Text:
    def __init__(self, names):
        self.names = list(names)
        self.unloaded = []

    def loaded(self):
        return [{"name": n} for n in self.names]

    def unload(self, names):
        self.unloaded += names
        return []


def _runner(tmp_path, cards, text=None, rc=0, make_file=True):
    files_root = tmp_path / "models"
    _files(files_root)
    bins = tmp_path / "bin"
    bins.mkdir()
    (bins / "sd-cli.exe").write_bytes(b"x")
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        if make_file:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"png")
        return SimpleNamespace(returncode=rc, stdout="", stderr="boom" if rc else "")

    r = ImageRunner(tmp_path / "out", [bins], [files_root], text_models=text, gpus=lambda: cards, run=run,
                    memory_probe=lambda: {"free_mib": 60000, "commit_share": 0.3})
    return r, calls


@pytest.fixture(autouse=True)
def _no_slot(monkeypatch):
    import alture_jarvis.pack_ram as pr

    @contextlib.contextmanager
    def slot(*a, **k):
        yield {"busy_wait_sec": 0.0}

    monkeypatch.setattr(pr, "heavy_slot", slot)


def test_single_card_unloads_text_model_and_pins_card(tmp_path):
    text = _Text(["swift-27b"])
    r, calls = _runner(tmp_path, [{"index": 0, "name": "3090", "free_mib": 20000}], text=text)
    out = r.generate("a cat", purpose="for_3d", seed=3, name="cat")
    assert out["ok"] and Path(out["image"]).is_file() and out["seed"] == 3
    assert text.unloaded == ["swift-27b"] and out["text_model"]["reason"] == "card"
    assert calls[0][1]["env"]["CUDA_VISIBLE_DEVICES"] == "0"
    assert (Path(out["image"]).parent / "receipt.json").is_file()
    assert "three-quarter" in out["prompt_used"] and out["prompt_given"] == "a cat"


def test_two_cards_keep_text_model_and_pick_freer(tmp_path):
    text = _Text(["swift-27b"])
    r, calls = _runner(tmp_path, [{"index": 0, "free_mib": 2000}, {"index": 1, "free_mib": 11000}], text=text)
    out = r.generate("a cat", seed=1)
    assert out["ok"] and text.unloaded == [] and calls[0][1]["env"]["CUDA_VISIBLE_DEVICES"] == "1"


def test_failure_is_a_receipt_not_a_crash(tmp_path):
    r, _ = _runner(tmp_path, [{"index": 0, "free_mib": 9000}], rc=3, make_file=False)
    out = r.generate("a cat", seed=1)
    assert out["ok"] is False and "sd_cli_failed" in out["error"] and out["image"] is None


def test_not_ready_without_model_files(tmp_path):
    r = ImageRunner(tmp_path / "out", [tmp_path / "nobin"], [tmp_path / "nomodels"], gpus=lambda: [])
    ready = r.ready()
    assert ready["ok"] is False and any("sd-cli" in p for p in ready["problems"])
    with pytest.raises(GenImageError, match="not_ready"):
        r.generate("x")


def test_tool_hidden_when_models_missing_and_listed_in_three_places(tmp_path):
    from alture_jarvis.genimage_tools import GEN_IMAGE_TOOL, GenImageTools

    cfg = SimpleNamespace(data_dir=str(tmp_path / "d"), documents_dir=str(tmp_path / "docs"), output_dir=str(tmp_path / "o"),
                          genimage_models_dir="", genvideo_bin_dir=str(tmp_path / "nobin"), genvideo_models_dir="")
    tools = GenImageTools(cfg, resolve=lambda raw: Path(raw))
    assert tools.active_ollama_tools == []
    assert tools.gen_image({"prompt": "x"})["ok"] is False
    root = Path(__file__).resolve().parents[1]
    assert '"gen_image"' in (root / "scripts" / "measure_autonomy.py").read_text(encoding="utf-8")
    rt = (root / "src" / "alture_jarvis" / "runtime.py").read_text(encoding="utf-8")
    assert "self.genimage_tools.register(self.gateway)" in rt and "            self.genimage_tools,\n" in rt
    assert GEN_IMAGE_TOOL["function"]["name"] == "gen_image"
