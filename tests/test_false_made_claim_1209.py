"""경로 없이 「문서로 정리했습니다」 · 파일 0개 (2026-12-09 판 56cf6437).

운영 1,990판(파일을 시킨 판)에 대 봤다: 쓰기 도구만 보면 49판(대부분 헛걸림 — 창 조작 · 샌드박스 · 내려받기로 만든 판),
좁힌 판정은 3판(셋 다 실제로 파일이 없었다).
"""

from __future__ import annotations

from alture_jarvis.agent import _claims_a_file_it_never_made

READ = [{"tool": "browser_extract", "ok": True, "evidence": {"url": "https://example.com"}}]


def test_a_doc_claim_with_no_file_and_no_path_is_caught() -> None:
    assert _claims_a_file_it_never_made("조사 결과를 마크다운 문서로 정리했습니다.", READ) is True


def test_a_real_write_is_not_caught() -> None:
    steps = READ + [{"tool": "local_write_document", "ok": True,
                     "evidence": {"output_path": "C:/Users/x/Documents/Sonjari/a.md"}, "arguments": {"path": "C:/Users/x/a.md"}}]
    assert _claims_a_file_it_never_made("조사 결과를 마크다운 문서로 정리했습니다.", steps) is False


def test_files_made_another_way_are_not_caught() -> None:
    for tool in ("windows_execute_preview", "sandbox_run", "browser_download", "hwp_export_pdf"):
        assert _claims_a_file_it_never_made("엑셀 파일로 정리했습니다.", READ + [{"tool": tool, "ok": True}]) is False


def test_a_promise_is_not_a_claim() -> None:
    assert _claims_a_file_it_never_made("마크다운 문서로 정리하겠습니다.", READ) is False
