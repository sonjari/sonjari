"""맡긴 판의 동의는 판 번호·실제 작업 폴더·명령 인자에 묶는다."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import time

from . import delegated_branch
from .permissions import mode_of

FILE_ACTIONS = frozenset({"local_write_file", "local_apply_edit", "local_delete_file"})
COMMAND = "local_run_project_command"
SCOPED_ACTIONS = FILE_ACTIONS | {COMMAND}
_SCRIPT_SUFFIXES = {"python": frozenset({".py"}), "node": frozenset({".js", ".mjs", ".cjs"})}
active = ContextVar("delegated_code_consent", default=None)
baseline_check = ContextVar("delegated_baseline_check", default=None)


def identity(path):
    path = Path(path)
    if path.resolve(strict=True) != path:
        raise PermissionError("delegated_path_redirected")
    info = path.stat()
    if not info.st_ino:
        raise PermissionError("delegated_workspace_identity_unavailable")
    return [info.st_dev, info.st_ino]


@dataclass(frozen=True)
class Grant:
    job: str
    scope: dict
    workspace_id: list
    worktree_id: list
    head_file: Path
    gitfile: bytes
    expires: float

    def valid(self, job, root):
        try:
            return (job == self.job and time.time() < self.expires
                    and Path(root) == Path(self.scope["workspace"])
                    and identity(root) == self.workspace_id
                    and identity(self.scope["worktree"]) == self.worktree_id
                    and (Path(self.scope["worktree"]) / ".git").read_bytes() == self.gitfile
                    and self.head_file.read_bytes().rstrip(b"\r\n") == f"ref: refs/heads/{self.scope['branch']}".encode())
        except (OSError, ValueError, PermissionError):
            return False

    def covers(self, tools, name, args, job):
        root = tools.code_workspace(job)
        if not root or not self.valid(job, root):
            return False
        call = {**args, "__job_id": job}
        if name == COMMAND:
            path = tools._resolve_workspace_path({**call, "path": args.get("path") or str(root)}, write=True)
            if path != root or args.get("intermediate"):
                return False
            display, executable = tools._checked_project_invocation(args.get("command"), root=root)
            return self.permits_project_command(tools, args, root, display, executable)
        if name not in self.scope["file_actions"]:
            return False
        target = tools._resolve_mutation_path(call, must_exist=False, allow_folder=name == "local_delete_file")
        return target.resolve().is_relative_to(root) and target != root

    def permits_project_command(self, tools, args, root, display, executable):
        if args.get("intermediate"):
            return False
        if display == self.scope["command"]:
            return True
        family = self.scope.get("script_interpreter")
        if not family or args.get("__declared_check") or tools.project_command_interpreter(display) != family:
            return False
        # 윈도우 배치 파일은 shell=False 여도 셸이 인자를 해석할 수 있다.
        if os.name == "nt" and Path(executable[0]).suffix.lower() in {".bat", ".cmd"}:
            return False
        suffixes = _SCRIPT_SUFFIXES[family]
        if len(display) < 2 or display[1].startswith("-") or Path(display[1]).suffix.lower() not in suffixes:
            return False
        script = Path(executable[1])
        try:
            return (script.is_relative_to(root) and script.suffix.lower() in suffixes
                    and script.resolve(strict=True) == script and script.is_file())
        except (OSError, RuntimeError, ValueError):
            return False


def validate(tools, folder, check):
    if not folder:
        raise ValueError("check 는 repo 와 같이 줘야 합니다")
    root = tools.resolve_allowed_path(folder, must_exist=True)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    argv = tools.check_project_command(check, root=root) if check else []
    return root, argv


@contextmanager
def delegated_job(runtime, job):
    payload = job["payload"]
    legacy = payload.get("delegated") or {}
    folder = str(payload.get("delegated_repo") or legacy.get("folder") or "").strip()
    if not folder:
        if legacy:
            raise PermissionError("delegated_source_missing")
        yield job
        return
    if payload.get("origin") != "mcp" or (not runtime.gateway.write_enabled and mode_of(runtime.config) != "read_only"):
        raise PermissionError("delegated_write_not_allowed")
    job_id = job["id"]
    check = str(payload.get("delegated_check") or legacy.get("check") or "").strip()
    root, argv = validate(runtime.local_computer, folder, check)
    top = delegated_branch.source_root(root)
    key = hashlib.sha256(job_id.encode()).hexdigest()[:24]
    home = Path(runtime.config.output_dir).resolve() / "workspace" / "delegated"
    branch, tree = delegated_branch.location(top, home, key)
    if legacy:
        branch, tree = str(legacy["branch"]), Path(legacy["worktree"])
        if (tree.parent != home or not branch.startswith(delegated_branch.BRANCH_PREFIX)
                or not delegated_branch.registered_tree(top, tree, branch)):
            raise PermissionError("delegated_scope_changed")
    if tree.resolve() != tree:
        raise PermissionError("delegated_path_redirected")
    workspace = tree / root.relative_to(top)
    scope = dict(repo=str(top), source=str(root), source_id=identity(root), branch=branch,
                 workspace=str(workspace), worktree=str(tree), file_actions=sorted(FILE_ACTIONS),
                 command=argv, baseline=("시작점과 변경 뒤 tests 전체 및 실패 재확인"
                                         if argv and runtime.config.agent_regression_vs_start else "없음"))
    if legacy:
        scope["prepared_id"] = identity(workspace)
    state = runtime.store.delegated_workspace(job_id)
    # 이전 판의 동의에는 스크립트 범위가 없었다. 재개할 때 그 범위를 바꾸지 않는다.
    if not legacy and (not state or "script_interpreter" in state["scope"]):
        interpreter = runtime.local_computer.project_command_interpreter(argv)
        if interpreter:
            scope["script_interpreter"] = interpreter
    if state and (state["scope"] != scope or identity(workspace) != state["workspace_id"]
                  or identity(tree) != state["worktree_id"] or not delegated_branch.registered_tree(top, tree, branch)):
        raise PermissionError("delegated_scope_changed")
    if not state:
        if identity(root) != scope["source_id"] or tree.resolve() != tree:
            raise PermissionError("delegated_scope_changed")
        made = legacy or runtime.prepare_delegated_code(str(root), check, key=key, expected_workspace=workspace)
        if (Path(made["workspace"]) != workspace or Path(made["worktree"]) != tree
                or made["branch"] != branch or (legacy and identity(workspace) != scope["prepared_id"])):
            raise PermissionError("delegated_scope_changed")
        state = dict(scope=scope, prepared=made, workspace_id=identity(workspace), worktree_id=identity(tree))
        runtime.store.save_delegated_workspace(job_id, state)
    runtime.local_computer.admit_code_workspace(str(workspace))
    # 앱의 권한 모드는 직접 작업에 적용한다. 맡긴 판의 허가는 이 작업 자리와 가지에만 묶는다.
    head = delegated_branch.worktree_head(tree)
    grant = Grant(job_id, scope, state["workspace_id"], state["worktree_id"], head,
                  (tree / ".git").read_bytes(), time.time() + 6 * 3600)
    if not grant.valid(job_id, workspace):
        raise PermissionError("delegated_scope_changed")

    def may_measure(measuring_job, measuring_root):
        return scope["baseline"] != "없음" and grant.valid(measuring_job, measuring_root)

    check_token = baseline_check.set(may_measure)
    token = active.set(grant)
    try:
        yield {**job, "payload": {**payload, "workspace_mode": "code", "code_workspace": str(workspace),
                                  "delegated": state["prepared"],
                                  "workspace_discovery": dict(status="resolved", workspace=str(workspace),
                                                              confidence=1.0, source="delegated_branch", candidates=[])}}
    finally:
        active.reset(token)
        baseline_check.reset(check_token)

