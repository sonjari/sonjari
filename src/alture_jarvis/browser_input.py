"""사용자 발화에서 얻은 금지와 실제 입력 대상을 한 곳에서 대조한다."""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from . import form_selection
from .plan import _BAN_LIST_HEAD, _prohibited_spans, _QUOTED_SPAN


rules = ContextVar("browser_input_rules", default=None)
notes = ContextVar("browser_input_notes", default=None)

# DOM에는 한국어 부정 명령의 범위가 없다. 명령절과 대상 이름을 분리하고 동명 부분 일치는 쓰지 않는다.
_COMMAND = re.compile(
    r"(?<!\w)(담|누르|클릭하|[가-힣]{1,16}하)지\s*(?:마(?:세요|십시오|라)?|말(?:고|아(?:줘|요)?|아라|아주세요| 것)?)(?!\w)"
)
_CART = re.compile(r"(?:장바구니(?:에|에다)?\s*)?담기|장바구니(?:에)?\s*추가|add to (?:cart|basket)", re.I)
_LABEL = re.compile(r"(.+?)(?:\s*(?:버튼|단추|링크))?(?:만|은|는|을|를)?$")


def _norm(value):
    return " ".join(value.split()).casefold()


def _object(prefix):
    prefix = prefix.strip()
    if not prefix:
        return ""
    match = _LABEL.fullmatch(prefix)
    return (match[1].strip().strip("「」『』“”‘’\"'") if match else prefix).strip()


def restrictions(prompt: str) -> tuple[tuple[str, str], ...]:
    found = []
    # 따온 지시문 안의 동사는 실행 지시가 아니다. 따온 단추 이름은 원문 위치에서 꺼낸다.
    plain = _QUOTED_SPAN.sub(lambda m: " " * len(m[0]), prompt)
    for match in _COMMAND.finditer(plain):
        start = max((plain.rfind(c, 0, match.start()) for c in ".!?,;:\n·"), default=-1) + 1
        prefix = prompt[start : match.start()].strip()
        # 대상을 이어 쓰는 '-고' 뒤는 다음 명령이다.
        links = list(re.finditer(r"(?:하고|말고|보고)\s+(?=\S)", plain[start : match.start()]))
        if links:
            prefix = prompt[start + links[-1].end() : match.start()].strip()
        prefix = prefix.removesuffix("절대로").removesuffix("절대").strip()
        if match[1] == "담":
            if prefix in {"", "장바구니에", "장바구니에는", "장바구니엔", "장바구니에만"}:
                found.append(("cart", ""))
            elif prefix.endswith(" 장바구니에"):
                found.append(("cart", _object(prefix.removesuffix(" 장바구니에"))))
            else:
                found.append(("uncertain", prefix + " 담기"))
        elif match[1].endswith("하") and match[1] != "클릭하":
            verb = match[1][:-1]
            found.append(("uncertain", prefix + " " + verb) if prefix else ("action", verb))
        else:
            label = _object(prefix)
            if prefix and not label:
                found.append(("uncertain", prefix))
            else:
                found.append(("click", label))
    for lo, hi in _prohibited_spans(plain):
        head = _BAN_LIST_HEAD.match(plain, lo)
        for item in re.split(r"[,·\n]", prompt[head.end() : hi]):
            item = item.strip()
            if _CART.fullmatch(item):
                found.append(("cart", ""))
            elif item.endswith((" 누르기", " 클릭")):
                found.append(("click", _object(item.rsplit(" ", 1)[0])))
            elif item:
                found.append(("action", item.removesuffix("하기")))
    return tuple(dict.fromkeys(found))


@contextmanager
def scope(values):
    token = rules.set(tuple(values))
    try:
        yield
    finally:
        rules.reset(token)


def job_scope(run):
    @wraps(run)
    def scoped(worker, prompt, **kwargs):
        existing = rules.get()
        with scope(restrictions(prompt) if existing is None else existing), form_selection.scope(form_selection.State()):
            return run(worker, prompt, **kwargs)

    return scoped


