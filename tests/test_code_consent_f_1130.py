from contextlib import nullcontext
from pathlib import Path
import os
import subprocess
from types import SimpleNamespace

import pytest

from alture_jarvis import code_consent
from alture_jarvis.permissions import MODES
from alture_jarvis.regression_vs_start import PytestSuite, RegressionGate
from alture_jarvis.jobs import ApprovalRequired
from alture_jarvis.runtime import JarvisRuntime
from test_local_project_command import _stack, _use_mode


@pytest.mark.parametrize("mode", ["ask", "workspace", "reversible"])
@pytest.mark.parametrize("name,args", [
    ("local_write_file", {"path": "new.py", "content": "x"}),
    ("local_write_file", {"path": "old.py", "content": "new"}),
    ("local_apply_edit", {"path": "old.py", "old": "old", "new": "new"}),
    ("local_delete_file", {"path": "old.py"}),
    ("local_run_project_command", {"command": ["python", "-m", "compileall", "-q", "."]}),
])
def test_direct_job_uses_selected_mode(tmp_path, name, args, mode):
    root, tools, gate = _stack(tmp_path)
    _use_mode(tools, gate, mode)
    (root/"old.py").write_text("old")
    tools.authorize_code_workspace("job", str(root))
    if mode == "ask":
        with pytest.raises(ApprovalRequired):
            gate.execute(name, args, job_id="job")
        assert (root/"old.py").read_text() == "old"
        assert not (root/"new.py").exists()
        assert not (root/"__pycache__").exists()
        assert len(gate.store.list_approvals()) == 1
    else:
        result = gate.execute(name, args, job_id="job")
        assert result.ok and result.result["verified"], result
        assert not gate.store.list_approvals()


def test_same_app_gateway_follows_live_mode_changes(tmp_path):
    root, local, gate = _stack(tmp_path)
    local.authorize_code_workspace("job", str(root))
    for mode in ("workspace", "ask", "reversible", "ask"):
        _use_mode(local, gate, mode)
        args = {"path": "result.py", "content": mode}
        if mode == "ask":
            with pytest.raises(ApprovalRequired):
                gate.execute("local_write_file", args, job_id="job")
            assert (root/"result.py").read_text() in {"workspace", "reversible"}
        else:
            assert gate.execute("local_write_file", args, job_id="job").ok
            assert (root/"result.py").read_text() == mode


def delegated(tmp_path):
    root, local, gate = _stack(tmp_path)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root/"main.py").write_text("flag = 1")
    (root/"tests").mkdir()
    (root/"tests"/"test_start.py").write_text("def test_start(): assert 2 + 2 == 4")
    subprocess.run(["git", "-C", str(root), "add", "main.py", "tests"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "start"], check=True)
    run = SimpleNamespace(config=local.config, local_computer=local, store=gate.store, gateway=gate, events=gate.events)
    run.prepare_delegated_code = lambda *a, **k: JarvisRuntime.prepare_delegated_code(run, *a, **k)
    job = gate.store.create_job("chat", "job", dict(delegated_repo=str(root), origin="mcp",
                                                    delegated_check="python -m compileall -q ."))
    return run, job


@pytest.mark.parametrize("mode", MODES)
def test_delegated_calls_are_scoped_without_approval_in_each_mode(tmp_path, mode):
    run, job = delegated(tmp_path)
    _use_mode(run.local_computer, run.gateway, mode)
    source = Path(job["payload"]["delegated_repo"])
    for _ in range(2):
        with code_consent.delegated_job(run, job) as prepared:
            root = run.local_computer.authorize_code_workspace(job["id"], prepared["payload"]["code_workspace"])
            assert source != root
            def call(name, **args):
                return run.gateway.execute(name, args, job_id=job["id"])
            assert call("local_write_file", path="work.py", content="a=1").ok
            assert call("local_apply_edit", path="work.py", old="a=1", new="a=2").ok
            assert (root/"work.py").read_text() == "a=2"
            assert call("local_run_project_command", command=job["payload"]["delegated_check"]).ok
            assert call("local_delete_file", path="work.py").ok
            assert not (root/"work.py").exists()
            assert not call("local_write_file", path=str(source/"main.py"), content="wrong").ok
            assert not call("local_run_project_command", path=str(source), command=job["payload"]["delegated_check"]).ok
            assert not call("local_run_project_command", command="python -m compileall .").ok
            assert call("local_run_shell", command="echo hello").error == "outside_delegated_scope"
            assert not code_consent.active.get().valid("other", root)
            assert not run.gateway.execute("local_write_file", {"path": str(root/"other.py"), "content": "wrong"}, job_id="other").ok
    assert not (root/"other.py").exists()
    assert (source/"main.py").read_text() == "flag = 1"
    assert not (source/"__pycache__").exists()
    assert code_consent.active.get() is None
    if mode == "read_only":
        run.local_computer.authorize_code_workspace("app", str(source))
        direct = run.gateway.execute("local_write_file", {"path": "direct.py", "content": "x"}, job_id="app")
        assert direct.status == "read_only" and not (source/"direct.py").exists()
    assert not run.store.list_approvals()


