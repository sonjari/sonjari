"""편집기 모의 DOM이 제공하는 한 단추의 표시 글자와 접근성 이름."""


class ButtonHandle:
    parent_frame = None

    def __init__(self, locator):
        self.locator = locator

    def as_element(self):
        return self

    def dispose(self):
        pass

    def owner_frame(self):
        return self

    def evaluate_handle(self, script):
        assert "closest" in script
        return self

    def evaluate(self, script):
        assert "innerText" in script
        return self.locator.inner_text()

    def get_by_role(self, role, *, name, exact):
        accessible = self.locator.get_attribute("aria-label") or self.locator.inner_text()
        return ButtonMatches(self if role == "button" and exact and name == accessible else None)

    def click(self, *, trial=False, timeout):
        if not trial:
            self.locator.click(timeout=timeout)


class ButtonMatches:
    def __init__(self, button):
        self.button = button

    def or_(self, other):
        return self if self.button else other

    def evaluate_all(self, script, button):
        assert "includes" in script
        return self.button is button
