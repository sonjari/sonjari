"""브라우저 제안 고르기 · ref 복구 · 클릭 명세 · 맡긴 코드 일의 계약 시험 (2026-11-29).

근거: generated_reports/browser_code_1129/ (클로드 진단 → 아스트라 2차 토론). 에어비앤비 실제 판에서 제안 고르기가 원래 화면의
숙소 카드를 고르려 했다. **이 파일은 클로드가 먼저 썼다 — 구현하는 쪽은 고치지 않는다.** 화면의 이름들은 지어낸 것이다.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from alture_jarvis import delegated_branch
from alture_jarvis.browser import BrowserTools, BrowserWorker
from alture_jarvis.code_runtime import declared_check_is_current
from alture_jarvis.config import JarvisConfig


@pytest.fixture()
def opened(tmp_path: Path):
    playwright_api = pytest.importorskip("playwright.sync_api")
    worker = BrowserWorker(JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o",
                                        browser_visual_overlay=False, browser_read_only=False,
                                        browser_action_timeout_sec=4))
    with playwright_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium not installed: {exc}")
        try:
            page = browser.new_page()
            page.set_default_timeout(4000)
            worker._page = page

            def load(html: str):
                page.set_content('<html><head><meta charset="utf-8"></head><body>' + html + "</body></html>")
                return worker, page

            yield load
        finally:
            browser.close()


def _try(call):
    try:
        return call()
    except RuntimeError as exc:
        return {"action": "raised", "error": str(exc)}


# ── 1. 늦게 뜨는 제안이 먼저 있던 카드를 이긴다 (에어비앤비 실제 꼴) ─────────────────
CARDS_THEN_OPTIONS = """
<div class="searchbar"><input id="where" data-jarvis-ref="j1" aria-label="여행지" autocomplete="off">
<div id="drop"></div></div>
<div class="grid"><a href="#card" onclick="window.cardClicks++; return false"><div>해운대구의 집</div></a></div>
<script>
  window.cardClicks = 0; window.picked = '';
  where.addEventListener('input', () => {
    clearTimeout(window.t);
    window.t = setTimeout(() => {
      drop.innerHTML = '';
      for (const name of ['해운대구, 부산광역시', '해운대해수욕장, 부산광역시']) {
        const row = document.createElement('div'); row.textContent = name;
        row.onclick = () => { window.picked = name; where.value = name; drop.innerHTML = ''; };
        drop.appendChild(row);
      }
    }, 700);
  });
</script>"""


def test_delayed_options_beat_earlier_cards(opened) -> None:
    worker, page = opened(CARDS_THEN_OPTIONS)
    result = worker._pick_suggestion(page, {"ref": "j1", "text": "해운대", "choose": "해운대구"})

    assert page.evaluate("() => [window.cardClicks, window.picked]") == [0, "해운대구, 부산광역시"], result
    assert result["action"] == "suggestion_picked" and result["verified"] is True, result


# ── 2. 이미 열린 div 목록(role 없음)을 다시 눌러 닫지 않는다 ────────────────────────
OPEN_DIV_LIST = """
<div class="field"><div id="trigger" data-jarvis-ref="j1" tabindex="0"
  onclick="window.toggles++; list.style.display = list.style.display === 'none' ? 'block' : 'none'">숙련도 선택</div>
<div id="list"><div onclick="window.picked='초급'; list.style.display='none'">초급</div>
<div onclick="window.picked='중급'; trigger.textContent='중급'; list.style.display='none'">중급</div></div></div>
<script>window.toggles = 0; window.picked = '';</script>"""


def test_open_div_list_is_not_retoggled(opened) -> None:
    worker, page = opened(OPEN_DIV_LIST)
    result = worker._pick_suggestion(page, {"ref": "j1", "choose": "중급", "wait_ms": 800})

    assert page.evaluate("() => [window.toggles, window.picked]") == [0, "중급"], result


# ── 3. 어느 칸의 것인지 알 수 없는 후보 둘 → 아무것도 안 누른다 ─────────────────────
AMBIGUOUS_PORTALS = """
<div><input id="from" data-jarvis-ref="j1" aria-label="출발지" autocomplete="off"></div>
<div style="height:600px"></div>
<script>
  window.rowClicks = 0;
  from.addEventListener('input', () => {
    document.querySelectorAll('.portal').forEach(e => e.remove());
    for (const n of [1, 2]) {
      const box = document.createElement('div'); box.className = 'portal';
      const row = document.createElement('div'); row.textContent = '서울역';
      row.onclick = () => window.rowClicks++;
      box.appendChild(row); document.body.appendChild(box);
    }
  });
