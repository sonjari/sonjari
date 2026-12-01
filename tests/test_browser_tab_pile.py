"""탭이 쌓이는 것 — 상한은 있었는데 **세는 목록이 비어 있었다** (2026-09-16, 사용자 두 번째 지적).

`browser_max_tabs` 를 6 으로 두고 동작이 끝날 때마다 정리를 불렀는데도 탭이 18장이 됐다.
정리가 `_our_pages` 에 적힌 탭만 닫기 때문이다 — 사이트가 스스로 띄운 탭(`target="_blank"`
링크, 상세 팝업)은 아무도 안 적었다. 상한이 아니라 **분모**가 문제였다(사고 S 와 같은 가족).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from alture_jarvis.browser import BrowserWorker
from alture_jarvis.config import JarvisConfig


class _FakePage:
    def __init__(self, url: str) -> None:
        self.url = url
        self.closed = False
        self.parent = None
        self.heading = ""
        empty = SimpleNamespace(count=lambda: 0, first=SimpleNamespace(is_visible=lambda: False))
        self.frames = [SimpleNamespace(locator=lambda _: empty, get_by_text=lambda _: empty)]

    def evaluate(self, script):
        if "visibilityState" in script:
            return "hidden"
        assert "document.readyState" in script
        return "complete"

    def opener(self):
        return self.parent

    def title(self):
        return self.heading

    def is_closed(self) -> bool:
        return self.closed

    def close(self) -> None:
        self.closed = True


class _FakeContext:
    def __init__(self, pages: list[_FakePage]) -> None:
        self._pages = pages

    @property
    def pages(self) -> list[_FakePage]:
        return [page for page in self._pages if not page.closed]


def _worker(tmp_path: Path, **values) -> BrowserWorker:
    config = JarvisConfig(runtime_root=tmp_path, data_dir=tmp_path / "data", **values)
    return BrowserWorker(config)


def test_tabs_the_site_opened_during_our_action_are_ours(tmp_path: Path) -> None:
    worker = _worker(tmp_path)
    root = _FakePage("https://local.test/list")
    opened = _FakePage("https://local.test/popup")
    worker._context = _FakeContext([root])
    worker._step_origin = worker._page = root
    worker._pages_before_action = worker._page_ids()
    worker._action_depth = 0
    personal = _FakePage("https://local.test/personal")
    personal.parent = root
    worker._claim_if_we_caused_it(personal)
    assert worker._our_pages == [], "우리가 쉬는 동안 생긴 탭은 사람의 것이다"

    worker._action_depth = 1
    worker._claim_if_we_caused_it(opened)
    assert worker._our_pages == []
    opened.parent = root
    worker._claim_if_we_caused_it(opened)
    assert worker._our_pages == [id(opened)]


def test_the_cap_actually_closes_directly_created_tabs(tmp_path: Path) -> None:
    """상한 6, 탭 10장(전부 우리 동작 중에 생긴 것) → 6장으로 줄어든다."""
    worker = _worker(tmp_path, browser_max_tabs=6)
    pages = [_FakePage(f"https://example.com/{index}") for index in range(10)]
    worker._context = _FakeContext(pages)  # type: ignore[assignment]
    worker._page = pages[-1]
    worker._action_depth = 1
    for page in pages:
        worker._claim_page(page)

    closed = worker._prune_tabs()

    assert closed == 4
    assert len(worker._context.pages) == 6
    assert not pages[-1].closed, "지금 보는 탭은 남긴다"
    assert [page.url for page in worker._context.pages][0] == "https://example.com/4", "오래된 것부터 닫는다"


def test_a_tab_the_person_opened_is_left_alone(tmp_path: Path) -> None:
    """**붙어 쓰는 크롬**에서는 사람의 탭을 상한을 넘겨서라도 남긴다."""
    worker = _worker(tmp_path, browser_max_tabs=2)
    worker._connect_mode = "attached"
    mine = [_FakePage(f"https://example.com/{index}") for index in range(4)]
    theirs = _FakePage("https://nid.naver.com/login")
    worker._context = _FakeContext([theirs, *mine])  # type: ignore[assignment]
    worker._page = mine[-1]
    worker._action_depth = 1
    for page in mine:
        worker._claim_page(page)

    assert worker._prune_tabs() == 3

    assert not theirs.closed
    assert theirs in worker._context.pages


def test_the_cap_of_zero_turns_tidying_off(tmp_path: Path) -> None:
    worker = _worker(tmp_path, browser_max_tabs=0)
    pages = [_FakePage(f"https://example.com/{index}") for index in range(9)]
    worker._context = _FakeContext(pages)  # type: ignore[assignment]
    worker._page = pages[0]
    worker._action_depth = 1
    for page in pages:
        worker._claim_page(page)

    assert worker._prune_tabs() == 0
    assert len(worker._context.pages) == 9


def test_an_unclaimed_tab_is_immune_in_attached_mode(tmp_path: Path) -> None:
    """출처 불명인 탭은 수가 많아도 그대로 남는다."""
    worker = _worker(tmp_path, browser_max_tabs=1)
    worker._connect_mode = "attached"
    pages = [_FakePage(f"https://example.com/{index}") for index in range(12)]
    worker._context = _FakeContext(pages)  # type: ignore[assignment]
    worker._page = pages[0]
    # 아무것도 적지 않는다 — 사이트가 스스로 띄운 탭이 예전에 이 상태였다.
    assert worker._our_pages == []

    assert worker._prune_tabs() == 0
    assert len(worker._context.pages) == 12


def test_tabs_that_appeared_during_the_action_are_pruned(tmp_path: Path) -> None:
    """명시적인 광고여도 작업 탭의 자식만 닫는다."""
    worker = _worker(tmp_path, browser_max_tabs=6)
    root, child, stranger = [_FakePage(f"https://local.test/{i}") for i in range(3)]
    child.parent = root
    child.heading = stranger.heading = "광고"
    worker._context = _FakeContext([root])
    worker._step_origin = worker._page = root
    before = worker._page_ids()
    worker._context._pages.extend([stranger, child])
    assert worker._prune_tabs(step_start=before) == 1
    assert worker._context.pages == [root, stranger]


def test_the_pile_does_not_grow_across_steps(tmp_path: Path) -> None:
    """콜백이 늦어도 목록 차이와 opener로 그 걸음의 광고만 찾는다."""
    worker = _worker(tmp_path, browser_max_tabs=6)
    root = _FakePage("https://local.test/root")
    old = _FakePage("https://local.test/previous")
    old.parent, old.heading = root, "광고"
    worker._step_origin = worker._page = root
    worker._context = _FakeContext([root, old])
    for n in range(3):
        before = worker._page_ids()
        child = _FakePage(f"https://local.test/fresh{n}")
        child.parent, child.heading = root, "광고"
        worker._context._pages.append(child)
        assert worker._prune_tabs(step_start=before) == 1
        worker._claim_if_we_caused_it(old)  # 늦게 온 이전 탭의 이벤트
        assert worker._context.pages == [root, old]


def test_attached_chrome_is_not_widened(tmp_path: Path) -> None:
    """사람의 크롬에 붙어 쓸 때는 넓히지 않는다 — 그동안 사람이 연 탭까지 우리 것이 된다."""
    worker = _worker(tmp_path, browser_max_tabs=2)
    worker._connect_mode = "attached"
    pages = [_FakePage(f"https://example.com/{index}") for index in range(8)]
    worker._context = _FakeContext(pages)  # type: ignore[assignment]
    worker._page = pages[0]
    worker._pages_before_action = {id(pages[0])}

    assert worker._prune_tabs() == 0
    assert len(worker._context.pages) == 8


def test_late_restoration_kept_while_confirmed_new_ad_is_closed(tmp_path: Path) -> None:
    worker = _worker(tmp_path, browser_max_tabs=6)
    worker._connect_mode = "spawned"
    root = _FakePage("https://local.test/root")
    worker._step_origin = worker._page = root
    worker._context = _FakeContext([root])
    before = worker._page_ids()
    restored = [_FakePage(f"https://local.test/old/{i}") for i in range(25)]
    worker._context._pages.extend(restored)
    for page in restored:
        worker._claim_if_we_caused_it(page)
    child = _FakePage("https://local.test/ad")
    child.parent, child.heading = root, "광고"
    worker._context._pages.append(child)
    assert worker._prune_tabs(step_start=before) == 1
    assert worker._context.pages == [root, *restored]


def test_unclaimed_restored_pages_remain_in_dedicated_chrome(tmp_path: Path) -> None:
    worker = _worker(tmp_path, browser_max_tabs=6)
    worker._connect_mode = "spawned"
    restored = [_FakePage(f"https://local.test/old/{i}") for i in range(26)]
    worker._context = _FakeContext(restored)
    worker._page = restored[-1]
    assert worker._prune_tabs() == 0
    assert worker._context.pages == restored


def test_the_gauge_tells_the_truth_about_what_it_could_not_close(tmp_path: Path) -> None:
    """「닫을 것이 없었다」와 「닫으려 했는데 못 했다」를 가른다 — 이게 없어서 세 판을 헛봤다."""

    class _Stubborn(_FakePage):
        def close(self) -> None:
            raise RuntimeError("target closed")

    worker = _worker(tmp_path, browser_max_tabs=2)
    worker._connect_mode = "spawned"
    pages = [_Stubborn(f"https://example.com/{index}") for index in range(6)]
    worker._context = _FakeContext(pages)  # type: ignore[assignment]
    worker._page = pages[-1]
    for page in pages:
        worker._claim_page(page)

    assert worker._prune_tabs() == 0
    assert worker._tab_census["wanted_to_close"] == 4
    assert worker._tab_census["refused_to_close"] == 4


def test_a_chrome_we_attached_to_on_our_own_profile_is_ours(tmp_path: Path) -> None:
    """★ 「우리가 안 띄웠다」 ≠ 「우리 것이 아니다」 (2026-09-16 실측).

    앞 판의 백엔드가 띄운 크롬은 포트를 쥔 채 남고, 다음 판은 거기에 **붙는다**.
    그것을 남의 창으로 읽어서 창도 안 내리고(3.4초 뺏김) 탭도 안 닫았다(26장 그대로).
    """
    worker = _worker(tmp_path, browser_max_tabs=6)
    worker._connect_mode = "attached"

    worker._attached_is_ours = False  # 사람이 자기 프로필로 포트를 열어 둔 크롬
    assert worker._browser_is_ours() is False
    pages = [_FakePage(f"https://example.com/{index}") for index in range(20)]
    worker._context = _FakeContext(pages)  # type: ignore[assignment]
    worker._page = pages[0]
    assert worker._prune_tabs() == 0, "남의 창은 손대지 않는다"

    worker._attached_is_ours = True  # 우리 프로필로 떠 있던 우리 크롬
    assert worker._browser_is_ours() is True
    assert worker._prune_tabs() == 0
    assert worker._context.pages == pages
