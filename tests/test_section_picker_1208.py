"""긴 페이지 구간 고르기 — 하이브리드 (2026-12-08 대표 「로컬과 클라우드가 하나의 시너지 · 과하지 않게」).

무료 모델은 목차(번호 · 첫 줄 · 앞 200자)에서 **번호만** 고르고, 읽기 · 숫자는 이 PC 가 원문 구간에서 한다.
붙드는 것:
- 기본 꺼짐 · 무료 동의가 이미 저장된 사람만 켤 수 있다(메우기 스위치와 같은 규칙)
- 무료 모델에 본문 전체를 보내지 않는다(요청 · 목차 · 앞 200자만)
- 고른 번호가 이상하거나 못 받으면 이 PC 가 혼자 고른다(옛 길) · 한도(429)면 그 공급자를 쉬게 한다
- 골라 준 구간이 먼저 실린다 · 목차 주소는 그대로 원문 구간을 가리킨다
"""
from __future__ import annotations

import json

import httpx
import pytest

from alture_jarvis.byok import CONSENT_VERSION, Byok
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.messaging.credentials import MemoryCredentialStore
from alture_jarvis.result_budget import _sections, page_map

FREE = "kilo-auto/free"


def _cloud(tmp_path, seen, content="3, 1", status=200):
    def handler(request):
        seen.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={"error": {"code": status}})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 30, "completion_tokens": 3}})

    return Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(handler))


def _free_on(cloud):
    cloud.configure(dict(enabled=True, consent=True, version=CONSENT_VERSION, model=FREE, free_consent=True))


_PREVIEWS = [(1, "## 첫째", "첫째 구간 앞부분"), (2, "## 둘째", "둘째"), (3, "## 셋째", "셋째 RTX 4080 16GB")]


def test_picker_runs_only_on_public_pages() -> None:
    """12-10 아스트라 검토: 구간 고르기는 첫 줄 · 앞 200자를 무료 클라우드로 보낸다 — 공개로 보이는 주소에서만."""
    from alture_jarvis.page_sections import SECTION_PICKER, section_picker_for

    hand = lambda previews: [1]  # noqa: E731
    token = SECTION_PICKER.set(hand)
    try:
        assert section_picker_for("browser_read", "https://ko.wikipedia.org/wiki/서울") is hand
        assert section_picker_for("browser_read", "https://mail.google.com/mail/u/0/#inbox") is None
        assert section_picker_for("browser_read", "http://192.168.0.10/admin") is None
        assert section_picker_for("browser_read", "") is None
        assert section_picker_for("local_read_text_file", "https://ko.wikipedia.org/wiki/서울") is None
    finally:
        SECTION_PICKER.reset(token)
    assert section_picker_for("browser_read", "https://ko.wikipedia.org/wiki/서울") is None  # 스위치 꺼짐


def test_switch_is_off_by_default_and_needs_saved_free_consent(tmp_path) -> None:
    seen: list = []
    cloud = _cloud(tmp_path, seen)
    assert cloud.status()["section_helper"] is False
    assert cloud.pick_sections("요청", _PREVIEWS) is None and seen == []
    with pytest.raises(ValueError, match="free_consent_required"):
        cloud.configure({"section_helper": True})
    _free_on(cloud)
    assert cloud.configure({"section_helper": True})["section_helper"] is True
    assert cloud.configure({"section_helper": False})["section_helper"] is False


def test_only_the_request_and_the_table_of_contents_leave_this_pc(tmp_path) -> None:
    seen: list = []
    cloud = _cloud(tmp_path, seen, content="3, 1, 99, 3")
    _free_on(cloud)
    cloud.configure({"section_helper": True})
    assert cloud.pick_sections("16GB 사례를 모아 줘", _PREVIEWS) == [3, 1], "없는 번호 · 겹친 번호는 버린다"
    sent = json.dumps(seen[-1], ensure_ascii=False)
    assert "16GB 사례를 모아 줘" in sent and "## 셋째" in sent and seen[-1]["max_tokens"] <= 1024


def test_rate_limit_means_this_pc_picks_alone(tmp_path) -> None:
    seen: list = []
    cloud = _cloud(tmp_path, seen, status=429)
    _free_on(cloud)
    cloud.configure({"section_helper": True})
    assert cloud.pick_sections("요청", _PREVIEWS) is None


