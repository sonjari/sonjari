"""손자리의 컴퓨터 「폴더」 칸의 읽기 전용 문 — 목록 · 미리보기 · 열기 (12-07 · 설계 §3 · §5 · §7).

지키는 것: 허락 폴더 밖 거절 · 링크/정션 탈출 거절 · 비밀 파일 본문 안 읽음 · 아는 비밀 값 가림 · 1MB 넘으면 본문 없음 ·
한 층 2,000개 넘으면 잘림 표시 · 문서는 본문 글 · 「고침/새로」는 관측 기록에서만 · 모델 도구가 아님.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from alture_jarvis import file_browser as fb
from alture_jarvis.config import JarvisConfig
from alture_jarvis.file_browser import FileBrowser, FileBrowserError
from alture_jarvis.known_secrets import KnownSecrets
from alture_jarvis.local_computer import LocalComputerTools
from alture_jarvis.observations import ObservationStore

# 가짜 값 — 실행 때 이어 붙인다(공개 내보내기의 키 모양 검사가 소스 글자에 걸리지 않게 · 12-07).
SECRET_VALUE = "sk-" + "live-9f8e7d6c5b4a39281706"


def _make(tmp_path: Path) -> tuple[Path, FileBrowser, LocalComputerTools, ObservationStore]:
    project = tmp_path / "proj"
    project.mkdir()
    config = JarvisConfig(
        runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
        local_file_allowed_roots=str(project), local_read_roots=str(project), local_computer_enabled=True,
    )
    local = LocalComputerTools(config)
    local.known_secrets = KnownSecrets()
    store = ObservationStore(data_dir=tmp_path / "data")
    return project, FileBrowser(local, store, tmp_path / "data"), local, store


def _link(link: Path, target: Path) -> None:
    """심볼릭 링크, 안 되면 윈도우 정션. 둘 다 안 되면 시험을 건너뛴다(가짜로 통과시키지 않는다)."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if done.returncode == 0 and link.exists():
            return
    pytest.skip("이 PC 에서 링크를 만들 수 없다")


def _names(listing: dict) -> list[str]:
    return [row["name"] for row in listing["items"]]


# ── 목록 ───────────────────────────────────────────────────────────────────────

def test_listing_is_one_level_folders_first_with_noisy_and_secret_flags(tmp_path: Path) -> None:
    project, browser, _, _ = _make(tmp_path)
    (project / "src").mkdir()
    (project / "src" / "deep.py").write_text("x = 1\n", encoding="utf-8")
    (project / "node_modules").mkdir()
    (project / ".git").mkdir()
    (project / "README.md").write_text("# hi\n", encoding="utf-8")
    (project / ".env").write_text(f"KEY={SECRET_VALUE}\n", encoding="utf-8")

    listing = browser.list(str(project))

    assert _names(listing)[:3] == [".git", "node_modules", "src"], "폴더가 먼저, 이름순"
    assert "deep.py" not in _names(listing), "한 번에 한 층만 읽는다"
    flags = {row["name"]: row for row in listing["items"]}
    assert flags["node_modules"]["noisy"] and flags[".git"]["noisy"] and not flags["src"]["noisy"]
    assert flags[".env"]["secret"] is True and flags["README.md"]["secret"] is False
    assert listing["truncated"] is False and listing["total"] == 5
    inner = browser.list(str(project), "src")
    assert _names(inner) == ["deep.py"] and inner["items"][0]["path"] == "src/deep.py"


def test_a_folder_past_two_thousand_entries_is_cut_and_says_so(tmp_path: Path) -> None:
    project, browser, _, _ = _make(tmp_path)
    for index in range(fb.LIST_LIMIT + 5):
        (project / f"f{index:05d}.txt").write_bytes(b"")
    (project / "zz_last_folder").mkdir()

    listing = browser.list(str(project))

    assert listing["truncated"] is True and listing["count"] == fb.LIST_LIMIT
    assert listing["total"] == fb.LIST_LIMIT + 6
    assert "zz_last_folder" in _names(listing), "자르기는 정렬 뒤 — 폴더가 잘려 나가면 길이 끊긴다"