</script>"""


def test_ambiguous_portal_gets_no_option_click(opened) -> None:
    worker, page = opened(AMBIGUOUS_PORTALS)
    result = _try(lambda: worker._pick_suggestion(page, {"ref": "j1", "text": "서울", "choose": "서울역", "wait_ms": 800}))

    assert page.evaluate("() => window.rowClicks") == 0, result
    assert result["action"] != "suggestion_picked", result


# ── 4. 덮개 창이 칸을 가려도 창 단추를 누르거나 딴 칸에 치지 않는다 ─────────────────
COVERED = """
<input id="where" data-jarvis-ref="j1" aria-label="여행지" style="position:absolute;top:20px;left:20px">
<div role="dialog" aria-modal="true" style="position:fixed;inset:0;background:rgba(0,0,0,.5)">
  <div style="background:#fff;margin:200px auto;width:300px">
    <p>번역 기능 안내</p>
    <input id="other" aria-label="이메일">
    <button type="button" onclick="window.modalClicks++">닫기</button>
  </div>
</div>
<script>window.modalClicks = 0;</script>"""


def test_modal_keeps_unrelated_field_untouched(opened) -> None:
    worker, page = opened(COVERED)
    result = _try(lambda: worker._pick_suggestion(page, {"ref": "j1", "text": "해운대", "choose": "해운대구", "wait_ms": 600}))

    assert page.evaluate("() => [window.modalClicks, other.value]") == [0, ""], result
    assert result["action"] != "suggestion_picked", result


# ── 5. 친 글이 칸에 남은 것 · 줄이 사라진 것만으로는 「확인됨」이 아니다 ──────────────
def _noop_row(handler: str) -> str:
    return f"""
<div><input id="city" data-jarvis-ref="j1" aria-label="도시" autocomplete="off"><ul role="listbox" id="list"></ul></div>
<script>
  city.addEventListener('input', () => {{
    list.innerHTML = '';
    const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = 'New York, NY';
    li.onclick = () => {{ {handler} }};
    list.appendChild(li);
  }});
</script>"""


@pytest.mark.parametrize("handler", ["/* 아무 일도 안 함 */", "list.innerHTML = '';"])
def test_typed_value_and_vanished_row_do_not_verify(opened, handler: str) -> None:
    worker, page = opened(_noop_row(handler))
    result = worker._pick_suggestion(page, {"ref": "j1", "text": "New York", "choose": "New York, NY", "wait_ms": 800})

    assert result.get("verified") is not True, result


# ── 6. 고른 뒤에도, 먼저 채운 다른 칸이 되돌아간 것은 다음 누르기에서 잡힌다 ─────────
DRIFT = """
<input id="start" data-jarvis-ref="j2" aria-label="입사일">
<div><input id="where" data-jarvis-ref="j1" aria-label="근무지" autocomplete="off"><ul role="listbox" id="list"></ul></div>
<button id="save" data-jarvis-ref="j3" type="button" onclick="window.saved++">저장</button>
<script>
  window.saved = 0;
  where.addEventListener('input', () => {
    list.innerHTML = '';
    const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = '부산';
    li.onclick = () => { where.value = '부산'; list.innerHTML = ''; start.value = ''; };
    list.appendChild(li);
  });
