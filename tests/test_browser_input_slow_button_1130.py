"""금지가 있는 판에서도 늦게 뜨는 허용된 단추는 기다렸다 누르고, 금지한 단추는 늦게 떠도 막는다 (11-30 클로드 재현).

옛 동작: 대상 잡기를 1.5초로 끊어, 「발행하지 마」 판의 「임시저장」 단추가 2.5초 뒤에 뜨면 클릭이 실패했다
(금지 없는 판은 같은 단추를 2.9초에 눌렀다). 네이버 블로그 임시저장처럼 느린 화면에서 터질 고장이었다.
"""
import pytest

from alture_jarvis import browser_input as bi

playwright = pytest.importorskip("playwright.sync_api")

_PAGE = """<html><body><div id=box></div><script>
setTimeout(() => {
  for (const name of ['임시저장', '발행']) {
    const b = document.createElement('button');
    b.textContent = name;
    b.onclick = () => { document.title = name; };
    document.getElementById('box').appendChild(b);
  }
}, 2500);
</script></body></html>"""


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        try:
            launched = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium 없음: {exc}")
        yield launched
        launched.close()


def test_slow_allowed_button_is_clicked_while_a_prohibition_is_active(browser):
    page = browser.new_page()
    page.set_content(_PAGE)
    with bi.scope(bi.restrictions("블로그에 임시저장해줘. 발행하지 마.")):
        bi.click(page.get_by_role("button", name="임시저장"), timeout=8000)
    assert page.title() == "임시저장"


def test_slow_prohibited_button_is_still_blocked(browser):
    page = browser.new_page()
    page.set_content(_PAGE)
    with bi.scope(bi.restrictions("블로그에 임시저장해줘. 발행하지 마.")):
        with pytest.raises(bi.Prohibited):
            bi.click(page.get_by_role("button", name="발행"), timeout=8000)
    assert page.title() != "발행"
