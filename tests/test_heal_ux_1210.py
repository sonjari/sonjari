"""점검 띠 「Ollama 고치기」의 앞 · 도중 · 뒤 (2026-12-10 RTX 3050 노트북 실사용).

그날 본 것: lib/ollama 가 빈 Ollama 를 「Ollama 고치기」가 고쳤다(0.35.0 → 0.40.21 다시 받기 · 1.5GB 넘게 · 몇 분). 기능은 맞았지만
① 누르기 전에 무엇을 받는지 말하지 않았고 ② 몇 분 동안 진행이 없었고 ③ 고쳐졌는데 「점검 통과 · 아직 그대로입니다」였고
④ 그 사이 실패한 대화 답은 「이 작업은 끝내지 못했습니다」뿐이었다.
"""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any

from alture_jarvis import self_care as self_care_module
from alture_jarvis.config import JarvisConfig
from alture_jarvis.delegation import runner_fault, unfinished_turn_note
from alture_jarvis.events import EventBus
from alture_jarvis.ollama_install import ALLOWED_DOWNLOAD_PREFIXES, ASSET_NAME, OllamaInstaller
from alture_jarvis.self_care import SelfCare, confirm_by_recheck

DIGEST = "a" * 64


def _installer(tmp_path: Path, **kwargs: Any) -> OllamaInstaller:
    return OllamaInstaller(install_root=tmp_path / "engine" / "ollama", base_url="http://127.0.0.1:9", **kwargs)


def _release(size: int = 1_610_612_736) -> dict[str, Any]:
    return {"tag_name": "v0.40.21", "assets": [{
        "name": ASSET_NAME, "size": size, "digest": f"sha256:{DIGEST}",
        "browser_download_url": f"{ALLOWED_DOWNLOAD_PREFIXES[0]}v0.40.21/{ASSET_NAME}",
    }]}


# ── ① 누르기 전: 다시 받나 · 크기 · 판 ─────────────────────────────────────────────


def test_plan_says_it_downloads_with_githubs_size_and_the_new_version(tmp_path: Path) -> None:
    root = tmp_path / "engine" / "ollama"
    root.mkdir(parents=True)
    (root / "current.json").write_text(json.dumps({"folder": "v0.35.0", "version": "v0.35.0"}), encoding="utf-8")
    plan = _installer(tmp_path, fetch_json=lambda url: _release()).repair_plan()
    assert plan["downloads"] is True
    assert plan["download_bytes"] == 1_610_612_736, "크기는 GitHub 가 알려 준 자산 크기 그대로"
    assert plan["next_version"] == "v0.40.21" and plan["current_version"] == "v0.35.0"


def test_plan_without_the_api_does_not_invent_a_size(tmp_path: Path) -> None:
    def blocked(url: str) -> dict[str, Any]:
        raise urllib.error.URLError("403 rate limit")

    def no_page() -> str:
        raise urllib.error.URLError("offline")

    plan = _installer(tmp_path, fetch_json=blocked, latest_page_url=no_page).repair_plan()
    assert plan["downloads"] is True and plan["download_bytes"] == 0 and plan["next_version"] == ""
    assert "resolve_error" in plan, "판을 못 알아내도 고치기는 막지 않는다 — 모르는 칸만 비운다"


def test_plan_does_not_download_when_a_whole_legacy_install_can_be_moved(tmp_path: Path) -> None:
    legacy = tmp_path / "old"
    runner = legacy / "v0.35.0" / "lib" / "ollama"
    runner.mkdir(parents=True)
    (legacy / "v0.35.0" / "ollama.exe").write_bytes(b"x")
    (runner / "llama-server.exe").write_bytes(b"x")
    (legacy / "current.json").write_text(json.dumps({"folder": "v0.35.0"}), encoding="utf-8")

    def must_not_resolve(url: str) -> dict[str, Any]:
        raise AssertionError("옮겨 켤 때는 받을 판을 묻지 않는다")

    plan = _installer(tmp_path, legacy_roots=(legacy,), fetch_json=must_not_resolve).repair_plan()
    assert plan["downloads"] is False


