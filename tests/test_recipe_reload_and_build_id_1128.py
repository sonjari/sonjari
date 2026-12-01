"""레시피 폴더 변경 반영 · 판 번호가 하위 폴더 .py 도 센다 (2026-11-28).

A. 레시피를 본체가 켜질 때만 읽어, 새로 넣거나 고쳐도 다시 켜기 전까지 반영이 안 됐다.
B. `code_digest` 가 패키지 맨 위 `.py` 만 세어 `gen3d/` 같은 하위 폴더만 고친 판은 build_id 가 안 바뀌었다(맥 안 업데이트가 못 알아봄).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from alture_jarvis import config, site_recipes
from alture_jarvis.config import JarvisConfig, code_digest
from alture_jarvis.recipe_from_run import draft_from_run, learned_search_recipe
from alture_jarvis.site_recipes import SiteRecipeTools

URL = "https://www.yes24.com/Product/Search?domain=ALL&query=%ED%8C%8C%EC%9D%B4%EC%8D%AC"


def _recipe(host: str = "yes24.com") -> dict[str, Any]:
    steps = [
        {"tool": "browser_open", "ok": True, "arguments": {"url": f"https://www.{host}/"}, "evidence": {"url": f"https://www.{host}/"}},
        {"tool": "browser_open", "ok": True, "arguments": {"url": URL.replace("yes24.com", host)}, "evidence": {"url": URL.replace("yes24.com", host)}},
    ]
    recipe = learned_search_recipe(draft_from_run("예스24 에서 파이썬 책 찾아 줘", steps, job_id="j-1"))
    assert recipe is not None
    return recipe


def _write(directory: Path, name: str, data: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _bump(path: Path) -> None:
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))


def _tools(tmp_path: Path) -> tuple[SiteRecipeTools, Path, Path]:
    shipped, learned = tmp_path / "recipes", tmp_path / "documents" / "recipes"
    shipped.mkdir()
    config_ = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out",
                           site_recipe_dir=shipped, documents_dir=tmp_path / "documents")
    return SiteRecipeTools(config_, worker=None), shipped, learned


# ── A. 레시피 ─────────────────────────────────────────────────────────────────────────


def test_a_recipe_added_after_start_is_seen(tmp_path: Path) -> None:
    tools, shipped, _ = _tools(tmp_path)
    assert tools.recipes == {}
    _write(shipped, "yes24_learned", _recipe())
    assert "yes24_learned" in tools.recipes


def test_a_recipe_in_the_learned_folder_is_seen_too(tmp_path: Path) -> None:
    tools, _, learned = _tools(tmp_path)
    assert tools.recipes == {}
    _write(learned, "yes24_learned", _recipe())
    assert "yes24_learned" in tools.recipes


def test_an_edited_recipe_is_reread_and_a_deleted_one_is_gone(tmp_path: Path) -> None:
    tools, shipped, _ = _tools(tmp_path)
    path = _write(shipped, "yes24_learned", _recipe())
    first = tools.recipes["yes24_learned"]
    data = _recipe()
    data["description"] = "고친 설명"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    _bump(path)
    assert tools.recipes["yes24_learned"] is not first
    path.unlink()
    assert "yes24_learned" not in tools.recipes


def test_nothing_changed_means_no_reparse(tmp_path: Path, monkeypatch) -> None:
    tools, shipped, _ = _tools(tmp_path)
    _write(shipped, "yes24_learned", _recipe())
    assert "yes24_learned" in tools.recipes
    calls: list[Path] = []
    real = site_recipes.load_recipes
    monkeypatch.setattr(site_recipes, "load_recipes", lambda d: calls.append(d) or real(d))
    for _ in range(5):
        _ = tools.recipes
    assert calls == []
    path = shipped / "yes24_learned.json"
    _bump(path)
    _ = tools.recipes
    assert calls, "수정 시각이 바뀌었는데 다시 읽지 않았다"


def test_a_broken_file_keeps_the_working_recipes_and_is_not_reparsed_every_time(tmp_path: Path, monkeypatch) -> None:
    tools, shipped, _ = _tools(tmp_path)
    _write(shipped, "yes24_learned", _recipe())
    assert "yes24_learned" in tools.recipes
    (shipped / "broken.json").write_text("{ not json", encoding="utf-8")
    calls: list[Path] = []
    real = site_recipes.load_recipes
    monkeypatch.setattr(site_recipes, "load_recipes", lambda d: calls.append(d) or real(d))
    for _ in range(3):
        assert "yes24_learned" in tools.recipes  # 깨진 파일이 돌던 레시피를 지우지 않는다
    assert len(calls) == 1  # 같은 깨진 상태를 매번 다시 파싱하지 않는다
    (shipped / "broken.json").unlink()
    assert "yes24_learned" in tools.recipes


def test_save_learned_still_reflects_immediately(tmp_path: Path) -> None:
    tools, _, _ = _tools(tmp_path)
    tools.save_learned(_recipe())
    assert "yes24_learned" in tools.recipes


# ── B. 판 번호 ────────────────────────────────────────────────────────────────────────


def _package(root: Path, eol: bytes = b"\n") -> Path:
    package = root / "src" / "alture_jarvis"
    (package / "gen3d").mkdir(parents=True)
    (package / "a.py").write_bytes(b"x = 1" + eol)
    (package / "gen3d" / "c.py").write_bytes(b"y = 2" + eol + b"z = 3" + eol)
    return package


def test_the_build_rule_stays_top_level_only_so_old_mac_apps_accept_new_bundles(tmp_path: Path) -> None:
    """판 지문 규칙은 패키지 **맨 위 .py 만** 센다 — 바꾸면 안 된다.

    11-28 539f54da 가 하위 폴더까지 세게 바꿨는데, 맥 앱 안 업데이트는 받아 푼 묶음의 판을 **이미 깔린 옛 코드**의
    `updater.staged_build` 로 다시 센다(runtime `_mac_update_apply`). 옛 규칙 72bd40e3af01 ≠ 새 규칙 0d5069e1d1ed →
    「받은 것의 판이 다릅니다」로 다음 업데이트가 전부 거부된다(코덱스 교차 검토가 잡음 · 공개 전에 되돌림).
    하위 폴더 변경을 판에 넣으려면 옛 규칙이 세는 **맨 위 파일**이 바뀌게 해야 한다.
    """
    pkg = tmp_path / "pkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "a.py").write_text("x = 1\n", encoding="utf-8")
    (pkg / "sub" / "b.py").write_text("y = 1\n", encoding="utf-8")
    before = code_digest(pkg)
    (pkg / "sub" / "b.py").write_text("y = 2\n", encoding="utf-8")
    assert code_digest(pkg) == before
    (pkg / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert code_digest(pkg) != before
