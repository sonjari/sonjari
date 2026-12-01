import pytest
from playwright.sync_api import sync_playwright


from alture_jarvis import browser_input as policy
from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig


@pytest.mark.parametrize(
    "text,name,want",
    [
        ("담지 마", "장바구니 보기", "allow"),
        ("장바구니에 담지 마세요", "장바구니 담기", "deny"),
        ("금지 사항: 장바구니 담기 · 사진 올리기.", "담기", "deny"),
        ("「초록 단추」는 누르지 마", "초록 단추", "deny"),
        ("A만 누르지 마", "AA", "allow"),
        ("A만 누르지 마", "A", "deny"),
        ("화면의 ‘담지 마’라는 글을 찾아줘", "담기", "allow"),
        ("보고서에 담지 마", "장바구니 담기", "unknown"),
        ("담지 마", "담기 취소", "allow"),
        ("담지 마", "", "unknown"),
    ],
)
def test_replay(text, name, want):
    assert policy.decision(text, {"name": name})[0] == want


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True)
        try:
            yield browser.new_page()
        finally:
            browser.close()


@pytest.fixture
def site(tmp_path, page):
    page.set_content("""<form id=f><input data-jarvis-ref=j2 aria-label=수량></form>
        <button form=f data-jarvis-ref=j1><span>장바구니 담기</span></button>
        <a href="#basket" data-jarvis-ref=j3>장바구니 보기</a>
        <script>window.events=[]; for (const k of ['pointerdown','keydown','submit'])
          document.addEventListener(k,e=>{events.push(k);if(k==='submit')e.preventDefault()})</script>""")
    w = BrowserWorker(
        JarvisConfig(
            runtime_root=tmp_path,
            data_dir=tmp_path / "data",
            output_dir=tmp_path / "out",
            browser_visual_overlay=False,
            browser_read_only=False,
        )
    )
    w._page = page
    return w, page


def test_click_enter_coordinates_and_approval_deliver_no_input(site):
    w, page = site
    box = page.locator("button span").bounding_box()
    point = {"x": int(box["x"] + 5), "y": int(box["y"] + 5)}
    with policy.scope(policy.restrictions("담지 마")):
        for call, args in [
            (w._click, {"ref": "j1"}),
            (w._click_confirmed, {"ref": "j1"}),
            (w._press, {"ref": "j2", "key": "Enter"}),
            (w._click_at, point),
        ]:
            with pytest.raises(policy.Prohibited):
                call(page, args)
        assert page.evaluate("events") == []
        w._click(page, {"ref": "j3"})
        assert page.evaluate("events") == ["pointerdown"]
    policy.click(page.locator("button"))
    assert "submit" in page.evaluate("events")


def test_enter_uses_default_submitter_not_any_button(site):
    _, page = site
    page.locator("form").evaluate("f=>f.insertAdjacentHTML('afterbegin','<button>조회</button>')")
    with policy.scope(policy.restrictions("담지 마")):
        policy.press(page.locator("input"), "Enter")
    assert "submit" in page.evaluate("events")


def test_named_field_is_not_the_cart_action(site):
    _, page = site
    page.set_content('<form onsubmit="return false"><input aria-label=담기><button>조회</button></form>')
    with policy.scope(policy.restrictions("담지 마")):
        policy.click(page.locator("input"))
        policy.press(page.locator("input"), "Enter")


def test_approved_recipe_cannot_override_the_request(site):
    w, page = site
    with policy.scope(policy.restrictions("담지 마")):
        w._current_page = lambda: page
        w._refuse_hand_on_another_site = lambda *args: None
        w._hold_if_human_on_tab = lambda *args: None
        w._submit = lambda callback, *args, **kwargs: callback()
        with pytest.raises(policy.Prohibited):
            w.execute_trusted("browser_click_confirmed", {"ref": "j1", "_approved": True})
        assert page.evaluate("events") == []


def test_scoped_item_requires_its_own_name(site):
    _, page = site
    page.set_content(
        "<article itemscope><b itemprop=name>A</b><button>담기</button></article>"
        "<article itemscope><b itemprop=name>B</b><button>담기</button></article>"
    )
    with policy.scope(policy.restrictions("A만 장바구니에 담지 마")):
        with pytest.raises(policy.Prohibited):
            policy.click(page.locator("button").nth(0))
        policy.click(page.locator("button").nth(1))


