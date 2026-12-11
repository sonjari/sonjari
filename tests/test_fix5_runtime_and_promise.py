"""윈도우 메모리 경계와 파일 약속으로 끝나는 판의 회귀."""
from types import SimpleNamespace

import pytest

from alture_jarvis import engine_runtime as er, winapi
from alture_jarvis.answer_claims import _completion_state
from alture_jarvis.plan import Requirement


@pytest.mark.parametrize("reported_mib, result", [(32768, None), (32665, None), (32563, "physical_ram"), (31744, "physical_ram"),
                                               (24576, "physical_ram")])
@pytest.mark.parametrize("uses_psutil", [False, True])
def test_physical_ram_boundary(monkeypatch, uses_psutil, reported_mib, result):
    def get_memory(out):
        if uses_psutil:
            return False
        out._obj.value = reported_mib * 1024
        return True

    monkeypatch.setattr(er.sys, "platform", "win32")
    monkeypatch.setitem(winapi._opened, "kernel32",
                        SimpleNamespace(GetPhysicallyInstalledSystemMemory=get_memory))
    monkeypatch.setattr(er.psutil, "virtual_memory",
                        lambda: SimpleNamespace(total=reported_mib * 1024**2))
    assert er.customer_ram_problem() == result


def test_windows_memory_functions_have_abi_signatures():
    assert ("kernel32", "GetPhysicallyInstalledSystemMemory") in winapi.SIGNATURES
    assert ("psapi", "GetPerformanceInfo") in winapi.SIGNATURES


READS = [{"tool": "browser_read", "ok": True}]
FILE_REQUEST = "두 글을 열어 읽고 내용 비교를 마크다운 파일로 작성해 주세요."


@pytest.mark.parametrize("reason", ["wrapped_up:goal_met", "model_done"])
def test_successful_reads_and_undelivered_file_promise_are_partial(reason):
    assert _completion_state(reason, [], FILE_REQUEST, steps=READS,
                             answer="두 본문을 읽고 출처를 확인했습니다. 이제 마크다운 문서를 작성하겠습니다.") == "partial"


def test_entire_answer_can_have_an_implicit_file_target():
    assert _completion_state("model_done", [], FILE_REQUEST, steps=READS, answer="이제 작성하겠습니다.") == "partial"


def test_english_undelivered_file_promise_is_partial():
    assert _completion_state("model_done", [], "Read both sources and save a Markdown report.",
                             steps=READS, answer="I read both sources. I will write the Markdown report.") == "partial"


def test_real_file_evidence_beats_an_optional_promise_without_a_plan():
    steps = [*READS, {"tool": "local_write_file", "ok": True, "evidence": {"output_path": "result.md"}}]
    assert _completion_state("model_done", [], FILE_REQUEST, steps=steps,
                             answer="비교 내용을 저장했습니다. 다음엔 마크다운 목차도 작성하겠습니다.") == "complete"


def test_work_finished_then_optional_promise_is_still_complete():
    requirement = Requirement("artifact", "산출물 파일 만들기", (".md",))
    assert _completion_state("wrapped_up:goal_met", [(requirement, True, "열어 확인")],
                             FILE_REQUEST, steps=READS,
                             answer="요청한 문서를 저장했습니다. 다음에는 참고용 목차를 추가하겠습니다.") == "complete"


def test_chat_only_answer_with_optional_file_promise_is_complete():
    assert _completion_state("model_done", [], "두 글을 요약해서 답으로만 알려 주세요.", steps=READS,
                             answer="첫 글은 메모리를, 둘째 글은 속도를 설명합니다. 다음에는 마크다운 파일로 정리하겠습니다.") == "complete"
