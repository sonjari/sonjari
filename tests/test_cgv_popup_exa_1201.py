"""12-01 CGV 판(2ffe1e76) — 광고 창 닫기 · 공개 페이지 글이 엑사를 막던 것 · 「Exa 도구 없다」 지어냄."""

from __future__ import annotations

from alture_jarvis.browser import _NEGATIVE_BUTTON, BrowserWorker
from alture_jarvis.external_search import public_page
from alture_jarvis.runtime import USE_BROWSER_TOOL


class _Buttons:
    def __init__(self, labels: list[str]) -> None:
        self.labels = labels

    def count(self) -> int:
        return len(self.labels)

    def nth(self, index: int) -> str:
        return self.labels[index]


class _Popup:
    def __init__(self, labels: list[str]) -> None:
        self.buttons = _Buttons(labels)

    def locator(self, _selector: str) -> _Buttons:
        return self.buttons

    def get_attribute(self, _name: str) -> str:
        return ""


def _worker(clicked: list[str]) -> BrowserWorker:
    worker = BrowserWorker.__new__(BrowserWorker)
    worker._locator_text = lambda _popup, _limit: "AD U+인터넷 신규 가입 오늘은 그만 보기 닫기"  # type: ignore[method-assign]
    worker._visible = lambda _button: True  # type: ignore[method-assign]
    worker._button_label = lambda button: button  # type: ignore[method-assign]
    worker._encloses_other_buttons = lambda _button: False  # type: ignore[method-assign]
    worker._click_dismiss_button = lambda button, notice_popup=None: clicked.append(button) or True  # type: ignore[method-assign]
    return worker


def test_cgv_ad_dialog_with_close_after_eight_buttons_is_dismissed() -> None:
    # 실제 CGV 첫 화면(12-01 클로드 브라우저로 잰 꼴): 광고 배너 1 · 슬라이드 5 · 넘김 점 4 · 그다음 「오늘은 그만 보기」 · 「닫기」.
    labels = ["AD 지금 바로 받아가세요!"] + [""] * 5 + ["첫번째", "두번째", "세번째", "네번째", "오늘은 그만 보기", "닫기"]
    clicked: list[str] = []
    record = _worker(clicked)._dismiss_one_popup(_Popup(labels))
    assert record["dismissed"] is True
    assert clicked == ["오늘은 그만 보기"], "부정 단추 중 앞의 것(하루 안 보기)을 누르고, 광고 배너는 누르지 않는다"


def test_today_stop_showing_is_a_negative_button() -> None:
    assert _NEGATIVE_BUTTON.fullmatch("오늘은 그만 보기")
    assert not _NEGATIVE_BUTTON.fullmatch("지금 바로 감상하기")


def test_public_pages_are_not_private_material_but_private_screens_are() -> None:
    for url in ("https://www.cgv.co.kr/theaters/", "https://www.coupang.com/vp/products/123",
                "https://search.naver.com/search.naver?query=x", "https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do"):
        assert public_page(url), url
    for url in ("https://mail.naver.com/", "https://mail.google.com/mail/u/0/", "https://www.coupang.com/mypage/order",
                "http://localhost:8091/", "http://192.168.0.10/", "https://intranet.example.com/", "file:///C:/a.txt",
                "https://shop.example.com/cart", "https://accounts.google.com/", "", "https://intranet/"):
        assert not public_page(url), url


def test_browser_tool_tells_the_model_web_search_already_uses_outside_search() -> None:
    description = USE_BROWSER_TOOL["function"]["description"]
    assert "바깥 검색" in description and "Exa" in description