def test_no_pick_while_the_free_model_itself_runs_the_job(tmp_path) -> None:
    """12-09 대표 확인 중 발견: 「무료 우선」 판은 무료 모델이 페이지를 통째로 읽는다 — 고르기를 부르면 바깥 호출만 하나 더.
    한도가 차서 이 PC 로 넘어간 판(local_only)은 다시 이 PC 가 읽으니 고르기를 부른다. 메우기의 로컬 판(판 없음)도 부른다."""
    from alture_jarvis import byok as byok_mod

    seen: list = []
    cloud = _cloud(tmp_path, seen, content="2")
    _free_on(cloud)
    cloud.configure({"section_helper": True})
    with cloud.job("j-free", lambda _why: None):
        running = byok_mod._job.get()
        assert running is not None and not running.local_only, "무료 우선 판이면 무료가 판을 맡는다"
        assert cloud.pick_sections("요청", _PREVIEWS) is None and seen == []
        running.local_only = True
        assert cloud.pick_sections("요청", _PREVIEWS) == [2] and len(seen) == 1
    cloud.configure({"warm_bridge": True})
    with cloud.job("j-local", lambda _why: None):
        assert byok_mod._job.get() is None, "메우기 칸에서 런타임이 고르지 않은 판은 이 PC 판"
        assert cloud.pick_sections("요청", _PREVIEWS) == [2] and len(seen) == 2


def test_a_thinking_free_model_gets_room_to_answer(tmp_path) -> None:
    """12-09 맥 실측: Kilo 무료 「자동」 모델은 생각을 못 끄고 생각글에 약 50~110 토큰을 먼저 쓴다 — 답 몫이 48 이면 본문이
    비어 하이브리드가 한 번도 안 돌았다(판 c0f3838d · 목차 3번 · 고름 0번). 가짜 응답도 그 꼴로 만든다(몫이 작으면 빈 본문)."""
    seen: list = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        room = int(body.get("max_tokens") or 0)
        content = "2" if room >= 200 else ""        # 생각에 ~110 토큰을 쓰고 나서야 번호를 낸다
        return httpx.Response(200, json={"choices": [{"message": {"content": content, "reasoning": "thinking " * 40},
                                                      "finish_reason": "stop" if content else "length"}]})

    cloud = Byok(tmp_path, KnownSecrets(), credentials=MemoryCredentialStore(), transport=httpx.MockTransport(handler))
    _free_on(cloud)
    cloud.configure({"section_helper": True})
    assert cloud.pick_sections("부산 인구", _PREVIEWS) == [2]


def _raw(paragraphs: int = 60) -> str:
    text = "".join(f"## 구간 {i}\n" + "".join(f"{i}-{j} 사용자 댓글: RTX 4080 에서 초당 {j} 토큰. " + "설명 " * 40 + "\n"
                                             for j in range(10)) + "\n" for i in range(paragraphs))
    return json.dumps({"ok": True, "tool": "browser_extract",
                       "result": {"action": "browser_extract", "url": "https://example.com", "text": text}},
                      ensure_ascii=False)


def test_picked_sections_are_carried_first_and_addresses_stay_true() -> None:
    raw = _raw()
    text = json.loads(raw)["result"]["text"]
    mapped = json.loads(page_map(raw, 4, 9_000, pick=lambda previews: [len(previews), 3]))
    size = 2_500
    while len(text) / size * 200 > 9_000 / 2 and size < len(text):
        size *= 2
    blocks = _sections(text, size)
    result = mapped["result"]
    assert blocks[-1].splitlines()[0] in result["text"] and blocks[2].splitlines()[0] in result["text"]
    assert result["text"].count("## 구간") <= 12, "골라 준 구간 밖의 작은 조각을 흩뿌리지 않는다"
    assert f"구간 번호 {len(blocks)}, 3" in result["sections_note"]
    assert len(json.dumps(mapped, ensure_ascii=False)) <= 9_000


def test_a_picker_that_fails_falls_back_to_this_pc() -> None:
    raw = _raw()
    def broken(previews):
        raise RuntimeError("down")
    plain = page_map(raw, 4, 9_000)
    assert page_map(raw, 4, 9_000, pick=broken) == plain
    assert page_map(raw, 4, 9_000, pick=lambda previews: None) == plain