</script>"""


def test_confirmed_pick_preserves_other_field_drift(opened) -> None:
    worker, page = opened(DRIFT)
    worker._fill(page, {"ref": "j2", "value": "2026.03.02"})
    worker._pick_suggestion(page, {"ref": "j1", "text": "부", "choose": "부산", "wait_ms": 800})

    held = worker._click(page, {"ref": "j3"})

    assert held["action"] == "not_clicked" and page.evaluate("() => window.saved") == 0, held


# ── 7. ref 되살리기는 이름이 비었거나 같은 이름이 둘이면 멈춘다 ─────────────────────
def _snap_then_replace(opened, after: str):
    worker, page = opened('<div id="box"><input aria-label="여행지"></div>')
    ref = next(e for e in worker._snapshot(page, {})["elements"] if "여행지" in str(e.get("name")))["ref"]
    page.evaluate("html => { box.innerHTML = html; }", after)
    return worker, page, ref


@pytest.mark.parametrize("after", ['<input id="x">', '<input aria-label="여행지"><input aria-label="여행지">'])
def test_ref_recovery_requires_unique_nonempty_match(opened, after: str) -> None:
    worker, page, ref = _snap_then_replace(opened, after)

    with pytest.raises(RuntimeError, match="stale_element_ref"):
        worker._ref_locator(page, ref)


def test_ref_recovery_still_finds_the_single_replacement(opened) -> None:
    worker, page, ref = _snap_then_replace(opened, '<input id="fresh" aria-label="여행지">')

    assert worker._ref_locator(page, ref).get_attribute("id") == "fresh"


# ── 8. 모델에게 보여 주는 클릭 명세 = 실행기가 받는 것 ───────────────────────────────
def test_public_expect_matches_runtime_gate(tmp_path: Path) -> None:
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "d", output_dir=tmp_path / "o")
    tools = BrowserTools(config, BrowserWorker(config))
    spec = next(d["function"] for d in tools._definitions if d["function"]["name"] == "browser_click")
    expect = spec["parameters"]["properties"]["expect"]

    assert sorted(expect["properties"]["kind"]["enum"]) == ["text_appears", "text_disappears", "url_changes"]
    assert "selector" not in expect["properties"]
    assert not any(word in expect.get("description", "") for word in ("count_increases", "number_increases", "selector"))


# ── 9. 맡긴 코드 일: git 실패는 「바뀐 파일 0개」가 아니다 ────────────────────────────
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git 이 없는 환경")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t.example", *args], capture_output=True, check=True)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True, capture_output=True)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "first")
    return root


def _failing(stage: str):
    """`git <stage>` 만 실패시키는 실행기. `diff-names` 는 마지막 요약의 diff."""
    def run(command, **kwargs):
        args = list(command)
        hit = ("--name-status" in args) if stage == "diff-names" else (stage in args)
        if hit:
            return subprocess.CompletedProcess(args, 1, b"", f"injected {stage} failure".encode())
        return subprocess.run(command, **kwargs)
    return run


@needs_git
@pytest.mark.parametrize("stage", ["add", "commit", "diff-names"])
def test_git_failure_survives_to_delegated_result(repo: Path, tmp_path: Path, stage: str) -> None:
    made = delegated_branch.prepare(str(repo), home=tmp_path / "home")
    Path(made["workspace"], "mod.py").write_text("VALUE = 2\n", encoding="utf-8")

    done = delegated_branch.finish(made["worktree"], made["base"], message="일", run=_failing(stage))

    assert done["ok"] is False and done.get("error"), done


@needs_git
def test_a_diff_that_cannot_be_carried_stops_the_job(repo: Path, tmp_path: Path) -> None:
    (repo / "mod.py").write_text("VALUE = 3\n", encoding="utf-8")       # 커밋 안 한 변경

    made = delegated_branch.prepare(str(repo), home=tmp_path / "home", run=_failing("apply"))

    assert made["ok"] is False and made.get("error"), made


def test_a_failed_finish_reaches_the_caller_without_take_home(tmp_path: Path) -> None:
    from alture_jarvis.runtime import JarvisRuntime

    delegated = {"repo": str(tmp_path), "branch": "sonjari/task-1", "worktree": str(tmp_path / "gone"), "base": "abc"}
    result = JarvisRuntime._finish_delegated(None, delegated, "일", None)

    assert result.get("ok") is False and result.get("error"), result
    assert not result.get("take_home"), result


@needs_git
def test_clean_no_change_is_zero(repo: Path, tmp_path: Path) -> None:
    made = delegated_branch.prepare(str(repo), home=tmp_path / "home")

    done = delegated_branch.finish(made["worktree"], made["base"], message="일")

    assert done["ok"] is True and done["changed_count"] == 0, done


# ── 10. 확인 명령은 마지막 실행 결과와 그 뒤 변경으로 판정 ───────────────────────────
CHECK = "python -m pytest -q tests/test_x.py"


def _run(passed: bool, *, ok: bool = True) -> dict:
    return {"tool": "local_run_project_command", "ok": ok, "arguments": {"command": CHECK}, "evidence": {"verified": passed}}


EDIT = {"tool": "local_write_file", "ok": True, "arguments": {"path": "mod.py"}}


@pytest.mark.parametrize("steps, expected", [
    ([_run(True)], True),
    ([_run(True), _run(False)], False),                    # 통과 뒤 실패
    ([_run(True), _run(False, ok=False)], False),          # 통과 뒤 실행 실패
    ([_run(False), _run(True)], True),                     # 실패 뒤 통과
    ([_run(True), EDIT], False),                           # 통과 뒤 수정
])
def test_latest_declared_check_wins(steps: list[dict], expected: bool) -> None:
    assert declared_check_is_current(steps, CHECK) is expected


# ── 11. 칸의 목록 줄이 링크여도 고른다 (네이버 · 국내 쇼핑 자동완성의 흔한 꼴) ─────────
#    1차 구현이 링크가 든 줄을 통째로 뺐다 — 고치기 전 코드는 셋 다 골랐다. 카드 오선택은 「어느 목록이냐」로 막는다(1번 시험).
def _link_list(list_attr: str) -> str:
    return f"""
