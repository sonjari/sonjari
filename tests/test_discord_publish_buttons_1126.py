"""디스코드 승인 단추 — 레시피 실행 · 발행 카드에만, 맡긴 사람만, 한 번만 (2026-11-26 대표 「앱 창 · 디스코드 단추 둘 다」).

설계: docs/설계_레시피_발행승인_2026-11-26.ko.md §5 · §8-③. 기본(app_only)은 그대로 승인 문을 부르지 않는다.
"""

from __future__ import annotations

import asyncio
import io
import json
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from alture_jarvis.messaging.base import BasePlatformAdapter, MessageEvent, SendResult, SessionMap
from alture_jarvis.messaging.bridge import BUTTON_TOOLS, SonjariBackend, TaskRunner

OWNER = "111111111111111111"
STRANGER = "999999999999999999"


def _png() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (400, 600), (200, 200, 200)).save(buffer, "PNG")
    return buffer.getvalue()


class Adapter(BasePlatformAdapter):
    name = "fake"

    def __init__(self, cards_work: bool = True) -> None:
        super().__init__()
        self.sent: list[str] = []
        self.cards: list[dict[str, Any]] = []
        self.cards_work = cards_work

    async def connect(self) -> bool:
        return True

    async def disconnect(self) -> None:
        return None

    async def send(self, chat_id: str, content: str, reply_to: Optional[str] = None,
                   metadata: Optional[dict[str, Any]] = None) -> SendResult:
        self.sent.append(content)
        return SendResult(success=True, message_id=str(len(self.sent)))

    async def get_chat_info(self, chat_id: str) -> dict[str, Any]:
        return {"name": "fake", "type": "dm"}

    async def send_approval_card(self, chat_id: str, text: str, image_path: Optional[str], approve_id: str,
                                 deny_id: str, approve_label: str, deny_label: str) -> SendResult:
        image_ok = bool(image_path) and Path(image_path).is_file() and Path(image_path).stat().st_size > 0
        self.cards.append({"text": text, "image": image_ok, "approve": approve_id, "deny": deny_id,
                           "labels": (approve_label, deny_label)})
        return SendResult(success=self.cards_work, message_id="card", error="" if self.cards_work else "boom")


class Backend:
    """승인 대기 → (단추로 결정이 오면) 끝. 결정 POST 와 사진 GET 을 센다."""

    def __init__(self, tool: str = "site_publish") -> None:
        self.tool = tool
        self.decisions: list[tuple[str, bool]] = []
        self.requests: list[httpx.Request] = []
        self.polls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "POST" and path == "/v1/chat":
            return httpx.Response(200, json={"id": "job-1"})
        if request.method == "GET" and path == "/v1/jobs/job-1":
            self.polls += 1
            status = "completed" if self.decisions or self.polls > 6 else "waiting_approval"
            return httpx.Response(200, json={"id": "job-1", "status": status, "result": {"answer": "끝"} if status == "completed" else {}})
        if request.method == "GET" and path == "/v1/jobs/job-1/live":
            return httpx.Response(200, json={})
        if request.method == "GET" and path == "/v1/approvals":
            return httpx.Response(200, json=[{
                "nonce": "N-1", "job_id": "job-1", "tool_name": self.tool, "expires_at": time.time() + 1800,
                "arguments": {"site": "instagram_post", "action": "run", "params": {"text": "안녕"}},
                "proof": {"button": "공유하기", "screenshot": "C:/evidence/x.png"},
            }])
        if request.method == "GET" and path == "/v1/approvals/N-1/shot":
            return httpx.Response(200, content=_png(), headers={"content-type": "image/png"})
        if request.method == "POST" and path == "/v1/approvals/N-1":
            approve = bool(json.loads(request.content)["approve"])
            self.decisions.append(("N-1", approve))
            return httpx.Response(200, json={"nonce": "N-1", "status": "approved" if approve else "denied"})
        return httpx.Response(404, json={})

    def backend(self) -> SonjariBackend:
        return SonjariBackend("http://127.0.0.1:8091", "tok", client=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)))

    def approval_posts(self) -> list[str]:
        return [r.url.path for r in self.requests if r.method == "POST" and r.url.path.startswith("/v1/approvals/")]


def _event(text: str = "인스타 2번 올려") -> MessageEvent:
    return MessageEvent(text=text, chat_id="500", user_id=OWNER, session_key=f"dm-{OWNER}", message_id="42", lang="ko")


async def _press_when_card(runner: TaskRunner, adapter: Adapter, which: str, who: str, out: list) -> None:
    for _ in range(200):
        if adapter.cards:
            out.append(await runner.approval_click(adapter.cards[0][which], who))
            return
        await asyncio.sleep(0)


def _run(approvals: str, tool: str = "site_publish", *, which: str = "approve", who: str = OWNER,
         cards_work: bool = True) -> tuple[Adapter, Backend, list]:
    adapter, fake = Adapter(cards_work), Backend(tool)

    async def sleep(_sec: float) -> None:
        await asyncio.sleep(0)

    runner = TaskRunner(adapter, fake.backend(), SessionMap(None), approvals=approvals, poll_sec=0, typing_every=0, sleep=sleep)
    replies: list = []

    async def main() -> None:
        await asyncio.gather(runner.run_task(_event()), _press_when_card(runner, adapter, which, who, replies))

    asyncio.run(main())
    return adapter, fake, replies


def test_only_recipe_run_and_publish_get_buttons() -> None:
    assert BUTTON_TOOLS == frozenset({"site_run", "site_publish"})