def test_a_half_legacy_install_still_means_downloading(tmp_path: Path) -> None:
    """★ 노트북 그대로 — 러너(lib/ollama) 없는 설치는 옮기지 않는다 → 받는다."""
    legacy = tmp_path / "old"
    (legacy / "v0.35.0").mkdir(parents=True)
    (legacy / "v0.35.0" / "ollama.exe").write_bytes(b"x")
    (legacy / "current.json").write_text(json.dumps({"folder": "v0.35.0"}), encoding="utf-8")
    plan = _installer(tmp_path, legacy_roots=(legacy,), fetch_json=lambda url: _release()).repair_plan()
    assert plan["downloads"] is True


# ── ② 도중: 진행이 있는 한 기다린다 ─────────────────────────────────────────────


class _Clock:
    """가짜 시계 — 물을 때마다 60초가 지난다(실제로 자지 않는다)."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += 60.0

    def time(self) -> float:
        return 1_000_000.0 + self.now


class _SlowInstaller:
    """받기가 열 번 묻는 동안(가짜 시계로 10분) 조금씩 나아가다 끝난다 — 노트북의 1.5GB 받기."""

    def __init__(self, polls_until_ready: int = 10, *, moves: bool = True) -> None:
        self.polls = 0
        self.polls_until_ready = polls_until_ready
        self.moves = moves
        self.version = "0.35.0"

    def status(self) -> dict[str, Any]:
        self.polls += 1
        if self.polls > self.polls_until_ready:
            self.version = "0.40.21"
            return {"version": self.version, "runner_missing": False, "running": True,
                    "install": {"phase": "ready", "total": 100, "received": 100}}
        received = self.polls * 9 if self.moves else 5
        return {"version": "", "runner_missing": True, "running": False, "bundled": "x",
                "install": {"phase": "downloading", "total": 100, "received": received}}

    def repair(self) -> dict[str, Any]:
        return {"ok": True, "phase": "starting", "stopped": 1}


def _care(tmp_path: Path, installer: Any) -> SelfCare:
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    return SelfCare(config, EventBus(), installer=lambda: installer)


def test_repair_keeps_waiting_past_five_minutes_while_the_download_moves(tmp_path: Path, monkeypatch) -> None:
    """★ 예전엔 300초 고정이라 받는 도중 접고 「안 고쳐짐」을 돌려줬다(→ 띠가 「아직 그대로입니다」)."""
    monkeypatch.setattr(self_care_module, "time", _Clock())
    installer = _SlowInstaller(polls_until_ready=10)
    detail = _care(tmp_path, installer)._repair_ollama()
    assert detail["phase"] == "ready", detail
    assert detail["version_before"] == "" or detail["version_before"] == "0.35.0"
    assert detail["version_after"] == "0.40.21" and detail["downloaded"] is True


def test_repair_gives_up_when_the_download_stops_moving(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(self_care_module, "time", _Clock())
    installer = _SlowInstaller(polls_until_ready=10_000, moves=False)
    detail = _care(tmp_path, installer)._repair_ollama()
    assert detail["phase"] == "downloading" and installer.polls < 20, "멈춘 받기를 45분 내내 기다리지 않는다"


# ── ③ 뒤: 바로 뒤 점검이 실제 생성을 통과하면 고쳐진 것 ─────────────────────────────


_BOOT_OK = {"healthy": True, "organs": [{"organ": "engine", "state": "ok"}, {"organ": "model", "state": "ok"}]}


def test_a_passing_recheck_after_an_engine_repair_counts_as_fixed() -> None:
    result = confirm_by_recheck({"ran": True, "fixed": False, "organ": "engine"}, _BOOT_OK)
    assert result["fixed"] is True and result["confirmed_by"] == "recheck"


def test_the_recheck_does_not_vouch_for_what_it_did_not_measure() -> None:
    # 음성 고치기 — 켤 때 점검은 음성을 안 본다.
    assert confirm_by_recheck({"ran": True, "fixed": False, "organ": "tts"}, _BOOT_OK)["fixed"] is False
    # 모델을 재지 않은 점검(설정 전) · 아직 도는 점검 · 고장 남은 점검.
    engine_only = {"healthy": True, "organs": [{"organ": "engine", "state": "ok"}]}
    assert confirm_by_recheck({"ran": True, "fixed": False, "organ": "engine"}, engine_only)["fixed"] is False
    assert confirm_by_recheck({"ran": True, "fixed": False, "organ": "engine"}, {"pending": True})["fixed"] is False
    down = {"healthy": False, "organs": [{"organ": "model", "state": "down"}]}
    assert confirm_by_recheck({"ran": True, "fixed": False, "organ": "model"}, down)["fixed"] is False
    # 돌지 않은 고치기(고장이 아니었다)는 「고쳤다」가 아니다.
    assert "fixed" not in confirm_by_recheck({"ran": False, "organ": "engine"}, _BOOT_OK)


def test_the_heal_endpoint_uses_the_recheck_and_offers_plan_and_progress() -> None:
    import inspect

    from alture_jarvis import api

    source = inspect.getsource(api)
    assert "confirm_by_recheck(result, boot)" in source
    assert '"/v1/self-check/heal-plan"' in source and '"/v1/self-check/heal-progress"' in source


# ── ④ 실패한 대화 답: 까닭이 실행기 고장일 때만 그 단추를 가리킨다 ──────────────────────


_RUNNER_DOWN = {"organs": [{"organ": "model", "state": "down", "healer": "repair_ollama",
                            "detail": "Ollama의 모델 실행기가 응답을 만들지 못했습니다."}]}


def _note(error: str, check: dict[str, Any] | None, **kwargs: Any) -> str:
    return unfinished_turn_note(error, cancelled=False, files=[], sources=[], self_check=check, **kwargs)


def test_a_failure_while_the_runner_is_down_names_the_cause_and_the_button() -> None:
    note = _note("agent_failed", _RUNNER_DOWN)
    assert "Ollama의 모델 실행기" in note and "「Ollama 고치기」" in note
    assert note.index("Ollama 고치기") < note.index("이어서 해줘"), "고치기를 먼저, 이어서는 그 뒤"


def test_the_runners_own_error_is_named_as_the_cause_even_without_the_banner() -> None:
    note = _note("error starting llama-server: llama-server binary not found", None)
    assert "원인: Ollama의 모델 실행기" in note
    assert "「Ollama 고치기」" not in note, "띠에 없는 단추를 가리키지 않는다"


def test_other_failures_get_no_runner_line() -> None:
    assert "실행기" not in _note("agent_failed", None)
    assert "실행기" not in _note("agent_failed", {"organs": [{"organ": "model", "state": "down", "healer": "reload_model"}]})
    # 시간 초과처럼 까닭이 이미 있는 판에 점검 띠만 보고 덧붙이지 않는다.
    assert "실행기" not in _note("timed out", _RUNNER_DOWN)
    assert "실행기" not in unfinished_turn_note("", cancelled=True, files=[], sources=[], self_check=_RUNNER_DOWN)
    # 메모리 부족은 실행기 고장이 아니다(다시 깔아도 안 풀린다).
    assert runner_fault("llama-server startup failed: cudaMalloc failed: out of memory", None) is None


def test_the_runner_line_has_english() -> None:
    note = _note("agent_failed", _RUNNER_DOWN, english=True)
    assert "Fix Ollama" in note and "model runner" in note
    assert not any("가" <= ch <= "힣" for ch in note)


def test_the_runtime_passes_the_self_check_to_the_note() -> None:
    import inspect

    from alture_jarvis import runtime

    source = inspect.getsource(runtime.JarvisRuntime._record_unfinished_turn)
    assert "self_check=" in source