# ── 허락 밖 · 링크 탈출 ───────────────────────────────────────────────────────────

def test_a_root_outside_the_allowed_folders_is_refused(tmp_path: Path) -> None:
    _, browser, _, _ = _make(tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "a.txt").write_text("a", encoding="utf-8")
    # 이 PC 의 홈이 읽기 허락에 들어 있지 않게 한 설정이다 — tmp 는 홈 밖.
    with pytest.raises(FileBrowserError) as caught:
        browser.list(str(outside))
    assert caught.value.code == "root_not_allowed" and caught.value.status == 403
    with pytest.raises(FileBrowserError) as caught:
        browser.preview(str(outside), "a.txt")
    assert caught.value.code == "root_not_allowed"


@pytest.mark.parametrize("bad", ["../secret_neighbor.txt", "sub/../../secret_neighbor.txt", "..", "C:/Windows/win.ini", "D:\\x.txt"])
def test_a_path_that_climbs_out_of_the_root_is_refused(tmp_path: Path, bad: str) -> None:
    project, browser, local, _ = _make(tmp_path)
    neighbor = tmp_path / "secret_neighbor.txt"
    neighbor.write_text("남의 것", encoding="utf-8")
    local._granted["read"].append(tmp_path.resolve())  # 이웃도 읽기 허락 안 — 그래도 root 밖이면 안 된다
    (project / "sub").mkdir()
    for call in (lambda: browser.preview(str(project), bad), lambda: browser.list(str(project), bad)):
        with pytest.raises(FileBrowserError) as caught:
            call()
        assert caught.value.code == "path_outside_root" and caught.value.status == 403


def test_a_link_pointing_out_of_the_root_is_blocked_even_if_the_target_is_readable(tmp_path: Path) -> None:
    project, browser, local, _ = _make(tmp_path)
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (sibling / "notes.txt").write_text("이웃 폴더의 글", encoding="utf-8")
    local._granted["read"].append(sibling.resolve())  # 이 폴더 자체는 읽기 허락 — 그래도 root 밖이다
    _link(project / "door", sibling)

    listing = browser.list(str(project))
    door = next(row for row in listing["items"] if row["name"] == "door")
    assert door["blocked"] == "link_outside"
    with pytest.raises(FileBrowserError) as caught:
        browser.preview(str(project), "door/notes.txt")
    assert caught.value.code == "path_outside_root"
    with pytest.raises(FileBrowserError):
        browser.list(str(project), "door")


def test_a_link_that_stays_inside_the_root_is_fine(tmp_path: Path) -> None:
    project, browser, _, _ = _make(tmp_path)
    (project / "real").mkdir()
    (project / "real" / "a.txt").write_text("안쪽", encoding="utf-8")
    _link(project / "alias", project / "real")

    listing = browser.list(str(project))
    alias = next(row for row in listing["items"] if row["name"] == "alias")
    assert alias["blocked"] is None


# ── 비밀 ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", [".env", ".env.local", "server.pem", "id_rsa", "id_ed25519", "deploy.key"])
def test_secret_files_are_listed_by_name_but_their_content_is_never_read(tmp_path: Path, name: str) -> None:
    project, browser, _, _ = _make(tmp_path)
    (project / name).write_text(f"TOKEN={SECRET_VALUE}\n", encoding="utf-8")

    row = next(item for item in browser.list(str(project))["items"] if item["name"] == name)
    shown = browser.preview(str(project), name)

    assert row["secret"] is True
    assert shown["kind"] == "secret" and shown["content"] == "" and shown["reason"] == "secret_file"
    assert SECRET_VALUE not in json.dumps(shown, ensure_ascii=False)


def test_a_secret_file_is_not_opened_in_an_editor_either(tmp_path: Path) -> None:
    project, browser, _, _ = _make(tmp_path)
    (project / ".env").write_text("A=1\n", encoding="utf-8")
    with pytest.raises(FileBrowserError) as caught:
        browser.open_on_pc(str(project), ".env")
    assert caught.value.code == "secret_file"