def test_app_only_never_shows_buttons_or_decides() -> None:
    adapter, fake, _ = _run("app_only")
    assert adapter.cards == []
    assert fake.approval_posts() == []
    assert any("PC 앱 화면에서 승인을 기다리고" in text for text in adapter.sent)


def test_buttons_publish_card_has_the_picture_and_the_button_name() -> None:
    adapter, fake, replies = _run("buttons")
    card = adapter.cards[0]
    assert card["image"] is True, "발행 카드는 완성 화면 사진이 붙는다"
    assert "공유하기" in card["text"] and "되돌릴 수 없습니다" in card["text"]
    assert "N-1" not in card["approve"] and "N-1" not in card["deny"], "승인 nonce 는 디스코드로 안 나간다"
    assert fake.decisions == [("N-1", True)]
    assert replies[0][1] is True


def test_stop_on_a_publish_card_says_the_composer_is_left_alone() -> None:
    _adapter, fake, replies = _run("buttons", which="deny")
    assert fake.decisions == [("N-1", False)]
    assert "작성 창은 그대로" in replies[0][0]


def test_someone_else_pressing_decides_nothing() -> None:
    adapter, fake, replies = _run("buttons", who=STRANGER)
    assert fake.decisions == []
    assert replies[0][1] is False
    assert adapter.cards, "카드는 갔다 — 맡긴 사람만 누를 수 있다"


def test_a_mail_card_never_gets_buttons_even_in_buttons_mode() -> None:
    adapter, fake, _ = _run("buttons", tool="google_gmail_send")
    assert adapter.cards == []
    assert fake.approval_posts() == []


def test_a_card_that_fails_to_send_falls_back_to_the_app_text() -> None:
    adapter, fake, _ = _run("buttons", cards_work=False)
    assert any("PC 앱 화면에서 승인을 기다리고" in text for text in adapter.sent)
    assert fake.approval_posts() == []


def test_one_ticket_works_once() -> None:
    adapter, fake = Adapter(), Backend()
    runner = TaskRunner(adapter, fake.backend(), SessionMap(None), approvals="buttons", poll_sec=0)

    async def main() -> tuple:
        pending = await fake.backend().pending_approval("job-1")
        assert await runner._approval_card(_event(), "job-1", pending)
        card = adapter.cards[0]
        first = await runner.approval_click(card["approve"], OWNER)
        second = await runner.approval_click(card["approve"], OWNER)
        sibling = await runner.approval_click(card["deny"], OWNER)
        return first, second, sibling

    first, second, sibling = asyncio.run(main())
    assert first[1] is True and second[1] is False and sibling[1] is False
    assert fake.decisions == [("N-1", True)]


def test_a_run_card_shows_file_names_not_this_pcs_folders() -> None:
    adapter, fake = Adapter(), Backend("site_run")
    runner = TaskRunner(adapter, fake.backend(), SessionMap(None), approvals="buttons", poll_sec=0)
    pending = {"nonce": "N-1", "job_id": "job-1", "tool_name": "site_run", "expires_at": time.time() + 60,
               "arguments": {"site": "instagram_post", "action": "run",
                             "params": {"image": r"C:\Users\someone\Pictures\post.png", "text": "새 기능 a/b"}}}
    assert asyncio.run(runner._approval_card(_event(), "job-1", pending))
    text = adapter.cards[0]["text"]
    assert "post.png" in text and "someone" not in text and "Users" not in text
    assert "새 기능 a/b" in text
    assert adapter.cards[0]["image"] is False, "실행 카드에는 사진을 안 붙인다(아직 작성 전)"


class _Interaction:
    def __init__(self, custom_id: str, user_id: str) -> None:
        self.data = {"custom_id": custom_id}
        self.user = type("U", (), {"id": int(user_id)})()
        self.log: list[str] = []
        outer = self

        class Response:
            async def defer(self, **_kw: Any) -> None:
                outer.log.append("defer")

        class Followup:
            async def send(self, text: str, **_kw: Any) -> None:
                outer.log.append(f"send:{text}")

        class Message:
            async def edit(self, **kw: Any) -> None:
                outer.log.append(f"edit:{kw}")

        self.response, self.followup, self.message = Response(), Followup(), Message()


def test_the_discord_adapter_answers_within_three_seconds_then_removes_buttons() -> None:
    from alture_jarvis.messaging.base import AccessPolicy
    from alture_jarvis.messaging.discord_adapter import DiscordAdapter

    adapter = DiscordAdapter("x" * 59, policy=AccessPolicy([OWNER]), sessions=SessionMap(None))
    seen: list[tuple[str, str]] = []

    async def click(custom_id: str, user_id: str) -> tuple[str, bool]:
        seen.append((custom_id, user_id))
        return "승인했습니다", True

    adapter.set_approval_click_handler(click)
    mine = _Interaction("sonjari-approval:abc", OWNER)
    stranger = _Interaction("sonjari-approval:abc", STRANGER)
    other = _Interaction("someone-elses-button", OWNER)
    asyncio.run(adapter._on_component(mine))
    asyncio.run(adapter._on_component(stranger))
    asyncio.run(adapter._on_component(other))
    assert mine.log[0] == "defer", "본체에 전하기 전에 먼저 받아 둔다(디스코드 3초 제한)"
    assert mine.log[1] == "send:승인했습니다" and mine.log[2] == "edit:{'view': None}"
    assert stranger.log == [] and other.log == []
    assert seen == [("sonjari-approval:abc", OWNER)]
