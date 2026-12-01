"""11-26 화면 그림 마무리 — 골라 붙이기 · 눈 없으면 끄고 무대에 한 줄 · 맥은 통합 메모리로 따로 · 느린 기계는 끔. 양방향."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from alture_jarvis.page_view import PAGE_VIEW_MAX_SEC, page_view_reason, page_view_sec

MODEL = "hf.co/ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF:Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf"


def tool(name: str, content: object = None) -> dict:
    return {"role": "tool", "tool_name": name, "content": json.dumps(content if content is not None else {"ok": True})}


def test_reason_picks_only_the_steps_that_need_eyes() -> None:
    assert page_view_reason([tool("browser_hover")]) == "hover"
    assert page_view_reason([tool("browser_click", {"ok": False, "error": "invalid_element_ref"})]) == "failed"
    assert page_view_reason([tool("browser_open", {"ok": False, "error": "page_not_found"})]) == "failed"
    assert page_view_reason([tool("browser_snapshot", {"ok": True, "empty_reason": "unreadable_structure"})]) == "unreadable"
    assert page_view_reason([tool("browser_click", {"ok": True, "what_changed": ["url"]})]) == "acted"
    assert page_view_reason([tool("browser_fill", {"ok": True})]) == "acted", "바뀌었는지 모르면 바뀐 것으로 본다"
    # 끝에 하네스 안내가 붙어도 앞 걸음을 본다
    assert page_view_reason([tool("browser_hover"), {"role": "user", "content": "[시스템] …"}]) == "hover"
    # 하면 안 되는 것: 화면이 그대로인 누르기 · 글로 오는 걸음 · 브라우저 아닌 걸음 · 모델이 그 뒤에 말함
    assert page_view_reason([tool("browser_click", {"ok": True, "changed": False})]) == ""
    for quiet in ("browser_open", "browser_extract", "browser_read", "browser_site_search", "browser_snapshot"):
        assert page_view_reason([tool(quiet)]) == "", quiet
    assert page_view_reason([tool("local_read_file")]) == ""
    assert page_view_reason([tool("browser_hover"), {"role": "assistant", "content": "다음"}]) == ""


def test_time_estimate_uses_measured_numbers() -> None:
    # 11-26 잰 판: 글 속도 10,065/8.66 ≈ 1,162토큰/초 → 한 장 어림 약 1.3초(잰 값 1.95−0.65 = 1.3초)
    assert page_view_sec(10_065 / 8.661) == pytest.approx(1.3, abs=0.05)
    assert page_view_sec(None) is None and page_view_sec(0) is None
    assert page_view_sec(50.0) > PAGE_VIEW_MAX_SEC, "CPU 로 밀린 듯 느린 기계는 끄는 쪽"


def _agent(tmp_path, *, sees=True, model=MODEL, rate_rows: list[tuple[int, float]] | None = None):
    from alture_jarvis.agent import BrowserAgent

    shot = tmp_path / "s.png"
    shot.write_bytes(b"png")
    calls: list[str] = []
    audits: list[tuple[str, dict]] = []
    published: list[tuple[str, dict]] = []

    class Browser:
        def execute(self, name, arguments=None):
            calls.append(name)
            return {"path": str(shot), "candidates": [{"ref": "j3", "role": "button", "name": "만들기"}]}

    if rate_rows:
        # ★ 11-27: 어림은 **앞 부르기에 덧붙은 토큰**의 속도로 한다(`usual_new_token_rate`) — 한 판의 이어진 걸음처럼 쓴다:
        #   걸음마다 앞 메시지를 그대로 두고(prefix_kept) `tokens` 가 붙어 `seconds` 초에 읽힌다. 첫 줄은 기준(속도에 안 들어감).
        with (tmp_path / "model_calls.jsonl").open("w", encoding="utf-8") as handle:
            total, messages = 20_000, 10
            for index, (tokens, seconds) in enumerate([rate_rows[0], *rate_rows]):
                row = {"model": model[-40:], "messages": messages, "prompt_tokens": total, "prefill_sec": seconds, "load_sec": 0.0}
                if index:
                    row.update(prev_messages=messages - 2, prefix_kept=messages - 2)
                handle.write(json.dumps(row) + "\n")
                total += tokens
                messages += 2
    agent = BrowserAgent.__new__(BrowserAgent)
    agent.browser = Browser()
    agent.ollama = SimpleNamespace(reads_pictures=lambda role: sees)
    agent.store = SimpleNamespace(add_audit=lambda event, subject, payload: audits.append((event, payload)))
    agent.events = SimpleNamespace(publish=lambda event, payload: published.append((event, payload)))
    agent.config = SimpleNamespace(model_for=lambda role: model, data_dir=tmp_path)
    return agent, calls, audits, published


def test_only_selected_steps_take_a_picture(tmp_path) -> None:
    agent, calls, audits, _ = _agent(tmp_path)
    assert agent._page_view([tool("browser_open")], job_id="j", model_role="chat") is None
    assert agent._page_view([tool("browser_click", {"ok": True, "changed": False})], job_id="j", model_role="chat") is None
    assert calls == [], "고르지 않은 걸음에는 찍지도 않는다"
    assert ("agent_page_view_skip", {"job_id": "j", "reason": "step_not_selected", "detail": "browser_open"}) in audits
    view = agent._page_view([tool("browser_hover")], job_id="j", model_role="chat")
    assert view is not None and view["images"] and view["_page_view"] is True and calls == ["browser_annotate"]
    seen = [payload for event, payload in audits if event == "agent_page_view"]
    assert seen and seen[-1]["why"] == "hover"


def test_text_only_model_skips_and_tells_the_stage_once(tmp_path) -> None:
    agent, calls, audits, published = _agent(tmp_path, sees=False, model="sonjari-text-qwen3.8-27b-swift")
    for _ in range(3):
        assert agent._page_view([tool("browser_hover")], job_id="j", model_role="chat") is None
    assert calls == []
    lines = [p for e, p in published if e == "agent_progress"]
    assert len(lines) == 1 and lines[0]["message"] == "메모리가 부족해 화면 그림 없이 갑니다" and lines[0]["job_id"] == "j"
    assert any(e == "agent_page_view_skip" and p["reason"] == "text_only_memory" for e, p in audits)
    # 하면 안 되는 것: 원래 눈이 없는 모델(메모리 탓 아님)에는 「메모리 부족」이라 말하지 않는다
    agent2, calls2, audits2, published2 = _agent(tmp_path, sees=False, model="qwen3:8b")
    assert agent2._page_view([tool("browser_hover")], job_id="j", model_role="chat") is None
    assert calls2 == [] and published2 == []
    assert any(p["reason"] == "blind_model" for e, p in audits2 if e == "agent_page_view_skip")


def test_mac_unified_memory_is_checked_separately(tmp_path, monkeypatch) -> None:
    import sys

    from alture_jarvis import gpu_pressure

    monkeypatch.setattr(sys, "platform", "darwin")
    card = {"free_gb": 0.2, "used_gb": 10.5, "total_gb": 10.7, "unified": True}
    monkeypatch.setattr(gpu_pressure, "read_card_mac", lambda: card)
    agent, calls, audits, published = _agent(tmp_path)
    assert agent._page_view([tool("browser_hover")], job_id="m", model_role="chat") is None
    assert calls == [] and [p["message"] for e, p in published] == ["메모리가 부족해 화면 그림 없이 갑니다"]
    card["free_gb"] = 4.0  # 하면 안 되는 것: 넉넉하면 붙인다
    assert agent._page_view([tool("browser_hover")], job_id="m", model_role="chat") is not None and calls == ["browser_annotate"]


def test_slow_machine_skips_by_measured_rate(tmp_path) -> None:
    slow, calls, audits, _ = _agent(tmp_path, rate_rows=[(4000, 80.0)] * 6)  # 50토큰/초 → 한 장 약 30초
    assert slow._page_view([tool("browser_hover")], job_id="s", model_role="chat") is None and calls == []
    assert any(p["reason"] == "slow_prefill" for e, p in audits if e == "agent_page_view_skip")
    fast_dir = tmp_path / "fast"
    fast_dir.mkdir()
    fast, calls2, audits2, _ = _agent(fast_dir, rate_rows=[(10_065, 8.66)] * 6)  # 3090 27B 잰 속도
    assert fast._page_view([tool("browser_hover")], job_id="s", model_role="chat") is not None and calls2 == ["browser_annotate"]
    est = [p["est_sec"] for e, p in audits2 if e == "agent_page_view"]
    assert est and est[0] == pytest.approx(1.3, abs=0.05)


def test_attached_picture_stays_in_the_token_budget(tmp_path) -> None:
    """11-11 버그 반례: 그림을 글자로 세면 예산이 14만 자로 부풀었다. 붙인 그림은 글자에서 빠지고 토큰에는 남아야 한다."""
    from alture_jarvis.agent import BrowserAgent
    from alture_jarvis.transcript import transcript_chars
    from alture_jarvis.transcript_policy import window_fitted_budget

    agent, *_ = _agent(tmp_path)
    talk = [{"role": "user", "content": "인스타 새 글"}, tool("browser_hover", {"ok": True, "text": "메뉴" * 400})]
    view = agent._page_view(talk, job_id="b", model_role="chat")
    assert view is not None
    view["images"] = ["C" * 120_000]  # 실제 그림 크기의 base64
    holder = SimpleNamespace()
    key = ("b", "chat", 0)
    tokens_with_picture = 13_600
    BrowserAgent._note_prompt_size(holder, key, [*talk, view], {"_metrics": {"prompt_eval_count": tokens_with_picture}})
    chars, tokens = holder._prompt_meter[key]
    assert chars == transcript_chars(talk), "그림 · 화면 메시지 글은 글자 셈에서 빠진다"
    assert tokens == tokens_with_picture, "토큰에는 그림 몫이 남는다 — 다음 예산이 그 자리를 비운다"
    budget = window_fitted_budget(36_864, num_ctx=32_768, sent_chars=chars, prompt_tokens=tokens, widen=True)
    assert budget < 40_000
