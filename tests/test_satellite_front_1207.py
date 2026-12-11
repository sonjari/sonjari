"""12-07 대표: 맥 위성 첫 부르기 68초 · 「CPU 로 새서 느릴 수 있다」 문구 · 위성 쌍 데우기.

원인(재현): 엔진 혼자 3090 의 23.1GB 를 쓴다 — 다른 프로그램이 카드를 잡으면 윈도우가 엔진 몫을 시스템 메모리로 민다
(3GB 잡자 2.4GB 밀림 · 2.5만 토큰 읽기 초당 2,237 → 629 · 942).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from alture_jarvis.agent import BrowserAgent
from alture_jarvis.config import JarvisConfig
from alture_jarvis.engine_bridge import MODEL, EngineBridge, engine_request, front_key
from alture_jarvis.gpu_process_memory import PUSHED_MIN_MIB, pushed_mib
from alture_jarvis.model_place import runs_elsewhere
from alture_jarvis.ollama import OllamaClient


def test_pushed_counts_only_real_drops() -> None:
    assert pushed_mib(23102, 20734) == 2368               # 12-07 재현 값
    assert pushed_mib(23102, 23102 - PUSHED_MIN_MIB + 1) == 0   # 잡음
    assert pushed_mib(None, 100) == 0 and pushed_mib(23102, None) == 0   # 모르면 0 — 밀렸다고 말하지 않는다


def test_bridge_share_is_full_unless_pushed(tmp_path) -> None:
    bridge = EngineBridge("http://127.0.0.1:9", tmp_path, "a" * 16, "b1", "f16", 204800, 3, size=1000)
    bridge.vram = 840  # 엔진이 일부(줄 임베딩)를 일부러 램에 둔다 — 그것을 「카드 밖」으로 세면 늘 84% 였다
    assert bridge.size_vram() == 1000
    bridge.dedicated_base_mib, bridge.pushed_mib = 23000, 2300
    assert bridge.size_vram() == 900


def test_runs_elsewhere_needs_satellite_role_and_home_place(tmp_path) -> None:
    pc = SimpleNamespace(jarvis_role="", data_dir=tmp_path)
    assert runs_elsewhere(pc) is False   # 자리 파일이 없으면 current()=home_pc 지만 PC 본체는 원격이 아니다
    mac = SimpleNamespace(jarvis_role="satellite", data_dir=tmp_path,
                          home_ollama_url="http://100.64.0.2:8092/v1/llm")
    (tmp_path / "model_place.json").write_text(json.dumps({"place": "home_pc"}), encoding="utf-8")
    assert runs_elsewhere(mac) is True
    (tmp_path / "model_place.json").write_text(json.dumps({"place": "this_pc"}), encoding="utf-8")
    assert runs_elsewhere(mac) is False


def test_satellite_gpu_facts_skip_this_device_card(tmp_path, monkeypatch) -> None:
    """위성이면 이 기기 카드를 읽지 않는다 — 맥 카드 사정으로 집 PC 모델을 판정하면 틀린다."""
    from alture_jarvis import agent as agent_mod

    read = []
    monkeypatch.setattr(agent_mod, "read_card", lambda run=None: read.append(1) or
                        {"used_gb": 15.9, "total_gb": 16.0, "free_gb": 0.1})
    monkeypatch.setattr(agent_mod, "card_is_full", lambda card: True)
    ollama = SimpleNamespace(health=lambda role="chat": {"size": 1000, "size_vram": 1000})
    mac = SimpleNamespace(jarvis_role="satellite", data_dir=tmp_path, home_ollama_url="http://100.64.0.2:8092/v1/llm")
    fake = SimpleNamespace(ollama=ollama, config=mac)
    facts = agent_mod.BrowserAgent._gpu_facts(fake)
    assert facts == {"gpu_share": 1.0, "model_gb": 0.0, "cpu_spill_gib": 0.0, "runs_on": "home_pc"} and not read
    ollama.health = lambda role="chat": {"size": 10 * 2**30, "size_vram": 8 * 2**30}
    facts = agent_mod.BrowserAgent._gpu_facts(fake)
    assert facts["gpu_share"] == .8 and facts["cpu_spill_gib"] == 2
    assert facts["runs_on"] == "home_pc" and "card_full" not in facts and not read
    pc = SimpleNamespace(jarvis_role="", data_dir=tmp_path)
    facts = agent_mod.BrowserAgent._gpu_facts(SimpleNamespace(ollama=ollama, config=pc))
    assert facts["card_full"] is True and read and "runs_on" not in facts


def test_home_pc_warning_does_not_blame_this_device() -> None:
    agent = SimpleNamespace(_SPILL_WARN_BELOW=0.97)
    home = BrowserAgent._gpu_warning(agent, {"gpu_share": 0.9, "runs_on": "home_pc"}, False)
    assert "집 PC" in home and "더 작은 모델" not in home and "상한 재기" not in home
    local = BrowserAgent._gpu_warning(agent, {"gpu_share": 0.9}, False)
    assert "집 PC" not in local


def test_local_engine_push_blames_other_program_not_model_size(tmp_path, monkeypatch) -> None:
    """이 PC 엔진이 다른 프로그램에 밀렸으면 「더 작은 모델」이 아니라 「다른 프로그램이 같이 써서 밀림」(12-07 실측 3,792MB)."""
    from alture_jarvis import agent as agent_mod

    monkeypatch.setattr(agent_mod, "read_card", lambda run=None: {"used_gb": 23.9, "total_gb": 24.0, "free_gb": 0.1})
    monkeypatch.setattr(agent_mod, "card_is_full", lambda card: True)
    ollama = SimpleNamespace(health=lambda role="chat": {"size": 1000, "size_vram": 839, "card_pushed_mib": 3792})
    pc = SimpleNamespace(jarvis_role="", data_dir=tmp_path)
    facts = agent_mod.BrowserAgent._gpu_facts(SimpleNamespace(ollama=ollama, config=pc))
    assert facts["card_pushed_gb"] == 3.7
    agent = SimpleNamespace(_SPILL_WARN_BELOW=0.97)
    text = BrowserAgent._gpu_warning(agent, facts, False)
    assert "다른 프로그램이 같이 써서" in text and "더 작은 모델" not in text and "집 PC" not in text
    # 밀림이 아닌 진짜 넘침(Ollama 모델이 카드보다 큼)은 옛 안내 그대로
    spill = BrowserAgent._gpu_warning(agent, {"gpu_share": 0.839}, False)
    assert "더 작은 모델" in spill


def test_health_passes_card_pushed_mib(tmp_path, monkeypatch) -> None:
    import httpx

    def respond(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL, "size": 1}]})
        return httpx.Response(200, json={"models": [{"name": MODEL, "size": 100, "size_vram": 84,
                                                     "card_pushed_mib": 3792}]})
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(transport=httpx.MockTransport(respond)))
    cfg = JarvisConfig(data_dir=tmp_path)
    cfg.ollama_base_url = "http://127.0.0.1:11437"
    cfg.model_roles = {"chat": MODEL}
    info = OllamaClient(cfg).health(model=MODEL)
    assert info["card_pushed_mib"] == 3792


def _client(tmp_path):
    cfg = JarvisConfig(data_dir=tmp_path)
    cfg.ollama_base_url = "http://127.0.0.1:11437"
    cfg.front_prime_enabled = True
    client = OllamaClient(cfg)
    client._uses_engine_bridge = lambda: True  # type: ignore[method-assign]
    return client


def _mac_body(think):
    tools = [{"type": "function", "function": {"name": f"t{i}", "description": "d", "parameters": {"type": "object"}}}
             for i in range(24)]
    return {"model": MODEL, "think": think, "tools": tools, "stream": False,
            "options": {"num_ctx": 131072, "temperature": 0.2},
            "messages": [{"role": "system", "content": "mac system"}, {"role": "user", "content": "부산 날씨"}]}


import pytest


@pytest.mark.parametrize("one_front, fronts", [("1", 1), ("0", 2)])
def test_remote_front_key_matches_the_bridge_key(tmp_path, monkeypatch, one_front, fronts) -> None:
    """PC 가 계산한 열쇠가 엔진이 맥 요청에 붙이는 열쇠와 같아야 데운 것이 쓰인다(12-07 맥 기록으로 025d1c8f · 4beb6c33 재현).
    12-08 부터 생각 켬 · 끔은 앞부분 하나(`JARVIS_ENGINE_ONE_FRONT`) — 기억하는 맥 몫도 하나다(끄면 예전처럼 둘)."""
    monkeypatch.setenv("JARVIS_ENGINE_ONE_FRONT", one_front)
    client = _client(tmp_path)
    for think in (False, True):
        body = _mac_body(think)
        assert client.note_remote_front(body) == front_key(engine_request(body))
    saved = json.loads((tmp_path / client.REMOTE_FRONT_FILE).read_text(encoding="utf-8"))["fronts"]
    assert len(saved) == fronts and all(front["remote"] for front in saved)


def test_remote_front_alternating_think_writes_disk_once_each(tmp_path) -> None:
    """맥은 생각 켬 · 끔을 번갈아 보낸다 — 이미 기억한 둘이면 부를 때마다 파일을 다시 쓰지 않는다."""
    client = _client(tmp_path)
    client.note_remote_front(_mac_body(False))
    client.note_remote_front(_mac_body(True))
    path = tmp_path / client.REMOTE_FRONT_FILE
    before = path.stat().st_mtime_ns
    path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")  # 표시: 다시 쓰면 이 값이 바뀐다
    marked = path.stat().st_mtime_ns
    for think in (False, True, False):
        client.note_remote_front(_mac_body(think))
    assert path.stat().st_mtime_ns == marked and marked >= before


def test_remote_front_ignores_small_or_other_model_calls(tmp_path) -> None:
    client = _client(tmp_path)
    small = {**_mac_body(False), "tools": _mac_body(False)["tools"][:3]}
    other = {**_mac_body(False), "model": "gemma4:26b"}
    assert client.note_remote_front(small) == "" and client.note_remote_front(other) == ""


def test_remote_front_primed_only_when_disk_copy_is_known_missing(tmp_path) -> None:
    client = _client(tmp_path)
    key = client.note_remote_front(_mac_body(False))
    client.__dict__["_fronts"] = []
    assert all(front["key"] != key for front in client._prime_candidates())      # 저장본 목록을 아직 못 봄 → 안 붙인다
    client.__dict__["_front_saved_keys"] = set()
    assert any(front["key"] == key for front in client._prime_candidates())      # 저장본 없음 → 데울 차례
    client.__dict__["_front_saved_keys"] = {key}
    assert all(front["key"] != key for front in client._prime_candidates())      # 저장본 있음 → 맥이 3초에 되살린다


def test_one_slot_engine_does_not_prime_the_mac_front(tmp_path) -> None:
    """12-08 칸 1: 맥 몫을 데우면 우리 몫이 밀리고 다시 데우면 맥 몫이 밀려 30초마다 번갈아 올라갔다(1aef1909 ↔ 5b48cd95)."""
    client = _client(tmp_path)
    key = client.note_remote_front(_mac_body(False))
    client.__dict__["_fronts"] = []
    client.__dict__["_front_saved_keys"] = set()
    client.__dict__["_engine_large_slots"] = 1
    assert all(front["key"] != key for front in client._prime_candidates())
    client.__dict__["_engine_large_slots"] = 2
    assert any(front["key"] == key for front in client._prime_candidates())


def test_bridge_reports_saved_keys(tmp_path) -> None:
    bridge = EngineBridge("http://127.0.0.1:9", tmp_path, "a" * 16, "b1", "f16", 204800, 3, size=1000)
    key = "0123456789abcdef0123456789abcdef"
    bridge._file(key).write_bytes(b"x")
    (bridge.folder / "front-ffffffffffffffffffffffffffffffff-bbbbbbbbbbbbbbbb-old-f16-1.bin").write_bytes(b"x")
    assert bridge.saved_keys() == [key]
