"""긴 페이지는 구간 목차로 넘긴다 (2026-12-08 대표 「구간을 나누고 선택지를 주자」).

맥 12-07 판 셋: 5,000자 발췌 뒤 보관된 나머지를 다시 읽은 적 0번 · 같은 페이지를 다시 열어 같은 앞부분만 받음.
PC: 3만 칸을 넘는 글은 앞에서 잘리고, 「아직 남았다 · 이렇게 더 읽어라」 칸이 본문 뒤에 있어 같이 잘려 나갔다.
"""
from __future__ import annotations

import json
from pathlib import Path

from alture_jarvis.result_budget import (
    SLOW_PAGE_DELIVERY_CHARS, ResultFiles, _sections, page_map, slow_page_chars,
)

_JOB = "job-page-map"


def _page(paragraphs: int = 90, tool: str = "browser_extract") -> dict:
    text = "".join(f"## 댓글 {i}\n사용자{i}: RTX 4080 16GB 에서 모델 {i} 를 돌렸더니 초당 {30 + i} 토큰이었다. " + "설명 " * 120 + "\n\n"
                   for i in range(paragraphs))
    comments = [{"author": f"u{i}", "score": i, "gist": "설명 " * 40} for i in range(paragraphs)]
    return {"ok": True, "tool": tool, "status": "ok", "error": "",
            "result": {"action": tool, "url": "https://example.com/t", "title": "16GB 실측", "text": text,
                       "char_count": len(text), "post_comments": comments,
                       "truncated": True, "remaining": 12000, "instruction": "더 읽으려면 offset 을 준다"}}


def test_a_long_page_becomes_sections_the_model_can_pick(tmp_path: Path) -> None:
    files = ResultFiles(tmp_path)
    page = _page()
    content, ref = files.for_model(_JOB, 3, page, page, 30_000)
    assert ref == "result://3/0"
    got = json.loads(content)
    result = got["result"]
    keys = list(result)
    # 이어 읽기 안내 칸은 본문 앞 — 잘려도 남는다
    assert keys.index("remaining") < keys.index("text") and keys.index("instruction") < keys.index("text")
    assert "post_comments" not in result, "본문과 겹치는 큰 칸은 원문 파일에만"
    assert len(content) <= 30_000 and result["sections"]
    blocks = _sections(page["result"]["text"])
    for section in result["sections"]:
        reread = files.page(_JOB, section["read"], section["max_chars"])["text"]
        assert reread == json.dumps(blocks[section["n"] - 1], ensure_ascii=False)[1:-1]
    shown = len(blocks) - len(result["sections"])
    assert result["text"] == "".join(blocks[:shown]), "순서대로 실을 땐 중간을 비우지 않는다"


def test_a_page_that_fits_is_delivered_as_is(tmp_path: Path) -> None:
    page = _page(paragraphs=3)
    content, ref = ResultFiles(tmp_path).for_model(_JOB, 2, page, page, 30_000)
    assert ref == "" and "sections" not in json.loads(content)["result"]


def test_other_tools_keep_the_old_preview(tmp_path: Path) -> None:
    page = _page(tool="local_read_text_file")
    content, _ref = ResultFiles(tmp_path).for_model(_JOB, 4, page, page, 30_000)
    assert content.startswith("[원문 일부.")


def test_slow_engine_picks_sections_that_match_the_request() -> None:
    page = _page()
    raw = json.dumps(page, ensure_ascii=False)
    mapped = json.loads(page_map(raw, 5, 9_000, "모델 33 토큰"))
    assert "댓글 33" in mapped["result"]["text"]
    assert len(json.dumps(mapped, ensure_ascii=False)) <= 9_000


def test_slow_page_budget_follows_measured_read_speed() -> None:
    assert slow_page_chars(None) == SLOW_PAGE_DELIVERY_CHARS
    assert slow_page_chars(150) == 9_000  # 맥 9B 실측 146~186 tok/s × 30초 × 2자
    assert slow_page_chars(10) == SLOW_PAGE_DELIVERY_CHARS
