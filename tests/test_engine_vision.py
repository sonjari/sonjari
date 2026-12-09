
from types import SimpleNamespace
from threading import RLock, Event
import json
import urllib.error
import pytest
from test_llama_engine_w1 import call, rig, serving
from alture_jarvis.ui_vision import UiVision
from alture_jarvis.engine_runtime import BRIDGE_URL

@pytest.mark.parametrize("route", ["chat", "generate"])
def test_picture_roundtrip_and_off(rig, route):
    data = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+kTXsAAAAASUVORK5CYII="
    msg = {"role": "user", "content": "read", "images": [data]}
    body = {"messages": [msg]} if route == "chat" else {"prompt": "read", "images": [data]}
    body["stream"] = False
    with serving(rig.b.handler()) as url:
        for loaded, enabled in [(False, False), (True, True), (True, False)]:
            rig.b.projector_loaded = loaded
            if loaded and not enabled:
                rig.b.set_picture_input(False)
            assert ("vision" in call(url + "/api/show", {})["capabilities"]) is enabled
            assert ("vision" in call(url + "/api/ps")["models"][0]["capabilities"]) is enabled
            before = len(rig.events)
            if enabled:
                call(url + "/api/" + route, body)
                parts = rig.events[-1][2]["messages"][0]["content"]
                assert parts[-1]["image_url"]["url"] == "data:image/png;base64," + data
                row = json.loads((rig.path / "engine_calls.jsonl").read_text().splitlines()[-1])
                assert row["image_count"] == 1 and data not in json.dumps(row)
            else:
                with pytest.raises(urllib.error.HTTPError) as exc:
                    call(url + "/api/" + route, body)
                assert exc.value.code == 400 and len(rig.events) == before

def test_unavailable_tools_stop_before_screenshot():
    v = UiVision(SimpleNamespace(ollama_base_url=BRIDGE_URL), None,
                 SimpleNamespace(reads_pictures=lambda: False))
    assert v.ollama_tools == []
    for method in (v.find, v.verify, v.read_value, v.click):
        with pytest.raises(RuntimeError, match="image_input_unavailable"):
            method({"goal":"target","ref":"j1","claim":"title"})


def test_projector_and_cache_isolation(rig):
    from alture_jarvis import engine_runtime as er
    from alture_jarvis.engine_bridge import EngineBridge

    folder = rig.path / "engine_slots_vision"
    held = EngineBridge(rig.b.upstream, rig.path, "a" * 16, "build-v123", "f16", 204800, 3, cache_dir=folder)
    assert held.folder != rig.b.folder
    args = er.engine_argv("x", "m", er.LARGE_VISION, folder, projector="eyes.gguf")
    assert args[args.index("--mmproj") + 1] == "eyes.gguf"
    assert args[args.index("-c") + 1] == "262144"
    assert "--no-mmproj-offload" in args
    assert "--no-mmproj" in er.engine_argv("x", "m", er.LARGE, rig.b.folder)


def test_setup_switch_persists_across_bridge_recreation(rig):
    from alture_jarvis.engine_api import EngineSettings
    from alture_jarvis.model_setup import SetupService

    control = EngineSettings.__new__(EngineSettings)
    control.lock = RLock()
    ready = Event()
    ready.set()
    control.service = SimpleNamespace(ready=ready, bridge=rig.b)
    control.runtime = SimpleNamespace(ollama=SimpleNamespace(_sight_memory={"old": True}))
    setup = SimpleNamespace(is_satellite=False, engine_pictures=control.pictures,
                            config=SimpleNamespace(model_for=lambda role: "qwen4-35b-a3b"))
    assert not SetupService.current_eyes(setup)["can_switch"]
    rig.b.projector_loaded = True
    assert SetupService.current_eyes(setup)["reads_pictures"]
    assert SetupService.apply_tag(setup, "qwen4-35b-a3b", eyes=False)["ok"]
    assert not control.runtime.ollama._sight_memory
    control.service.bridge = rig.new()
    control.service.bridge.projector_loaded = True
    assert not SetupService.current_eyes(setup)["reads_pictures"]
    assert SetupService.apply_tag(setup, "qwen4-35b-a3b", eyes=True)["reads_pictures"]
