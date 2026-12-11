from dataclasses import replace

import pytest

from alture_jarvis import plan


_PROMPT = (
    "크롬에서 아래 5개 주소만 직접 열어 글과 댓글을 읽고(다른 검색은 하지 말 것), 16GB 그래픽카드(4060 Ti 16GB · "
    "4070 Ti Super · 4080 · 5070 Ti · 5080 등)로 로컬 모델을 실제로 돌린 사용자 실측을 모아 문서 하나로 만들어 줘. "
    "실측마다 모델 이름 · 양자화 · 컨텍스트 길이 · 시스템 램으로 넘겼는지(오프로딩) · 속도(읽기 · 쓰기 구분) · 도구 호출이 "
    "실패했다는 보고가 있는지를 적고 원문 주소를 붙여 줘. 하지 말 것: 16GB 가 아닌 카드의 숫자를 16GB 실측처럼 적기, 원문에 없는 숫자 채우기.\n"
    "1. https://www.reddit.com/r/LocalLLaMA/comments/1xqjenw/anyone_running_local_ai_on_16gb_vram/\n"
    "2. https://www.reddit.com/r/LocalLLM/comments/1y6eawp/running_local_agents_with_16gb_vram_and_64gb_ram/\n"
    "3. https://www.reddit.com/r/LocalLLaMA/comments/1y6dgwx/resources_flyx_1m_context_on_a_16gb_gpu_32gb_ram/\n"
    "4. https://github.com/ggml-org/llama.cpp/issues/34012\n"
    "5. https://github.com/ggml-org/llama.cpp/issues/33970"
)
_URLS = tuple(line.split(maxsplit=1)[1] for line in _PROMPT.splitlines()[1:])
# 운영 표에 영문 Reddit 이름이 없어 reddit.com 주소만으로는 사이트 요구가 생기지 않았다.
_KNOWN_SITES = {"GitHub": ("github.com",), "깃허브": ("github.com",), "레딧": ("reddit.com",)}


def _extract(text: str, **options) -> list[plan.Requirement]:
    return plan.extract(
        " ".join(text.split()), own_from=text, has_named_source=True, known_sites=_KNOWN_SITES, **options,
    )


def test_the_named_source_count_includes_all_five_read_addresses():
    requirements = _extract(_PROMPT)
    source_file = r"C:\Users\x\Documents\Sonjari\16GB_VRAM_실측_모음.md"
    sources = [*_URLS, "result://5/31303", source_file]
    [(count, ok, saw)] = [
        row for row in plan.check(requirements, sources=sources, steps=[]) if row[0].kind == "count"
    ]
    assert ok and saw.startswith("5개 읽음"), saw
    assert (count.target, count.source_scope, len(count.listed_urls)) == (5, "web", 5)
    assert count.label == "5개 이상 직접 열어 읽기"
    assert (count.grade, count.origin) == ("firm", "address")

    old = [replace(req, listed_urls=(), source_scope="") if req is count else req for req in requirements]
    assert [(ok, saw) for req, ok, saw in plan.check(old, sources=sources, steps=[]) if req.kind == "count"] == [
        (False, "2개 읽음")
    ]


def test_the_written_markdown_fills_the_artifact_requirement(tmp_path):
    path = tmp_path / "16GB_VRAM_실측_모음.md"
    path.write_text("# 실측 모음\n\n읽은 페이지의 실측을 정리했습니다.", encoding="utf-8")
    steps = [{"tool": "local_write_document", "ok": True, "evidence": {"path": str(path), "verified": True}}]
    [(_, ok, saw)] = [
        row for row in plan.check(_extract(_PROMPT), sources=[], steps=steps) if row[0].kind == "artifact"
    ]
    assert ok, saw


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (_PROMPT, ()),
        ("main.cpp 를 고쳐서 컴파일되게 해 줘.", (".cpp",)),
        (
            "https://github.com/ggml-org/llama.cpp/issues/1 와 https://github.com/ggml-org/llama.cpp/issues/2 "
            "를 열어 읽고 워드 파일로 만들어 줘.",
            (".docx",),
        ),
        (
            "https://example.com/docs/guide.md 와 https://example.org/docs/guide.md "
            "를 열어 읽고 요약 문서를 만들어 줘.",
            (),
        ),
        (
            "https://example.com/csv 와 https://example.org/markdown 를 열어 읽고 요약 문서를 만들어 줘.",
            (),
        ),
    ],
)
def test_artifact_formats_come_from_the_request_outside_addresses(text, expected):
    assert plan.artifact_extensions(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("내 문서 폴더의 파일 3개를 읽고 핵심만 정리해 줘.", [(3, "local", ())]),
        (
            "로컬 문서 3개와 웹 자료 3개를 읽고 비교해 줘. https://a.com/x https://b.com/y",
            [(3, "local", ()), (3, "web", ())],
        ),
        ("크롬에서 아래 5개를 읽고 정리해 줘.\n1. https://a.com/x\n2. https://b.com/y", [(5, "", ())]),
        (
            "아래 목록에서 공고 2개를 골라 열어 읽고 정리해 줘.\n1. https://a.com/x\n2. https://b.com/y\n3. https://c.com/z",
            [(2, "", ())],
        ),
    ],
)
def test_other_counts_keep_their_original_scope_and_target(text, expected):
    assert [(req.target, req.source_scope, req.listed_urls) for req in _extract(text) if req.kind == "count"] == expected


def test_reference_addresses_in_the_code_tab_do_not_bind_a_count():
    assert not any(req.listed_urls for req in _extract(_PROMPT, code_workspace=True))


def test_one_answer_row_does_not_undo_five_read_addresses():
    listed_count = plan.Requirement(
        "count", "적어 준 주소 5곳을 하나씩 직접 열어 읽기", 5,
        grounding_required=True, source_scope="web", listed_urls=_URLS,
    )
    ordinary_count = replace(listed_count, label="5개 이상 직접 열어 읽기", listed_urls=(), source_scope="")
    sources = [*_URLS, "https://example.com/another-page"]
    answer = "- 실측 결과를 문서 한 곳에 정리했습니다."

    assert plan.check([listed_count], sources=sources, steps=[], answer=answer)[0][1:] == (
        True, "6개 읽음 · 답에 1개",
    )
    assert plan.check([ordinary_count], sources=sources, steps=[], answer=answer)[0][1:] == (
        False, "6개 읽음 · 답에 1개",
    )
    assert plan.check(
        [listed_count], sources=sources, steps=[], answer=answer, listed_entities_grounded=False,
    )[0][1] is False
