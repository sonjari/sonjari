"""파일 · 폴더 경로 속 낱말은 갈 곳(사이트)이 아니다 (2026-11-26 실물).

과제 글 「문서\\손자리_발행\\2026-11-26_잡코리아\\발행목록.json 의 「인스타 1」을 …」에서 폴더 이름의 「잡코리아」가
「잡코리아에서 하기」 요구가 됐고, 끝에 「❌ 잡코리아에서 하기 — 거기서 아무것도 안 함」이 붙어 판이 「일부」가 됐다.

애매한 것의 판단 — 「사람인 폴더에 저장해 줘」: **요구를 그대로 둔다.** 까닭 셋.
  ① 경로 꼴(역슬래시 · 드라이브 · 확장자)이 없다. 「폴더」라는 낱말로 막으면 낱말 막기가 되고, 「사람인 북마크 폴더」 ·
     「사람인 스크랩 폴더에 담긴 공고」처럼 **그 사이트 안의 폴더**를 말하는 요청이 같이 빠진다.
  ② 헛 요구는 「흐림 · 일부」 판정 하나로 끝나지만, 진짜 장소를 빠뜨리면 그 사이트에 아예 안 간다 — 빠뜨리는 쪽이 더 비싸다.
  ③ 사람이 로컬 폴더를 말할 때는 보통 경로나 「내 문서 · 바탕화면」을 같이 쓴다 — 그 꼴은 이 고침이 잡는다.
"""

from __future__ import annotations

from alture_jarvis.plan import _looks_like_file_path, extract

KNOWN = {
    "잡코리아": ("jobkorea.co.kr",),
    "사람인": ("saramin.co.kr",),
    "깃허브": ("github.com",),
    "GitHub": ("github.com",),
}


def _sites(prompt: str) -> list[str]:
    return sorted(req.label for req in extract(prompt, known_sites=KNOWN) if req.kind == "site")


def test_the_real_case_folder_name_is_not_a_site() -> None:
    prompt = r"문서\손자리_발행\2026-11-26_잡코리아\발행목록.json 의 「인스타 1」을 발행 준비해 줘"
    assert "잡코리아에서 하기" not in _sites(prompt)


def test_a_named_site_still_makes_a_requirement() -> None:
    assert _sites("잡코리아에서 마케팅 공고 3개 찾아 엑셀로 정리해 줘") == ["잡코리아에서 하기"]


def test_a_site_name_inside_a_save_path_is_not_a_place() -> None:
    assert _sites(r"C:\x\잡코리아_결과.xlsx 로 저장해") == []
    assert _sites("잡코리아_결과.xlsx로 저장해 줘") == []
    assert _sites("D:/자료/깃허브/정리.md 파일을 읽고 요약해 줘") == []
    assert _sites("~/Documents/잡코리아/목록.csv 읽어 줘") == []


def test_the_site_and_a_path_with_the_same_name_together_keep_the_site() -> None:
    prompt = r"잡코리아에서 공고 3개 찾아 C:\out\잡코리아_결과.xlsx 로 저장해 줘"
    assert _sites(prompt) == ["잡코리아에서 하기"]


def test_slash_as_or_between_site_names_is_not_a_path() -> None:
    # 「사람인/잡코리아」는 「또는」이다 — 경로가 아니다.
    assert _sites("사람인/잡코리아에서 공고 찾아 줘") == ["사람인에서 하기", "잡코리아에서 하기"]


def test_a_web_address_is_a_place_not_a_path() -> None:
    assert not _looks_like_file_path("https://github.com/foo/bar")
    assert not _looks_like_file_path("github.com/foo/readme.md")
    assert not _looks_like_file_path("www.jobkorea.co.kr/list")
    # 주소만 댄 요청도 그 사이트가 갈 곳으로 남는다(주소 속 이름이 지워지면 안 된다).
    assert _sites("https://github.com/foo/bar 페이지에서 별 수 읽어 줘") == ["GitHub에서 하기"]


def test_an_ambiguous_folder_word_without_path_shape_stays() -> None:
    # 까닭은 위 모듈 글 — 경로 꼴이 없으면 사이트 요구를 그대로 둔다.
    assert _sites("사람인 폴더에 저장해 줘") == ["사람인에서 하기"]


def test_path_shapes() -> None:
    for token in (r"문서\a\b.json", r"C:\x", "D:/x", "./a", "../a", "~/a", "/Users/me/x", "결과.xlsx로", "「C:\\x\\y」"):
        assert _looks_like_file_path(token), token
    for token in ("사람인/잡코리아에서", "잡코리아에서", "yes24.com", "2026-11-26_잡코리아", "/"):
        assert not _looks_like_file_path(token), token