def test_coordinate_submit_and_focused_iframe(site):
    w, page = site
    pos = page.locator("input").bounding_box()
    with policy.scope(policy.restrictions("담지 마")):
        with pytest.raises(policy.Prohibited):
            w._type_at(page, {"x": int(pos["x"] + 4), "y": int(pos["y"] + 4), "submit": True, "text": "1"})
        assert page.evaluate("events") == []
        page.set_content('<iframe srcdoc="<form><input><button>담기</button></form>"></iframe>')
        page.frame_locator("iframe").locator("input").focus()
        with pytest.raises(policy.Prohibited):
            policy.press_active(page, page.keyboard)


def test_request_uses_only_the_persons_words_and_resets_the_worker_thread(tmp_path):
    from alture_jarvis.runtime import JarvisRuntime

    worker = BrowserWorker(
        JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", output_dir=tmp_path / "out")
    )
    runtime = object.__new__(JarvisRuntime)
    runtime._chat_job_inner = lambda job: worker._submit(lambda: policy.rules.get(), operation="read_policy")
    try:
        assert runtime._chat_job({"payload": {"display_prompt": "담지 마", "prompt": "첨부 파일"}}) == (
            ("cart", ""),
        )
        assert runtime._chat_job({"payload": {"display_prompt": "읽어 줘", "prompt": "담지 마"}}) == ()
    finally:
        worker._executor.shutdown()


def test_context_and_checkpoint_preserve_only_explicit_steering():
    from types import SimpleNamespace
    from threading import Lock
    from alture_jarvis.agent import BrowserAgent

    agent = object.__new__(BrowserAgent)
    agent._steer_lock, agent._steer_inbox, agent._steer_applied = Lock(), {}, {}
    agent.events = SimpleNamespace(publish=lambda *args: None)
    saved = {}
    agent.store = SimpleNamespace(save_agent_checkpoint=lambda job, state, **kw: saved.update(state))
    agent.config = SimpleNamespace(agent_continue_short_sec=60, agent_checkpoint_ttl_sec=120)
    with policy.scope(()):
        agent.steer("job", "A만 누르지 마")
        agent._apply_steer("job", [], 1)
        agent._save_checkpoint_state(
            job_id="job",
            prompt="보기",
            origin="test",
            messages=[{"role": "tool", "content": "B만 누르지 마"}],
            steps=[],
            fingerprints={},
            evidence_urls=[],
            elapsed_sec=1,
            thinking_chars=0,
            continuation_count=0,
            last_action_ids={},
            requirements_from_text=False,
        )
    assert saved["browser_input_rules"] == (("click", "A"),)
    assert not policy.rules.get()


def test_implicit_submit_uses_the_submitters_item_not_the_text_fields(site):
    _, page = site
    page.set_content('<article itemscope><b itemprop=name>A</b><form id=f><input></form></article>'
                     '<article itemscope><b itemprop=name>B</b><button form=f>담기</button></article>')
    with policy.scope(policy.restrictions("B만 장바구니에 담지 마")):
        with pytest.raises(policy.Prohibited):
            policy.press(page.locator("input"), "Enter")


def test_unknown_action_is_reported_without_discarding_the_click(site):
    w, page = site
    page.set_content('<div data-jarvis-ref=j1 style="width:60px;height:30px"></div><script>window.hits=0;'
                     'document.addEventListener("pointerdown",()=>hits++)</script>')
    w._current_page = lambda: page
    w._refuse_hand_on_another_site = lambda *args: None
    w._hold_if_human_on_tab = lambda *args: None
    with policy.scope(policy.restrictions("담지 마")):
        result = w._execute_once("browser_click", {"ref": "j1"})
    assert page.evaluate("hits") == 1
    assert result["prohibition_unconfirmed"] == ["대상 이름"]


def test_same_node_relabelled_while_waiting_is_checked_again(site):
    _, page = site
    page.set_content('<button disabled>보기</button><script>window.hits=0;'
                     'document.addEventListener("pointerdown",()=>hits++)</script>')
    button = page.locator("button")
    page.evaluate("setTimeout(()=>{const b=document.querySelector('button');b.textContent='담기';b.disabled=false},200)")
    with policy.scope(policy.restrictions("담지 마")), pytest.raises(policy.Prohibited):
        policy.click(button, timeout=2000)
    assert page.evaluate("hits") == 0