@pytest.mark.parametrize("mode", MODES)
def test_junction_and_live_branch_change_cannot_write(tmp_path, mode):
    run, job = delegated(tmp_path)
    _use_mode(run.local_computer, run.gateway, mode)
    outside = tmp_path / "other"
    outside.mkdir()
    run.local_computer.admit_code_workspace(str(outside))
    with code_consent.delegated_job(run, job) as prepared:
        root = run.local_computer.authorize_code_workspace(job["id"], prepared["payload"]["code_workspace"])
        link = root / "linked"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
        def write(path):
            return run.gateway.execute("local_write_file", {"path": str(path), "content": "x"}, job_id=job["id"])
        assert not write(link/"escaped.py").ok
        assert not (outside/"escaped.py").exists()
        subprocess.run(["git", "-C", str(root), "switch", "-qc", "different"], check=True)
        assert not write(root/"escaped.py").ok
        assert not (root/"escaped.py").exists()
        assert not code_consent.baseline_check.get()(job["id"], root)
    with pytest.raises(PermissionError, match="scope_changed"), code_consent.delegated_job(run, job):
        pytest.fail("가지가 바뀐 판을 재개했다")
    assert not run.store.list_approvals()


@pytest.mark.parametrize("mode", MODES)
def test_chat_entry_runs_real_baseline_without_an_approval(tmp_path, mode):
    run, job = delegated(tmp_path)
    _use_mode(run.local_computer, run.gateway, mode)
    job["payload"]["workspace_mode"] = "code"
    run.ollama = SimpleNamespace(pin_role=lambda _: nullcontext())
    def inner(prepared):
        root = Path(prepared["payload"]["code_workspace"])
        may_measure = code_consent.baseline_check.get()
        assert may_measure(job["id"], root)
        gate = RegressionGate(root, suite=PytestSuite(workers=1), should_cancel=lambda: not may_measure(job["id"], root))
        try:
            assert gate.start()
            assert gate._baseline_done.wait(30)
            return gate.baseline.status, gate.baseline.passed
        finally:
            gate.close()
    run._chat_job_inner = inner
    assert JarvisRuntime._chat_job(run, job) == ("ok", 1)
    assert not run.store.list_approvals()


def test_old_prepared_job_resumes_on_its_registered_branch(tmp_path):
    run, job = delegated(tmp_path)
    legacy = run.prepare_delegated_code(job["payload"]["delegated_repo"], job["payload"]["delegated_check"])
    job["payload"] = dict(origin="mcp", delegated=legacy, workspace_mode="code")
    with code_consent.delegated_job(run, job) as prepared:
        assert prepared["payload"]["code_workspace"] == legacy["workspace"]
    assert not run.store.list_approvals()


def test_replaced_directory_cannot_resume(tmp_path):
    run, job = delegated(tmp_path)
    with code_consent.delegated_job(run, job) as prepared:
        root = Path(prepared["payload"]["code_workspace"])
    root.rename(root.with_name(root.name + "-old"))
    root.mkdir()
    with pytest.raises(PermissionError, match="scope_changed"), code_consent.delegated_job(run, job):
        pytest.fail()
    assert not run.store.list_approvals()


def test_expired_delegation_refuses_in_place_without_a_card(tmp_path, monkeypatch):
    run, job = delegated(tmp_path)
    _use_mode(run.local_computer, run.gateway, "bypass")
    with code_consent.delegated_job(run, job) as prepared:
        root = run.local_computer.authorize_code_workspace(job["id"], prepared["payload"]["code_workspace"])
        expiry = code_consent.active.get().expires
        monkeypatch.setattr(code_consent, "time", SimpleNamespace(time=lambda: expiry + 1))
        result = run.gateway.execute("local_write_file", {"path": "late.py", "content": "x"}, job_id=job["id"])
        assert result.error == "outside_delegated_scope"
        assert not (root/"late.py").exists()
        assert not code_consent.baseline_check.get()(job["id"], root)
    assert not run.store.list_approvals()
