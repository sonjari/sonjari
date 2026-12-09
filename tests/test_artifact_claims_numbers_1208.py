"""「16GB / Qwen3.8」은 파일 경로가 아니다 (2026-12-08 PC 판 3b3088e5 — 「영수증 없는 파일 `/ Qwen3.8`」 헛경고 두 번).

역검증(운영 답 전체): PC 5,979 중 165 · 맥 484 중 69 가 달라졌고, 빠진 후보는 숫자 · 빗금 조각(「/ 출력 $1.20」 · 「2.5/3.8」 ·
「Qwen/Qwen3.8」 · 「~2.3K」)이었다. 새로 잡힌 7개 중 5개는 조각나 잡히던 진짜 경로(.gguf · Unity.app · .cs)를 통째로 잡은 것이다.
"""
from alture_jarvis.artifact_claims import _creation_paths, check_creation


def test_slash_then_space_and_a_numeric_suffix_are_not_paths() -> None:
    answer = "| 4060 Ti 16GB / Qwen3.8 27B | 30 tok/s | 2.5/3.8 점 · 입력 $0.30/$1.20 |\n문서를 만들었습니다."
    assert _creation_paths(answer) == []
    assert check_creation(answer, []) == (answer, [])


def test_real_files_are_still_claims() -> None:
    answer = "보고서를 `C:\\Users\\me\\Documents\\Sonjari\\16gb_report.md` 로 저장했습니다. 그림은 out/chart.png 입니다."
    assert _creation_paths(answer) == ["C:\\Users\\me\\Documents\\Sonjari\\16gb_report.md", "out/chart.png"]


def test_audio_and_video_extensions_with_digits_still_count() -> None:
    assert _creation_paths("영상을 renders/intro.mp4 로 만들었습니다.") == ["renders/intro.mp4"]
