"""운영 검토의 원문 입력을 최종 응답·완료 상태·확인 여부에서 재현한다."""
import json

import pytest

from test_subject_evidence_1201 import ANSWER, CALENDAR, FARE, REQUEST, extracted, finish


def grid(head, rows):
    return "\n".join("| " + " | ".join(row) + " |" for row in (head, ["---"] * len(head), *rows))


def table(head, rows, title=""):
    return extracted([[label] for label in head], rows, title)


ROUND = grid(["회차"], [["제3회"]])
PRODUCTS = [["봄빛", "8,000원"], ["여름빛", "5,000원"]]
GRADES = [["기사", "제3회"], ["산업기사", "제4회"]]
SHARED = table(["상품명", "가격", "적용 대상"],
               [["봄빛", "7,000원", "단품"], ["여름빛", "5,000원", "봄빛·여름빛 공동행사 가격"]])
MIXED_FARE = dict(table(["운임"], [["57,000원"]], "편도 운임표"),
                  text="[왕복]\n운임: 57,000원\n[편도]\n운임: 57,000원")


@pytest.mark.parametrize("goal,answer,source", [
    pytest.param(REQUEST, ROUND, extracted([[], []], [["12.11", "기사 제1회 실기, 기사, 산업기사, 기능사 제3회 공통 실기"]]), id="shared-list"),
    pytest.param("정보처리기사 일정을 알려줘", ROUND, extracted([[], []], [["12.11", "기사 제1회 실기, 기사·산업기사 제3회 실기, 기능사 제3회 실기"]]), id="shared-dot"),
    pytest.param("정보처리기사 2026년 필기 일정을 알려줘", grid(["회차", "필기시험"], [["제3회", "2026.08.22"]]),
                 table(["날짜", "일정"], [["2026.08.22", "기사 3회 필기"], ["2025.01.01", "기술사 제3회 필기, 기사 제1회 실기"]]), id="year-and-phase"),
    pytest.param(REQUEST, ROUND, table(["등급", "회차"], [["기사", "제1회"], ["국가기술자격", "제3회"]], "국가기술자격 전체 · 전 등급 공통 회차"), id="parent-row"),
    pytest.param("기사 회차를 알려줘", ROUND, extracted([["기사", "회차"], ["국가기술자격", "회차"]], [["제1회", "제3회"]], "국가기술자격 전체 · 전 등급 공통 회차"), id="parent-header"),
    pytest.param(REQUEST, ROUND, table(["종목", "회차"], [["정보처리기사", "제1회"], ["Engineer Information Processing", "제3회"]]), id="english-alias"),
    pytest.param(REQUEST, ROUND, table(["종목", "회차"], [["정보처리기사", "제1회"], ["정처기", "제3회"]]), id="short-alias"),
    pytest.param("봄빛 가격과 같은 표의 다른 상품 가격도 알려줘", grid(["상품명", "가격"], PRODUCTS), table(["상품명", "가격"], PRODUCTS), id="named-output-rows"),
    pytest.param("봄빛 공동행사 가격을 알려줘", grid(["가격"], [["5,000원"]]), SHARED, id="applicable-products"),
    pytest.param("왕복 요금을 알려줘", FARE, MIXED_FARE, id="body-and-table"),
    pytest.param("기사와 산업기사 일정을 알려줘", grid(["등급", "회차"], GRADES), table(["등급", "회차"], GRADES), id="two-correct-subjects"),
])
def test_supported(tmp_path, goal, answer, source):
    result = finish(tmp_path, goal, answer, source)
    assert not result.verification.get("subject_conflicts")
    assert result.verification["completion_state"] != "partial"
    assert result.verification["verified"]


