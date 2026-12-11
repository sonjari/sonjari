"""첫 과제의 실제 본문 전달과 페이지 찾기 설계 비교에 쓰는 가짜 자료."""
import json
from alture_jarvis.result_budget import MAC_SMALL_PREFILL_TOK_S, slow_page_chars  # 12-08 잰 속도 × 30초
from types import SimpleNamespace

import pytest

from alture_jarvis import mac_front
from alture_jarvis.browser import found_block
from alture_jarvis.observations import ObservationStore
from alture_jarvis.result_budget import SLOW_PAGE_DELIVERY_CHARS, excerpt_page
from test_coding_pushback_narrows_hands import _agent


LOCAL = "http://127.0.0.1:11434"
MAC_MODEL = "sonjari-text-qwen3.5-9b-q3"
PC_MODEL = "Swift-27B"
ASK = "세 광역시의 주민등록 인구와 집계 기준 시점, 출처 주소를 엑셀로 정리해 줘."
SAMPLES = (
    ("부산", "3,224,242명", "2026년 11월", "집계 기준 시점", 0),
    ("인천", "3,046,754명", "2026년 10월", "통계 작성 시점", 0),
    ("대전", "1,442,228명", "2026년 9월", "집계 기준 시점", 3),
)


def page(sample):
    city, count, date, date_label, distance = sample
    filler = ("이 절은 지형과 교통, 문화 시설의 배치를 설명한다. " * 5).strip()
    contents = ["개요", "연혁", "지리", "통계", "교통", "문화"]
    labels = ["주민등록 인구", date_label]
    body = "\n".join([
        *([filler] * 80),
        "통계", labels[0], count, date_label,
        *(["행정동 집계를 합쳐 월말에 공개하는 표다."] * distance),
        date,
        *([filler] * 100),
    ])
    url = f"https://example.test/wiki/{city}광역시"
    title = f"{city}광역시"
    return (
        {"ok": True, "tool": "browser_open_result", "result": {"url": url, "title": title, "text": body}},
        {"url": url, "title": title, "목차": contents, "정보 상자 칸": labels},
    )


def compare_page(sample):
    """지도는 DOM에서 제목과 라벨을 완벽히 얻은 경우를 가정한다."""
    _, count, date, date_label, _ = sample
    observed, outline = page(sample)
    body = observed["result"]["text"]
    excerpt = excerpt_page(observed, ASK, SLOW_PAGE_DELIVERY_CHARS - 1000)
    excerpt["result_note"] = '페이지 발췌. 더 필요하면 local_read_text_file(path="result://1/0")로 원문을 읽는다.'
    exact, _ = found_block(body, ["주민등록 인구", date_label])
    broad, _ = found_block(body, ["인구", "기준 시점"])
    miss, _ = found_block(body, ["상주인구", "기준일"])
    return {
        name: (len(text), count in text, date in text)
        for name, text in {
            "excerpt": json.dumps(excerpt, ensure_ascii=False),
            "map": json.dumps(outline, ensure_ascii=False),
            "exact": exact, "broad": broad, "miss": miss,
        }.items()
    }


@pytest.mark.parametrize("sample", SAMPLES, ids=["busan", "incheon", "daejeon"])
def test_comparison_keeps_the_fixture_answers_and_exposes_lookup_misses(sample):
    result = compare_page(sample)
    assert result["excerpt"][1:] == (True, True)
    assert result["exact"][1:] == (True, sample[-1] == 0)
    assert result["miss"][1:] == (False, False)


@pytest.mark.parametrize(("small_mac", "endpoint", "tag", "rate", "pinned", "shortened"), [
    (True, LOCAL, MAC_MODEL, None, "", True),
    (False, LOCAL, PC_MODEL, None, "", False),
    (False, LOCAL, MAC_MODEL, None, "", False),
    (True, LOCAL, MAC_MODEL, 735, "", False),
    (True, LOCAL, MAC_MODEL, 105, "", True),
    (True, "http://127.0.0.1:8091/v1/home-llm", MAC_MODEL, None, "", False),
    (True, "http://127.0.0.1:11437", MAC_MODEL, None, "", False),
    (True, "http://home-pc:11434", MAC_MODEL, None, "", False),
    (True, LOCAL, MAC_MODEL, None, PC_MODEL, False),
    (True, LOCAL, "qwen3.5:19b", None, "", False),
], ids=[
    "cold-mac", "cold-pc-27b", "cold-pc-9b", "fast-measurement-wins", "slow-measurement", "home-proxy",
    "engine-bridge", "remote-ollama", "pinned-27b", "larger-model",
])
def test_first_page_delivery_uses_the_local_9b_default_only_when_unmeasured(
    tmp_path, monkeypatch, small_mac, endpoint, tag, rate, pinned, shortened,
):
    agent, _, _ = _agent(tmp_path, SimpleNamespace(pinned_model=pinned))
    agent.observations = ObservationStore(data_dir=tmp_path)
    agent.config.ollama_base_url = endpoint
    agent.config.model_roles = {"chat": tag}
    monkeypatch.setattr(mac_front, "small_apple_silicon", lambda: small_mac)
    monkeypatch.setattr("alture_jarvis.agent.usual_new_token_rate", lambda *_: rate)
    monkeypatch.setattr(agent, "_result_allowance", lambda *_: 30_000)
    observation, _ = page(SAMPLES[0])
    messages = []
    steps = []
    agent._record_observation(
        job_id="j", name="browser_open_result", arguments={}, step_number=1,
        label="본문", observation=observation, steps=steps, messages=messages,
        evidence_urls=[], last_action_ids={}, tool_numbers=set(), tool_numbers_body=set(), write_request=ASK,
    )
    if shortened:
        assert len(messages[-1]["content"]) <= slow_page_chars(rate or MAC_SMALL_PREFILL_TOK_S) and steps[-1]["result_file"] == "result://1/0"
        assert steps[-1]["page_excerpt"]["prefill_tok_s"] == rate
        assert steps[-1]["page_excerpt"]["mac_default"] is (rate is None)
        assert SAMPLES[0][1] in messages[-1]["content"] and SAMPLES[0][2] in messages[-1]["content"]
    else:
        assert messages[-1]["content"] == json.dumps(observation, ensure_ascii=False)
        assert not steps[-1].get("page_excerpt")