def extend(values):
    rules.set(tuple(dict.fromkeys((*(rules.get() or ()), *values))))


def checks_target():
    return any(action != "uncertain" for action, _ in rules.get() or ())


def decision(values, target):
    """원기록에도 적용할 수 있는 판정. 실제 대상 이름과 폼의 기본 제출 단추만 증거다."""
    if isinstance(values, str):
        values = restrictions(values)
    if "related" in target:
        unresolved = ("unknown", "제출 대상") if values and target.get("unknown_submitter") else ("allow", "")
        for related in target["related"]:
            outcome = decision(values, related)
            if outcome[0] == "deny":
                return outcome
            if outcome[0] == "unknown":
                unresolved = outcome
        return unresolved
    labels = target.get("names", [target.get("name")])
    names = {_norm(name) for name in labels if isinstance(name, str) and name.strip()}
    actions = {_norm(name) for name in target.get("actions", names) if isinstance(name, str) and name.strip()}
    uncertain = "제출 대상" if values and target.get("unknown_submitter") else ""
    for action, label in values:
        if action == "click" and (not label or _norm(label) in names):
            return "deny", label or "누르기"
        if action == "action" and label and {_norm(label), _norm(label) + "하기"} & actions:
            return "deny", label
        if action == "cart" and any(_CART.fullmatch(name) for name in actions):
            owners = {_norm(v) for v in target.get("owners", ()) if isinstance(v, str) and v.strip()}
            if not label or _norm(label) in owners:
                return "deny", "장바구니 담기"
            if len(owners) != 1:
                uncertain = label
        if action == "uncertain" or not names:
            uncertain = label or "대상 이름"
    return ("unknown", uncertain) if uncertain else ("allow", "")


# Enter가 글 입력을 제출하는 경우에만 같은 폼의 첫 제출 단추도 대상이 된다.
_TARGET = """(node, key) => {
 const control = 'button,a[href],input,label,select,textarea,[role=button],[role=link],[onclick]';
 const el = node.closest(control) || node;
 const related = [];
 let unknownSubmitter = false;
 const add = e => {
   if (!e) return;
   const ids = (e.getAttribute('aria-labelledby') || '').split(/\\s+/);
   const by = ids.map(id => e.getRootNode().getElementById?.(id)?.textContent || '').join(' ').trim();
   const name = by || e.getAttribute('aria-label') ||
     (e.tagName === 'INPUT' ? (['button','submit','image'].includes(e.type) ? e.value || e.alt : '') : e.innerText) ||
     e.getAttribute('title') || [...(e.labels || [])].map(l => l.innerText).join(' ');
   const text = (name || '').trim();
   const action = (key === 'click' || e.matches(control)) &&
     (!e.matches('input,textarea,select,label') || ['submit','image','button'].includes(e.type));
   const item = e.closest('[itemscope]');
   const owners = item ? [...item.querySelectorAll('[itemprop~=name]')]
     .filter(n => n.closest('[itemscope]') === item)
     .map(n => (n.content || n.innerText || '').trim()).filter(Boolean) : [];
   related.push({name:text, actions: action ? [text] : [],
                 owners: owners.length === 1 ? owners : []});
 };
 add(el);
 if (el.tagName === 'LABEL') add(el.control);
 if (key === 'enter' && el.tagName === 'INPUT' && el.form &&
     ['text','search','email','number','password','date','url','tel','time','month','week','datetime-local'].includes(el.type)) {
   const def = [...el.getRootNode().querySelectorAll('button,input')].find(b => b.form === el.form &&
      ['submit','image'].includes(b.type));
   if (def && !def.matches(':disabled')) {
     add(def);
     unknownSubmitter = !related.at(-1).name;
   } else if (!def) unknownSubmitter = true;
 }
 if (key === 'enter' && el.tagName === 'INPUT' && !el.form && !['button','submit','image'].includes(el.type))
   unknownSubmitter = true;
 return {related, unknown_submitter: unknownSubmitter};
}"""


class Prohibited(RuntimeError):
    pass