@pytest.mark.parametrize("goal,answer,source,count", [
    pytest.param("기사와 산업기사 일정을 알려줘", grid(["등급", "회차"], [["기사", "제4회"], ["산업기사", "제3회"]]),
                 table(["등급", "회차"], GRADES), 2, id="swapped-rounds"),
    pytest.param("What is the price of Maple?", grid(["Price"], [["$20"]]), table(["Product", "Price"], [["Maple", "$10"], ["Willow", "$20"]]), 1, id="english-product"),
    pytest.param("서울에서 부산까지 첫차를 알려줘", grid(["첫차"], [["06:40"]]),
                 table(["출발", "도착", "첫차"], [["서울", "부산", "07:20"], ["부산", "서울", "06:40"]]), 1, id="opposite-direction"),
    pytest.param("왕복 요금을 알려줘", "조회 결과 왕복 운임은 57,000원입니다.", table(["운임"], [["57,000원"]], "편도 운임표"), 1, id="prose"),
    pytest.param(REQUEST, ANSWER, extracted([[], []], [["12.11", CALENDAR]]), 1, id="incident"),
])
def test_contradicted(tmp_path, goal, answer, source, count):
    result = finish(tmp_path, goal, answer, source)
    facts = result.verification.get("subject_conflicts", [])
    assert len(facts) == count
    assert result.verification["completion_state"] == "partial" and not result.verification["verified"]
    assert facts[0]["actual"] in result.answer.splitlines()[0]


@pytest.mark.parametrize("goal,answer,source", [
    pytest.param("왕복 요금을 알려줘", FARE, table(["운임"], [["57,000원"]]), id="no-subject"),
    pytest.param("기사와 산업기사 일정을 알려줘", ROUND, table(["등급", "회차"], GRADES), id="no-output-owner"),
    pytest.param(REQUEST, ROUND, table(["등급", "회차"], [["기사", "제1회"], ["미기재", "제3회"]]), id="unknown-owner"),
    pytest.param("2026년 정보처리기사 필기 일정을 알려줘", ROUND, table(["날짜", "일정"], [["2025.01.01", "기술사 제3회 필기, 기사 제1회 실기"]]), id="stale-only"),
    pytest.param("기사 필기 일정을 알려줘", ROUND, table(["날짜", "일정"], [["2026.08.22", "기사 제3회 실기"]]), id="other-phase-only"),
    pytest.param("왕복 요금을 알려줘", FARE, table(["구분", "운임"], [["편도", "57,000원"]], "왕복 운임표"), id="contradictory-caption"),
    pytest.param("서울에서 부산까지 첫차를 알려줘", grid(["첫차"], [["06:40"]]),
                 table(["출발", "도착", "첫차"], [["06:40", "08:30", "06:40"]]), id="times-are-not-stations"),
    pytest.param(REQUEST, ROUND, table(["등급", "회차"], [["기사", "제1회"], ["국가기술자격", "제3회"]],
                                      "국가기술자격 전체"), id="parent-without-applicability"),
    pytest.param("봄빛 가격을 알려줘", grid(["가격"], [["5,000원"]]),
                 table(["상품명", "가격", "적용 대상"], [["여름빛", "7,000원", "단품"], ["봄빛", "5,000원", "여름빛 전용"]]),
                 id="row-owner-vs-applicability"),
])
def test_unknown(tmp_path, goal, answer, source):
    result = finish(tmp_path, goal, answer, source)
    assert not result.verification.get("subject_conflicts")
    assert result.verification["completion_state"] != "partial" and not result.verification["verified"]
    assert result.answer.startswith(answer.splitlines()[0])


def test_complete_model_inputs_are_identical(tmp_path, monkeypatch):
    from alture_jarvis import agent
    from test_agent import FakeOllama

    calls = []
    def intercept(model, name, value):
        if name != "chat_messages":
            return object.__setattr__(model, name, value)
        def capture(messages, **kwargs):
            calls.append(json.dumps([messages, kwargs.get("tools")], ensure_ascii=False).encode())
            return value(messages, **kwargs)
        object.__setattr__(model, name, capture)

    monkeypatch.setattr(FakeOllama, "__setattr__", intercept)
    with monkeypatch.context() as patch:
        patch.setattr(agent, "labeled_lines", lambda text: [])
        patch.setattr(agent, "subject_conflicts", lambda *args: [])
        finish(tmp_path, "왕복 요금을 알려줘", FARE, MIXED_FARE)
    baseline = calls.copy()
    calls.clear()
    finish(tmp_path, "왕복 요금을 알려줘", FARE, MIXED_FARE)
    assert len(calls) == 2 and calls == baseline