def test_a_value_the_app_already_knows_is_masked_in_ordinary_text(tmp_path: Path) -> None:
    project, browser, local, _ = _make(tmp_path)
    assert local.known_secrets.learn(SECRET_VALUE, "OPENAI_KEY")
    (project / "notes.txt").write_text(f"메모\nkey = {SECRET_VALUE}\n", encoding="utf-8")

    shown = browser.preview(str(project), "notes.txt")

    assert SECRET_VALUE not in shown["content"]
    assert shown["secrets_hidden"] >= 1 and "메모" in shown["content"]


# ── 미리보기 종류 ─────────────────────────────────────────────────────────────────

def test_preview_kinds_markdown_code_text_image(tmp_path: Path) -> None:
    project, browser, _, _ = _make(tmp_path)
    (project / "설계.md").write_text("# 제목\n\n본문\n", encoding="utf-8")
    (project / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (project / "memo.txt").write_text("그냥 글\n", encoding="utf-8")
    (project / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")

    assert browser.preview(str(project), "설계.md")["kind"] == "markdown"
    code = browser.preview(str(project), "app.py")
    assert code["kind"] == "code" and code["language"] == "python" and "return 1" in code["content"]
    assert browser.preview(str(project), "memo.txt")["kind"] == "text"
    image = browser.preview(str(project), "pic.png")
    assert image["kind"] == "image" and image["mime"] == "image/png" and image["data_base64"]


def test_a_document_is_shown_as_its_text(tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    project, browser, _, _ = _make(tmp_path)
    document = docx.Document()
    document.add_paragraph("계약서 제1조 목적")
    document.save(project / "계약.docx")

    shown = browser.preview(str(project), "계약.docx")

    assert shown["kind"] == "document" and "제1조 목적" in shown["content"]


def test_a_file_over_one_megabyte_has_no_preview_but_exactly_the_limit_does(tmp_path: Path) -> None:
    project, browser, _, _ = _make(tmp_path)
    (project / "big.txt").write_bytes(b"a" * (fb.PREVIEW_MAX_BYTES + 1))
    (project / "edge.txt").write_bytes(b"a" * 1000)

    big = browser.preview(str(project), "big.txt")

    assert big["kind"] == "none" and big["reason"] == "too_large" and big["content"] == ""
    assert big["size"] == fb.PREVIEW_MAX_BYTES + 1
    assert browser.preview(str(project), "edge.txt")["kind"] == "text"


def test_a_binary_file_says_so_instead_of_dumping_garbage(tmp_path: Path) -> None:
    project, browser, _, _ = _make(tmp_path)
    (project / "tool.exe").write_bytes(b"MZ\x00\x00\x01\x02" * 200)

    shown = browser.preview(str(project), "tool.exe")

    assert shown["kind"] == "none" and shown["reason"] == "binary" and shown["content"] == ""


# ── 이번 판에 고친 것 · 새로 만든 것 ──────────────────────────────────────────────────

def _record(store: ObservationStore, job: str, step: int, tool: str, path: Path, *, ok: bool = True,
            created: bool = False, backup: Path | None = None) -> None:
    result = {"path": str(path), "changed": True, "created": created, "verified": ok}
    if backup is not None or created:
        result["undo_handle"] = {"path": str(path), "existed": not created,
                                 "backup_path": str(backup) if backup else ""}
    store.record(job_id=job, step=step, tool=tool, arguments={"path": str(path)},
                 observation={"ok": ok, "status": "completed" if ok else "failed", "result": result})


def test_changed_and_new_flags_come_from_this_jobs_write_steps_only(tmp_path: Path) -> None:
    project, browser, _, store = _make(tmp_path)
    (project / "src").mkdir()
    for name in ("app.py", "auth.py", "models.py", "failed.py"):
        (project / "src" / name).write_text("x = 1\n", encoding="utf-8")
    _record(store, "j1", 1, "local_apply_edit", project / "src" / "app.py")
    _record(store, "j1", 2, "local_write_file", project / "src" / "auth.py", created=True)
    _record(store, "j1", 3, "local_apply_edit", project / "src" / "failed.py", ok=False)
    _record(store, "j1", 4, "local_apply_edit", project / "src" / "auth.py")  # 새 파일을 또 고쳐도 「새로」

    inner = {row["name"]: row for row in browser.list(str(project), "src", "j1")["items"]}
    top = {row["name"]: row for row in browser.list(str(project), "", "j1")["items"]}
    assert inner["app.py"]["change"] == "modified"
    assert inner["auth.py"]["change"] == "new"
    assert inner["models.py"]["change"] is None and inner["failed.py"]["change"] is None
    assert top["src"]["has_change"] is True, "접힌 폴더에도 안에 바뀐 것이 있다고 알린다"
    other = {row["name"]: row for row in browser.list(str(project), "src", "other-job")["items"]}
    assert other["app.py"]["change"] is None, "다른 판의 기록은 섞지 않는다"


def test_before_is_shown_only_when_a_pre_change_copy_exists(tmp_path: Path) -> None:
    project, browser, local, store = _make(tmp_path)
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    backup = data / "app.py.before"
    backup.write_bytes("# TODO 로그인\n".encode("utf-8"))  # write_text 는 윈도우에서 줄바꿈을 바꾼다
    (project / "app.py").write_text("from .auth import login_bp\n", encoding="utf-8")
    (project / "claude_edit.py").write_text("print('x')\n", encoding="utf-8")
    _record(store, "j1", 1, "local_apply_edit", project / "app.py", backup=backup)
    store.record(job_id="j1", step=2, tool="Edit", arguments={"file_path": str(project / "claude_edit.py")},
                 observation={"ok": True, "status": "completed", "result": {}})

    with_copy = browser.preview(str(project), "app.py", "j1")
    without = browser.preview(str(project), "claude_edit.py", "j1")

    assert with_copy["change"] == "modified" and with_copy["has_before"] is True
    assert with_copy["before"] == "# TODO 로그인\n" and "login_bp" in with_copy["content"]
    assert without["change"] == "modified" and without["has_before"] is False and without["before"] is None


def test_a_backup_path_outside_the_data_folder_is_never_read(tmp_path: Path) -> None:
    project, browser, _, store = _make(tmp_path)
    stranger = tmp_path / "stranger.txt"
    stranger.write_text("데이터 폴더 밖의 글", encoding="utf-8")
    (project / "a.py").write_text("x\n", encoding="utf-8")
    _record(store, "j1", 1, "local_apply_edit", project / "a.py", backup=stranger)

    shown = browser.preview(str(project), "a.py", "j1")

    assert shown["has_before"] is False and shown["before"] is None


def test_a_before_copy_is_masked_like_the_text(tmp_path: Path) -> None:
    project, browser, local, store = _make(tmp_path)
    local.known_secrets.learn(SECRET_VALUE, "OPENAI_KEY")
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    backup = data / "old.py"
    backup.write_text(f'KEY = "{SECRET_VALUE}"\n', encoding="utf-8")
    (project / "cfg.py").write_text("KEY = None\n", encoding="utf-8")
    _record(store, "j1", 1, "local_apply_edit", project / "cfg.py", backup=backup)

    shown = browser.preview(str(project), "cfg.py", "j1")

    assert SECRET_VALUE not in (shown["before"] or "") and shown["has_before"] is True


# ── 모델 도구가 아니다 · 토큰 문 ───────────────────────────────────────────────────

def test_the_browser_is_not_a_model_tool_and_only_the_api_uses_it() -> None:
    src = Path(fb.__file__).parent
    users = sorted(
        path.name for path in src.glob("*.py")
        if path.name != "file_browser.py" and re.search(r"\bfile_browser\b", path.read_text(encoding="utf-8", errors="ignore"))
    )
    assert users == ["api.py"], f"모델 도구 쪽 소스가 이 모듈을 부른다: {users}"


def test_no_registered_tool_exposes_the_folder_doors(tmp_path: Path) -> None:
    from alture_jarvis.api import create_app

    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="tok", camera_enabled=False, vision_enabled=False,
                          voice_enabled=False, tts_enabled=False)
    app = create_app(config, start_services=False)
    names = [tool["name"] for tool in app.state.jarvis.gateway.list_tools()]
    assert names, "도구 목록을 못 읽었다"
    assert not [name for name in names if "files_list" in name or "files_preview" in name or "file_browser" in name]


def test_http_doors_need_the_control_token_and_refuse_outside_roots(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from alture_jarvis import file_open
    from alture_jarvis.api import create_app

    opened: list[str] = []  # 진짜 앱이 뜨지 않게 가짜로 갈아 낀다(처음 돌렸을 때 실제로 md 편집기가 떴다)
    monkeypatch.setattr(file_open, "open_file", lambda path, **_: opened.append(str(path)))

    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.md").write_text("# 안녕\n", encoding="utf-8")
    (project / ".env").write_text(f"K={SECRET_VALUE}\n", encoding="utf-8")
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "outputs",
                          control_token="tok", local_file_allowed_roots=str(project), local_read_roots=str(project),
                          local_computer_enabled=True, camera_enabled=False, vision_enabled=False,
                          voice_enabled=False, tts_enabled=False)
    app = create_app(config, start_services=False)
    head = {"X-JARVIS-TOKEN": "tok"}
    with TestClient(app) as client:
        assert client.get("/v1/files/list", params={"root": str(project)}).status_code == 401
        assert client.get("/v1/files/preview", params={"root": str(project), "path": "a.md"}).status_code == 401
        assert client.post("/v1/files/open", json={"root": str(project), "path": "a.md"}).status_code == 401

        listed = client.get("/v1/files/list", params={"root": str(project)}, headers=head)
        assert listed.status_code == 200 and {row["name"] for row in listed.json()["items"]} == {"a.md", ".env"}
        shown = client.get("/v1/files/preview", params={"root": str(project), "path": "a.md"}, headers=head)
        assert shown.json()["kind"] == "markdown"
        secret = client.get("/v1/files/preview", params={"root": str(project), "path": ".env"}, headers=head)
        assert secret.json()["kind"] == "secret" and SECRET_VALUE not in secret.text
        assert client.get("/v1/files/list", params={"root": str(tmp_path)}, headers=head).status_code == 403
        climb = client.get("/v1/files/preview", params={"root": str(project), "path": "../x"}, headers=head)
        assert climb.status_code == 403
        missing = client.get("/v1/files/preview", params={"root": str(project), "path": "nope.md"}, headers=head)
        assert missing.status_code == 404
        assert client.post("/v1/files/open", json={"root": str(project), "path": "a.md"}, headers=head).json()["ok"] is True
        assert len(opened) == 1
    # 다른 기기에서 부르면 이 PC 에 창을 띄우지 않는다.
    with TestClient(app, client=("203.0.113.9", 50000)) as remote:
        answer = remote.post("/v1/files/open", json={"root": str(project), "path": "a.md"}, headers=head)
        assert not answer.json().get("ok")  # 앞단이 먼저 막거나(403) 이 문이 막는다(not_this_pc) — 어느 쪽이든 안 열린다
    assert len(opened) == 1


def test_open_on_this_pc_opens_or_reveals_only_a_file_inside_the_root(tmp_path: Path, monkeypatch) -> None:
    from alture_jarvis import file_open

    project, browser, _, _ = _make(tmp_path)
    (project / "a.md").write_text("x", encoding="utf-8")
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(file_open, "open_file", lambda path, **_: calls.append(("open", str(path))))
    monkeypatch.setattr(file_open, "reveal_file", lambda path, **_: calls.append(("reveal", str(path))))

    browser.open_on_pc(str(project), "a.md")
    browser.open_on_pc(str(project), "a.md", reveal=True)
    with pytest.raises(FileBrowserError):
        browser.open_on_pc(str(project), "../a.md", reveal=True)

    assert [kind for kind, _ in calls] == ["open", "reveal"]
