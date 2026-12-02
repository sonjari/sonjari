"""12-02: 공개판 내보내기가 공개 저장소에만 있던 문서 22개를 지운 채 합쳐졌다(PR #55).
내보내기는 공개 저장소가 추적하던 파일이 사라지면 멈춘다 — 지울 것이면 --allow-delete 로 밝힌다."""
import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "scripts/export_public.py").exists():
    # 내보내기 스크립트는 모노레포에만 있다 — 공개 저장소 CI 에서는 건너뛴다(12-02 PR #56 오류 2건)
    pytest.skip("export_public.py 는 모노레포에만 있다", allow_module_level=True)
spec = importlib.util.spec_from_file_location("export_public_guard", ROOT / "scripts/export_public.py")
export_public = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export_public)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "public"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for rel in ("docs/why.md", "measurements/a/README.md", "src/x.py"):
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "commit", "-q", "-m", "init"], check=True)
    return repo


def test_files_the_public_repo_tracks_are_not_dropped_silently(tmp_path):
    repo = _repo(tmp_path)
    (repo / "docs/why.md").unlink()
    (repo / "measurements/a/README.md").unlink()
    assert export_public.dropped_public_files(repo, []) == ["docs/why.md", "measurements/a/README.md"]
    assert export_public.dropped_public_files(repo, ["measurements"]) == ["docs/why.md"]
    assert export_public.dropped_public_files(repo, ["docs/why.md", "measurements/"]) == []


def test_no_git_folder_means_nothing_to_compare(tmp_path):
    assert export_public.dropped_public_files(tmp_path, []) == []
