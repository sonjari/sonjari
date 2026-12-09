import pytest

from alture_jarvis.answer_gate import named_sources
from alture_jarvis.plan import SITE_ALIASES, extract, firm_only


INCIDENT = (
    "손자리 그머지 우리 있다이가 그 깃허브에서 이제 그 스타를 이제 이번주에 12개로 기존보다 10개정도 늘었는데 "
    "드디어 이제 여기서 우리가 어떻게 마케팅 채널을 통해서 이제 증폭을 해야되는지 너가 다른 작은팀의 오픈소스 사례들을 종합해서 한번 알아봐주라"
)


@pytest.mark.parametrize(("prompt", "counts", "sites"), [
    (INCIDENT, [], []),
    ("어제 블로그에 글 3개 올렸는데 반응이 없어 이유 찾아줘", [], []),
    ("쿠팡에서 산 물건 2개가 고장 났는데 환불 규정 알아봐", [], []),
    ("깃허브에서 스타 많은 저장소 12개 이상 열어 읽고 정리해", [12], ["깃허브"]),
    ("사람인에서 공고 5개 찾아 엑셀로", [5], ["사람인"]),
    ("유튜브에서 영상 3개 요약", [3], ["유튜브"]),
    ("레딧에서 글 8개 올렸는데 깃허브에서 사례 4개 찾아줘", [4], ["깃허브"]),
    ("레딧에서 글 8개 올렸는데 레딧에서 다른 글 2개 찾아줘", [2], ["레딧"]),
    ("레딧에서 글 3개 올렸는데 그 글들을 각각 열어 읽고 요약해", [3], ["레딧"]),
    ("깃허브에서 저장소 3개 찾아줘. 레딧에서 글 2개 올렸는데 반응이 없어 이유 찾아줘", [3], ["깃허브"]),
    ("구글에서 문서를 보고 자료 2개를 이미 보냈지만 다른 사례를 찾아줘", [], ["구글"]),
    ("레딧에서 사람들이 보고했지만 실제로는", [], ["레딧"]),
    ("레딧에서 글 3개 찾아보려 했는데 대신 찾아줘", [3], ["레딧"]),
    ("레딧에서 글 3개 모았는데 표로 정리해 줘", [3], ["레딧"]),
    ('깃허브에서 글 3개 찾아줘. 검색어는 “어제 올렸는데 반응이 없어”로 해줘', [3], ["깃허브"]),
    ("레딧에서, 완료됐다고 보고했지만 뒤늦게 실패를 발견한 사례 5개 찾아줘", [5], ["레딧"]),
])
def test_requested_counts_and_sources(prompt, counts, sites):
    sources = named_sources(prompt)
    requirements = extract(prompt, has_named_source=bool(sources), own_from=prompt)
    assert [r.target for r in firm_only(requirements) if r.kind == "count"] == counts
    assert sources == sites
    assert {r.target for r in firm_only(requirements) if r.kind == "site"} == {
        SITE_ALIASES[site] for site in sites if site in SITE_ALIASES
    }
    if "엑셀" in prompt:
        assert any(r.kind == "artifact" and ".xlsx" in r.target for r in requirements)


@pytest.mark.parametrize(("prompt", "expected"), [
    (INCIDENT, {"12개 이상 직접 열어 읽기", "깃허브에서 하기"}),
    ("어제 블로그에 글 3개 올렸는데 반응이 없어 이유 찾아줘", {"3개 이상 직접 열어 읽기"}),
    ("쿠팡에서 산 물건 2개가 고장 났는데 환불 규정 알아봐", {"2개 이상 직접 열어 읽기", "쿠팡에서 하기"}),
    ("레딧에서 글 8개 올렸는데 깃허브에서 사례 4개 찾아줘", {"레딧에서 하기"}),
])
def test_background_candidates_remain_in_the_record(prompt, expected):
    requirements = extract(prompt, has_named_source=bool(named_sources(prompt)))
    mentions = {r.label for r in requirements if (r.grade, r.origin) == ("soft", "mention")}
    assert expected <= mentions


def test_incident_can_complete_after_one_independent_source(tmp_path):
    from alture_jarvis.agent import BrowserAgent
    from alture_jarvis.config import JarvisConfig
    from alture_jarvis.events import EventBus
    from alture_jarvis.jobs import JobStore
    from test_agent import FakeBrowser
    from test_goal_met_gives_the_model_one_closing_turn import _ReadGateway, _ReadTools

    class ResearchModel:
        def chat_messages(self, messages, **kwargs):
            if not gateway.reads:
                return {"role": "assistant", "content": "", "tool_calls": [{"function": {
                    "name": "browser_read", "arguments": {"url": "https://example.org/team-study"},
                }}]}
            return {"role": "assistant", "content": "작은 팀의 공개 사례를 종합하면, 개발 커뮤니티에 사용 예시를 공유하고 유입 경로별 반응을 비교하는 방법이 있습니다."}

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    store = JobStore(tmp_path / "jarvis.db")
    gateway = _ReadGateway()
    agent = BrowserAgent(config, ResearchModel(), gateway, FakeBrowser(), _ReadTools(), store, EventBus())
    job = store.create_job("chat", "agent", {"prompt": INCIDENT})
    store.claim_next()
    result = agent.run(INCIDENT, job_id=job["id"], origin="workspace",
                       must_observe=True, observe_reasons=frozenset({"web"}))
    v = result.verification
    assert gateway.reads == ["https://example.org/team-study"]
    assert {(r["kind"], r["origin"], r["met"]) for r in v["plan_soft"]} == {
        ("count", "mention", False), ("site", "mention", False),
    }
    assert [(r["kind"], r["met"]) for r in v["plan"]["items"]] == [("observe", True)]
    assert v["completion_state"] == "complete"
    assert "못 한 것" not in v["checks_line"] and "못 한 것" not in result.answer
