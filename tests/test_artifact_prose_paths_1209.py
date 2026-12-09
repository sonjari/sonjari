"""글 속 기술 이름을 파일 경로로 읽지 않는다 (2026-12-09 판 fb3a5aa0 「JavaScript/React/Node.js」).

코드를 만지지 않은 판에서 루트 없는 상대 경로는 문서 · 그림 · 소리 확장자일 때만 「만들었다」 주장이다.
코드 판은 옛 그대로(`src/app.py` 는 진짜 주장일 수 있다).
"""

from __future__ import annotations

from pathlib import Path

from alture_jarvis import artifact_claims as A


def _wrote(path: Path) -> list[dict]:
    return [{"tool": "local_write_document", "ok": True, "evidence": {"output_path": str(path)}, "arguments": {"path": str(path)}}]


def test_a_tech_stack_is_not_a_missing_file(tmp_path: Path) -> None:
    doc = tmp_path / "위시켓_분석.docx"
    doc.write_bytes(b"x")
    answer = f"문서를 만들었습니다: `{doc}`\n자주 요구되는 기술: JavaScript/React/Node.js · Next.js/Node.js"
    checked, missing = A.check_creation(answer, _wrote(doc))
    assert missing == [] and checked == answer


def test_a_relative_document_claim_is_still_checked(tmp_path: Path) -> None:
    answer = "엑셀 파일을 만들었습니다: Documents/여수_회계_채용공고_3건.xlsx"
    checked, missing = A.check_creation(answer, [{"tool": "browser_extract", "ok": True}])
    assert missing == ["Documents/여수_회계_채용공고_3건.xlsx"]


def test_code_runs_keep_checking_relative_code_paths(tmp_path: Path) -> None:
    steps = [{"tool": "local_apply_edit", "ok": True, "arguments": {"path": str(tmp_path / "src" / "a.py")}}]
    checked, missing = A.check_creation("수정을 완료했습니다: src/unrelated.py", steps)
    assert missing == ["src/unrelated.py"]
