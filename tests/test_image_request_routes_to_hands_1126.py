"""「그림 한 장 그려 줘」가 라우터에서 말로 끝나지 않는다 (2026-11-26 밤 · 운영 반영 직후 실물).

「그림 하나 만들어주라」는 만들기 규칙에 걸려 손 있는 길로 갔지만, 「그림 한 장 그려 줘: 노을 지는 바닷가 등대」는
라우터 모델이 「그림을 직접 만들 기능이 없습니다」라고 도구 0걸음으로 답했다(그림 도구는 손 쪽에 있다).
그리는 동사가 붙은 그림 부탁은 손 있는 길로 보낸다 — 「이 그림 뭐야」처럼 그리는 말이 없는 것은 그대로.
운영 요청 6,053건에 대 보니 이 그물에 걸리는 6건 중 4건은 이미 만들기 · 조사 규칙이 받던 판이라, 그 뒤에 둔다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.api import create_app
from alture_jarvis.config import JarvisConfig
from alture_jarvis.runtime import _IMAGE_REQUEST

WANTS = [
    "그림 한 장 그려 줘: 노을 지는 바닷가 등대, 1024x1024.",
    "고양이 그려줘",
    "손자리 나의 기분을 상쾌하게 해줄 그림하나 만들어주라 ㅋㅋ",
    "썸네일 이미지 하나 생성해 줘",
    "please draw me a picture of a fox",
    "generate an image of a red car",
]
NOT_WANTS = [
    "이 그림 뭐야?",
    "그림 설명해 줘",
    "한글 문서에 그림 넣어 줘",
    "그림자 효과 어떻게 해?",
    "어제 그린 그림 파일 어디 있어",
    "이미지 용량 줄이는 법 알려 줘",
]


@pytest.mark.parametrize("text", WANTS)
def test_drawing_requests_are_caught(text: str) -> None:
    assert _IMAGE_REQUEST.search(text), text


@pytest.mark.parametrize("text", NOT_WANTS)
def test_talk_about_pictures_is_not_a_drawing_request(text: str) -> None:
    assert not _IMAGE_REQUEST.search(text), text


def _runtime(tmp_path: Path):
    config = JarvisConfig(
        runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
        control_token="test-token", camera_enabled=False, vision_enabled=False, voice_enabled=False,
        tts_enabled=False, camera_control_enabled=False, google_enabled=False, naver_blog_enabled=False,
    )
    return create_app(config, start_services=False).state.jarvis


class _Model:
    """라우터가 불리면 도구 없이 「기능이 없습니다」라고 답하는 모델 — 오늘 실물과 같은 말."""

    def __init__(self) -> None:
        self.calls = 0

    def chat_message(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        return {"content": "죄송합니다. 저는 그림을 직접 생성할 수 있는 기능이 없습니다.", "tool_calls": []}

    chat_message_stream = chat_message


def _with_image_tool(runtime, on: bool) -> None:
    runtime.genimage_tools.__class__ = type(
        "FakeGenImage", (runtime.genimage_tools.__class__,),
        {"active_ollama_tools": property(lambda self: [{"function": {"name": "gen_image"}}] if on else [])},
    )


def test_a_drawing_request_goes_to_the_hands_not_the_router(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    _with_image_tool(runtime, True)
    model = _Model()
    runtime.ollama = model
    route, answer, _ = runtime._general_route("그림 한 장 그려 줘: 노을 지는 바닷가 등대", "s1", job_id="job-1")
    assert route == "agent" and answer == ""
    assert model.calls == 0, "라우터 모델이 「기능이 없다」고 답할 기회가 없어야 한다"


def test_without_the_image_tool_the_router_still_answers(tmp_path: Path) -> None:
    """그림 기능이 꺼져 있고 받을 수도 없는 PC 에서는 예전처럼 — 손 쪽에도 그릴 도구가 없다."""
    runtime = _runtime(tmp_path)
    _with_image_tool(runtime, False)
    model = _Model()
    runtime.ollama = model
    route, _, _ = runtime._general_route("그림 한 장 그려 줘: 노을 지는 바닷가 등대", "s1", job_id="job-1")
    assert route == "answer" and model.calls == 1