def inspect(target):
    outcome, reason = decision(rules.get(), target)
    if outcome == "deny":
        raise Prohibited("browser_action_prohibited:" + reason)
    if outcome == "unknown" and notes.get() is not None and reason not in notes.get():
        notes.get().append(reason)


def _key(key):
    return key.lower().rsplit("+", 1)[-1].replace("numpadenter", "enter")


def check(el, key="click"):
    if not rules.get() or _key(key) not in {"enter", "click", "space", " "}:
        return
    try:
        target = el.evaluate(_TARGET, _key(key))
    except Exception:
        target = None
    inspect(target if isinstance(target, dict) else {})


@contextmanager
def target(el, key="click", timeout=None):
    if checks_target() and _key(key) in {"enter", "click", "space", " "} and hasattr(el, "element_handle"):
        # 원래 클릭이 기다리던 만큼 기다린다. 1.5초로 끊으면 늦게 뜨는 허용된 단추(「발행하지 마」 판의 「임시저장」)까지
        #   못 눌렀다(11-30 클로드 재현: 금지 없음 2.9초 성공 · 금지 있음 1.5초 실패).
        handle = el.element_handle(timeout=timeout if timeout is not None else 30000)
        if handle is None:
            raise RuntimeError("browser_input_target_detached")
        try:
            check(handle, key)
            yield handle
        finally:
            handle.dispose()
    else:
        check(el, key)
        yield el


def click(el, **kwargs):
    with target(el, timeout=kwargs.get("timeout")) as pinned:
        if checks_target():
            # 동작 가능성을 기다리는 동안 같은 노드의 이름이나 기본 제출 단추도 바뀔 수 있다.
            pinned.click(trial=True, **kwargs)
            check(pinned)
        pinned.click(**kwargs)


def press(el, key, **kwargs):
    with target(el, key, timeout=kwargs.get("timeout")) as pinned:
        if checks_target() and _key(key) in {"enter", "space", " "}:
            pinned.focus()
            check(pinned, key)
        pinned.press(key, **kwargs)


def press_active(frame, keyboard):
    if not checks_target():
        if rules.get():
            inspect({})
        keyboard.press("Enter")
        return
    while True:
        handle = frame.evaluate_handle("""() => {
          let el = document.activeElement;
          while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
          return el;
        }""")
        try:
            el = handle.as_element()
            if not el:
                raise RuntimeError("browser_input_focus_changed")
            child = el.content_frame()
            if child is None:
                press(el, "Enter")
                return
            frame = child
        finally:
            handle.dispose()


def click_point(page, x, y, ax, *, submit=False):
    if not checks_target():
        if rules.get():
            inspect({})
        page.mouse.click(x, y)
        return
    frame = page.main_frame
    while True:
        handle = frame.evaluate_handle(
            """([x,y]) => {
          let el = document.elementFromPoint(x,y);
          while (el?.shadowRoot) {
            const inner = el.shadowRoot.elementFromPoint(x,y);
            if (!inner || inner === el) break;
            el = inner;
          }
          return el;
        }""",
            [x, y],
        )
        try:
            el = handle.as_element()
            if el is None:
                raise RuntimeError("browser_input_point_changed")
            pos = el.evaluate(
                """(el,[x,y]) => {
              const r = el.getBoundingClientRect();
              return {x:x-r.left-el.clientLeft, y:y-r.top-el.clientTop};
            }""",
                [x, y],
            )
            child = el.content_frame()
            if child is not None:
                frame, x, y = child, pos["x"], pos["y"]
                continue
            # 닫힌 섀도의 안쪽 단추 이름은 접근성 트리에만 남을 수 있다.
            if ax.get("role") in {"button", "link"} and ax.get("own_name"):
                inspect({"name": ax["own_name"]})
            check(el)
            if submit:
                check(el, "enter")
            el.click(trial=True, position=pos, timeout=1500)
            check(el)
            if submit:
                check(el, "enter")
            el.click(position=pos, timeout=1500)
            return
        finally:
            handle.dispose()