<div class="search"><input id="q" data-jarvis-ref="j1" autocomplete="off"><ul id="ac" {list_attr}></ul></div>
<script>window.picked = '';
  q.addEventListener('input', () => {{ ac.innerHTML = '';
    for (const n of ['갤럭시 버즈3', '갤럭시 버즈3 프로']) {{
      const li = document.createElement('li'), a = document.createElement('a'); a.href = '#' + encodeURIComponent(n); a.textContent = n;
      a.onclick = (e) => {{ e.preventDefault(); q.value = n; window.picked = n; ac.innerHTML = ''; }}; li.appendChild(a); ac.appendChild(li);
    }} }});</script>"""


ARIA_PORTAL_LINKS = """<input id="q" data-jarvis-ref="j1" aria-controls="pop" autocomplete="off"><div style="height:300px"></div>
<script>window.picked = '';
  q.addEventListener('input', () => { document.getElementById('pop')?.remove();
    const box = document.createElement('div'); box.id = 'pop'; box.setAttribute('role', 'listbox');
    const o = document.createElement('div'); o.setAttribute('role', 'option'); o.innerHTML = '<a href="#x">갤럭시 버즈3 프로</a>';
    o.onclick = (e) => { e.preventDefault(); q.value = '갤럭시 버즈3 프로'; window.picked = q.value; box.remove(); };
    box.appendChild(o); document.body.appendChild(box); });</script>"""


@pytest.mark.parametrize("html", [_link_list(""), _link_list('role="listbox"'), ARIA_PORTAL_LINKS],
                         ids=["ul", "listbox", "aria-portal"])
def test_link_rows_in_the_fields_own_list_are_still_picked(opened, html: str) -> None:
    worker, page = opened(html)
    result = worker._pick_suggestion(page, {"ref": "j1", "text": "갤럭시", "choose": "갤럭시 버즈3 프로", "wait_ms": 1200})

    assert page.evaluate("() => window.picked") == "갤럭시 버즈3 프로", result
    assert result["action"] == "suggestion_picked" and result["verified"] is True, result


# ── 12. 실제 네이버 줄 모양: 검색어 링크 + 「추가」 링크 (2026-11-29 실사이트에서 확인) ──
#    2차 구현은 「줄에 링크가 하나일 때만」이라 네이버 제안을 전부 버렸다. 합격 시험 25개는 통과했었다.
NAVER_ROWS = """
<div class="search_input_box"><input id="query" data-jarvis-ref="j1" role="combobox" aria-controls="layer" autocomplete="off"></div>
<div id="layer" role="dialog"><div class="atcmp_container"><ul role="listbox" id="kw"></ul></div></div>
<script>window.picked = ''; window.added = 0;
  query.addEventListener('input', () => { kw.innerHTML = '';
    ['갤럭시 폴드8', '갤럭시 버즈'].forEach((n, i) => {
      const li = document.createElement('li'); li.setAttribute('role', 'option'); li.setAttribute('aria-selected', 'false');
      li.innerHTML = '<a tabindex="-1" href="#" class="kwd"><span class="fix"><i></i></span><span><strong>갤럭시 </strong>' + n.slice(4) +
        '</span></a><span class="etc"><a tabindex="-1" href="#" class="add"><i>추가</i></a></span>';
      li.querySelector('.kwd').onclick = (e) => { e.preventDefault(); query.value = n; window.picked = n; };
      li.querySelector('.add').onclick = (e) => { e.preventDefault(); window.added++; };
      kw.appendChild(li);
    }); });</script>"""


def test_rows_with_a_primary_link_and_a_helper_link(opened) -> None:
    worker, page = opened(NAVER_ROWS)
    result = worker._pick_suggestion(page, {"ref": "j1", "text": "갤럭시", "choose": "갤럭시 버즈", "wait_ms": 1200})

    assert page.evaluate("() => [window.picked, window.added]") == ["갤럭시 버즈", 0], result
    assert result["action"] == "suggestion_picked" and result["verified"] is True, result


# ── 13. 목록이 치는 동안 · 직후에 여러 번 다시 그려져도 고른다 (네이버 실사이트: 「Element is not attached」) ──
RERENDER = """
<div><input id="q" data-jarvis-ref="j1" role="combobox" aria-controls="ac" autocomplete="off"><ul id="ac" role="listbox"></ul></div>
<script>window.picked = '';
  const draw = () => { ac.innerHTML = '';
    for (const n of ['서울역', '서울숲']) {
      const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = n;
      li.onclick = () => { q.value = n; window.picked = n; ac.innerHTML = ''; clearInterval(window.t); };
      ac.appendChild(li);
    } };
  q.addEventListener('input', () => { draw(); clearInterval(window.t); let k = 0;
    window.t = setInterval(() => { if (++k > 12) return clearInterval(window.t); draw(); }, 120); });</script>"""


def test_a_list_that_redraws_itself_is_still_picked(opened) -> None:
    worker, page = opened(RERENDER)
    result = worker._pick_suggestion(page, {"ref": "j1", "text": "서울", "choose": "서울숲", "wait_ms": 4000})

    assert page.evaluate("() => window.picked") == "서울숲", result
    assert result["action"] == "suggestion_picked" and result["verified"] is True, result
