"""조회처럼 보이는 호출도 실행·전송 경계에서는 실제 효과로 판정한다."""
from types import SimpleNamespace

from alture_jarvis import code_consent, config, external_search
from test_local_project_command import _stack


def test_debug_cannot_execute_in_read_only_or_under_a_delegated_grant(tmp_path):
    _, _, gateway = _stack(tmp_path)
    gateway.write_enabled = False
    assert gateway.execute("local_debug", {}, job_id="job").error == "read_only_mode"
    gateway.write_enabled = True
    token = code_consent.active.set(SimpleNamespace(job="job"))
    try:
        assert gateway.execute("local_debug", {}, job_id="job").error == "outside_delegated_scope"
    finally:
        code_consent.active.reset(token)


def test_managed_search_policy_survives_moving_settings_out_of_environment(monkeypatch):
    key = "JARVIS_EXTERNAL_SEARCH_POLICY"
    monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config, "_PRIVATE", {})
    assert not external_search._managed()
    config.keep_private(key, "managed")
    assert external_search._managed()
