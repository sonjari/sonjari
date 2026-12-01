"""Compare a submitted form's explicit control state to the current user contract."""
from collections import defaultdict
from contextlib import ExitStack, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import date
import hashlib
import re
from urllib.parse import urlsplit
from uuid import uuid4

from .clock import WEEKDAYS_KO
from .dates import requested_stay
from .plan import without_excluded_parts


# Option names normally come from the form itself. These equivalences also let a
# request and an accessible control use different languages.
_ALIASES = (
    ("왕복", "round trip", "round-trip", "roundtrip"),
    ("편도", "one way", "one-way"),
    ("일반석", "economy", "economy class"), ("비즈니스석", "business class"),
    ("최신순", "newest first"), ("가격 낮은 순", "price low to high"),
)
# An itinerary can specify both legs without naming the option. This inference
# is usable only when the form actually exposes the corresponding alternative.
_OPTION_FIELDS = {"왕복": ("depart", "return")}
_FIELDS = {
    "depart": ("출발일", "출발 날짜", "가는 날", "출발", "depart", "departure date"),
    "return": ("귀국일", "복귀일", "돌아오는 날", "오는 날", "귀국", "복귀", "돌아오는", "return date", "return"),
    "origin": ("출발지", "출발", "출발 도시", "출발 공항", "from", "origin", "departure city"),
    "destination": ("도착지", "도착", "도착 도시", "도착 공항", "to", "destination", "arrival city"),
    "adult": ("성인", "어른", "adults", "adult"), "child": ("아동", "어린이", "소아", "children", "child"),
}
# A visible option alone doesn't define an axis. Both sides must belong to
# the same exclusive choice, or the user must explicitly name the group.
_AXES = {
    "여정": (("여정", "여정 유형", "여정 구분", "항공권 유형", "trip type", "journey type"), ("왕복", "편도", "다구간")),
    "좌석": (("좌석", "좌석 등급", "cabin", "class"), ("일반", "일반석", "프리미엄", "비즈니스석", "일등석")),
    "정렬": (("정렬", "정렬 기준", "sort"), ("최신순", "추천순", "가격 낮은 순", "인기순")),
    "색상": (("색상", "색깔", "색", "color"), ("검정색", "파란색", "흰색", "빨간색")),
}
_AMBIGUOUS = re.compile(r"비교|별도로|따로|각각|필요\s*없|상관\s*없|가능하면|무관|제외|말고|대신|아니|빼|아닌|아님|취소|하지\s*마|또는|거나|여부|인지|\b(?:or|except|instead|not|compare|whether|optional|avoid|without)\b", re.I)
_DATE = r"(?:(?:\d{4})[-./년]\s*)?\d{1,2}(?:[-./]|월\s*)\d{1,2}(?:일)?"
_WEEKDAY = r"(?:\s*[(（]?[월화수목금토일](?:요일)?[)）]?)?"
_POSITIVE = re.compile(r"(?:확인(?:했습니다|했어요|했다|되었습니다|됐습니다|함|완료)?|조회했(?:습니다|어요|다))\s*[.*!)]*$|\b(?:confirmed|verified)\b", re.I)
_UNCERTAIN = re.compile(r"않|아니|아닌|아님|못|불가|미확인|불확실|요청(?!하신)|부탁|필요|여부|인지|지만|대신|예정|하려|아직|없|하겠|[?？]|\b(?:not|unable|unconfirmed|requested|please|if|but)\b", re.I)

_RESULT_CLAIM = re.compile(
    r"(?:결과|항공편|항공권|상품|객실|매물)(?:[을를이가은는])?\s*(?:(?:모두|전부|직접|다)\s*)?(?:확인|조회)"
    r"|\b(?:confirmed|verified)\b[^.!?;]{0,50}\b(?:results?|flights?|tickets?|products?|listings?)\b"
    r"|\b(?:results?|flights?|tickets?|products?|listings?)\s+(?:(?:were|are|all)\s+)*"
    r"(?:confirmed|verified)\b", re.I)


def _norm(text):
    return re.sub(r"[\s-]+", "", text.casefold())


def _forms(name):
    return next((group for group in _ALIASES if any(_norm(name) == _norm(v) for v in group)), (name,))


def _mention(text, label):
    # Don't bind "일반" to "일반석", a city substring, a quantity, or a price.
    if not label or re.match(r"^[\d₩$€£]", label):
        return False
    pattern = re.escape(label).replace(r"\ ", r"\s+")
    return bool(re.search(r"(?<!\w)" + pattern + r"(?=$|\W|으로|로|을|를|은|는|이지만|만|과|와|에서|까지)", text, re.I))


def _alternatives(words):
    return "|".join(re.escape(v) for v in sorted(words, key=len, reverse=True))


def _date_parts(text):
    digits = [int(n) for n in re.findall(r"\d+", text)]
    if len(digits) not in (2, 3):
        return None
    year, month, day = digits if len(digits) == 3 else (0, *digits)
    try:
        date(year or 2000, month, day)
    except ValueError:
        return None
    return year, month, day


def _field_requests(text):
    found = defaultdict(set)
    date_labels = {v: key for key in ("depart", "return") for v in _FIELDS[key]}
    label = _alternatives(date_labels)
    weekday = r"(?:(?:이번|다음)\s*주\s*)?[월화수목금토일]요일"
    for m in re.finditer(rf"(?P<day>{weekday})(?:에|날)?\s*(?P<label>{label})", text, re.I):
        if not re.search(_DATE + r"\s*[(（]?\s*$", text[:m.start()]):
            found[date_labels[m["label"].casefold()]].add(m["day"])
    dates = re.compile(rf"(?<!\w)(?P<date>{_DATE}){_WEEKDAY}\s*(?P<label>{label})"
                       rf"|(?<!\w)(?P<first>{label})(?:은|는|일)?\s*[:=]?\s*(?P<value>{_DATE})(?!\d)", re.I)
    for m in dates.finditer(text):
        key = date_labels[(m["label"] or m["first"]).casefold()]
        found[key].add(m["date"] or m["value"])
    for key in ("adult", "child"):
        labels = _alternatives(_FIELDS[key])
        for m in re.finditer(rf"(?<!\w)(?:{labels})(?:은|는)?\s*[:=]?\s*(\d{{1,2}})(?!\d)|(?<!\w)(\d{{1,2}})\s*(?:{labels})\b", text, re.I):
            found[key].add(m[1] or m[2])
    for pattern in (r"(?<!\w)([\w.-]+)에서\s*([\w.-]+(?:\s+[\w.-]+)?)\s*까지",
                    r"(?<!\w)([\w.-]+)\s*(?:→|->)\s*([\w.-]+)"):
        for m in re.finditer(pattern, text):
            found["origin"].add(m[1])
            found["destination"].add(m[2])
    for key in ("origin", "destination"):
        for m in re.finditer(rf"(?<!\w)(?:{_alternatives(_FIELDS[key])})(?:는|은)?(?:\s*[:=]\s*|\s+)([^\W\d_][\w.-]*)", text, re.I):
            found[key].add(m[1])
    # Explicit label/value pairs work across domains. Only typed numeric/date
    # controls can bind an unfamiliar label (never an arbitrary text field).
    known = {alias.casefold() for aliases in _FIELDS.values() for alias in aliases}
    for m in re.finditer(rf"(?<!\w)([^\W\d_]\w{{0,30}})\s*[:=]\s*({_DATE}|\d{{1,6}})(?=$|[\s,;·])", text):
        label, value = m[1].casefold(), m[2]
        if label not in known:
            kind = "number" if value.isdecimal() else "date"
            found[kind + ":" + label].add(value)
    return {key: next(iter(values)) for key, values in found.items() if len(values) == 1}


def _is_date(key):
    return key in ("depart", "return") or key.startswith("date:")


def _field_labels(key):
    return _FIELDS[key] if key in _FIELDS else (key.split(":", 1)[1],)


def _requested_date(value):
    if value.endswith("요일"):
        stay = requested_stay(value)
        return _date_parts(stay.start.isoformat()) if stay else None
    return _date_parts(value)


def _same_date(a, b):
    return a[1:] == b[1:] and (not a[0] or not b[0] or a[0] == b[0])


def _field_agrees(key, wanted, item, fields):
    actual = item["value"]
    if _is_date(key):
        # Native date inputs expose ISO. Slash-separated text can be D/M or M/D.
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}|(?:\d{4}년\s*)?\d{1,2}월\s*\d{1,2}일", actual):
            return None
        a, b = _requested_date(wanted), _date_parts(actual)
        if wanted.endswith("요일") and wanted[:-2] in WEEKDAYS_KO:
            return date(*b).weekday() == WEEKDAYS_KO.index(wanted[:-2]) if b and b[0] else None
        return _same_date(a, b) if a and b else None
    if key in ("adult", "child") or key.startswith("number:"):
        number = re.fullmatch(r"(\d{1,6})\s*(?:명|인|people|persons?)?", actual, re.I)
        return int(number[1]) == int(wanted) if number else None
    if _norm(wanted) == _norm(actual):
        return True
    if re.fullmatch("[A-Za-z]{3}", actual) or re.fullmatch("[A-Za-z]{3}", wanted):
        return None  # City/airport membership isn't established by distinct codes.
    other = fields.get("destination" if key == "origin" else "origin")
    return False if other and _norm(other) == _norm(actual) else None


def _axis_requests(text, fields):
    wanted = {}
    for axis, (_, values) in _AXES.items():
        hits = [v for v in values if any(_mention(text, a) for a in _forms(v))]
        if not hits:
            hits = [v for v in values if v in _OPTION_FIELDS and all(k in fields for k in _OPTION_FIELDS[v])]
        if len(hits) == 1:
            wanted[axis] = hits[0]
    return wanted


def _named_choice(text, label, option):
    return any(re.search(r"(?<!\w)" + re.escape(label) + r"(?:은|는)?\s*[:=]?\s+"
                         + re.escape(alias) + r"(?=$|\W|으로|로|을|를)", text, re.I)
               for alias in _forms(option))


def _effective_axes(state):
    wants = _axis_requests(state.text, state.fields)
    wants.update(state.overrides)
    return {key: value for key, value in wants.items() if value}


def _assess(state, snapshot):
    text, fields = state.text, state.fields
    wants = _effective_axes(state)
    requirements = {**fields, **wants}
    readings = defaultdict(list)
    for group in snapshot["groups"]:
        options, label = group["options"], group["label"]
        names = [_forms(o["name"])[0] for o in options]
        for axis, (labels, values) in _AXES.items():
            if axis not in wants or wants[axis] not in names or not set(names) <= set(values):
                continue
            if label and _norm(label) not in {_norm(v) for v in labels}:
                continue
            if not group["exclusive"] or len(set(names)) != len(options) or len(options) < 2:
                continue
            selected = [o["name"] for o in options if o["on"] is True]
            on = options[names.index(wants[axis])]["on"]
            actual = selected[0] if len(selected) == 1 and all(o["on"] is not None for o in options) else None
            readings[axis].append((on if actual else None, actual, group["kind"]))
        # Beyond the bilingual vocabulary, require the actual field name too.
        if (label and _mention(text, label) and group["exclusive"]
                and not any(_norm(label) == _norm(alias) for aliases in _FIELDS.values() for alias in aliases)
                and label not in fields and label not in wants):
            hits = [o for o in options if _named_choice(text, label, o["name"])]
            active = [o for o in options if o["on"] is True]
            if (len(hits) == len(active) == 1 and len(set(names)) == len(options) and len(options) >= 2
                    and all(o["on"] is not None for o in options)):
                requirements[label] = hits[0]["name"]
                readings[label].append((hits[0]["on"], active[0]["name"], label))
        if group["kind"] in {"체크", "토글"} and len(options) == 1:
            opt = options[0]
            if _mention(text, opt["name"]) and (not label or _mention(text, label)):
                requirements[opt["name"]] = opt["name"]
                readings[opt["name"]].append((opt["on"], "선택 안 됨", group["kind"]))
    for item in snapshot["fields"]:
        key = item["key"]
        readings[key].append((_field_agrees(key, fields[key], item, fields), item["value"], item["label"]))
    facts, matched = [], set()
    for key, wanted in requirements.items():
        if len(readings[key]) != 1:
            continue
        agrees, actual, control = readings[key][0]
        if agrees is True:
            matched.add(key)
        elif agrees is False:
            facts.append({"wanted": wanted, "actual": actual, "control": control,
                          **({"field": key} if key in fields else {})})
    status = "conflict" if facts else "match" if requirements and matched == requirements.keys() else "unknown"
    return facts, status


@dataclass
class State:
    text: str = ""
    fields: dict = field(default_factory=dict)
    overrides: dict = field(default_factory=dict)
    told: str = ""
    pending: dict | None = None
    probe: object = None
    attempted: bool = False

    def request_digest(self):
        return hashlib.sha256(self.text.encode()).hexdigest()

    def for_worker(self):
        # A timed-out worker may still finish. Publish observations only when
        # its foreground caller accepts this operation's result.
        return replace(self, pending=None, probe=None, attempted=False)

    def accept(self, worker):
        self.told = worker.told
        self.attempted |= worker.attempted
        if worker.pending is not None:
            self.pending = worker.pending


current = ContextVar("form_selection", default=None)


def scope(state):
    stack = ExitStack()
    stack.callback(current.reset, current.set(state))
    return stack


def configure(contract, told=""):
    state = current.get()
    if state is not None:
        text = "\n".join(c.quote for c in contract.clauses) if contract else ""
        state.text = "\n".join(part for part in re.split(r"[\n;。]|(?<!\d)[,.](?!\d)", text)
                               if not _AMBIGUOUS.search(part))
        state.fields = _field_requests(state.text)
        state.overrides = {}
        state.told = told


def steer(note):
    """Apply a person's changes to the named fields only."""
    state = current.get()
    if state is None or not state.text:
        return
    for clause in re.split(r"[\n;。]|(?<!\d)[,.](?!\d)", note):
        replacement = re.split(r"대신|말고", clause, maxsplit=1)[-1]
        positive = replacement.strip() if not _AMBIGUOUS.search(replacement) else ""
        changed = False
        for axis, (labels, values) in _AXES.items():
            aliases = [word for value in values for word in _forms(value)]
            if not any(_mention(clause, word) for word in (*aliases, *labels)):
                continue
            # Remove the superseded option, including a previously inferred
            # one. Keep dates and the other axes available for independent checks.
            state.text = re.sub(_alternatives(aliases), " ", state.text, flags=re.I)
            state.overrides[axis] = _axis_requests(positive, {}).get(axis)
            changed = True
        updates = _field_requests(positive)
        for key in set(state.fields) | set(updates):
            if key in updates:
                state.fields[key] = updates[key]
                changed = True
            elif any(_mention(clause, word) for word in _field_labels(key)):
                state.fields.pop(key, None)
                changed = True
        if changed:
            state.text += "\n" + positive


def describe(facts):
    return " · ".join(f"요청은 {f['wanted']}, 화면 선택은 '{f['actual']}'({f['control']})" for f in facts)


@dataclass
class Submission:
    facts: list
    hold: bool
    sent: bool = False

    def warning(self):
        return {"selection_conflicts": self.facts,
                "instruction": describe(self.facts) + ". 조건을 맞추고 다시 누르세요. 같은 상태로 다시 누르면 진행합니다."}


_ADVANCE = re.compile(r"검색|조회|찾기|보기$|search|find|look ?up|show results", re.I)


def _target(stack, target, point, active):
    if point is None and not active:
        element = target.element_handle(timeout=1000)
        stack.callback(element.dispose)
        return element
    frame = target.main_frame
    while frame:
        element = frame.evaluate_handle(
            "p => p ? document.elementFromPoint(...p) : document.activeElement", point).as_element()
        if element is None:
            break
        stack.callback(element.dispose)
        child = element.content_frame()
        if child is None:
            return element
        if point is not None:
            point = element.evaluate("""(e,p)=>{
              for(let ancestor=e;ancestor;ancestor=ancestor.parentElement) {
                const css=getComputedStyle(ancestor);
                if(css.transform!=='none' || css.rotate!=='none' || css.scale!=='none') return null;
              }
              const r=e.getBoundingClientRect();
              if(Math.abs(r.width-e.offsetWidth)>1 || Math.abs(r.height-e.offsetHeight)>1) return null;
              return [p[0]-r.left-e.clientLeft,p[1]-r.top-e.clientTop];
            }""", point)
            if point is None:
                break
        frame = child


# Observe a trusted submit from precisely this control. Page scripts may cancel
# it and produce results in place, or reject it without rendering any results.
_ARM = r"""(v, binding)=>{
  const {form,button}=v, doc=form.ownerDocument;
  const resultName=e=>[e.getAttribute('aria-label'),
    ...(e.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>doc.getElementById(id)?.textContent)]
    .filter(Boolean).join(' ');
  const panels=()=>{
    const ids=[button,form].flatMap(e=>(e.getAttribute('aria-controls')||'').split(/\s+/)).filter(Boolean);
    return Array.from(doc.querySelectorAll('output,[role=region],[role=status],section,[aria-label],[aria-labelledby]'))
      .filter(e=>(ids.includes(e.id) || e.form===form) && /^(?:(?:검색|조회)\s*)?결과$|^(?:search\s+)?results?$/i.test(resultName(e).trim()) &&
        e.getClientRects().length && getComputedStyle(e).visibility==='visible')
      .filter(e=>!e.closest('[aria-busy=true],[role=alert]'))
      .map(e=>e.innerText.trim()).filter(t=>t &&
        !/검색\s*중|조회\s*중|로딩|불러오는\s*중|오류|실패|다시\s*시도|\b(?:loading|searching|pending|error|failed|retry)\b/i.test(t));
  };
  let previous, same;
  const onSubmit=e=>{
    if(e.isTrusted && e.target===form && e.submitter===button) {
      // The click handler may change a choice before the native submit event.
      same=JSON.stringify(v.sample)===JSON.stringify(v.atSubmit());
      previous=panels();
      if(binding && typeof globalThis[binding]==='function') globalThis[binding](same ? 'observed' : 'unknown');
    }
  };
  doc.addEventListener('submit',onSubmit,true);
  v.results=()=>{
    if(previous===undefined) return "not_submitted";
    if(!panels().some(t=>!previous.includes(t))) return "unresolved";
    return same ? "observed" : "unknown";
  };
  v.close=()=>doc.removeEventListener('submit',onSubmit,true);
}"""


def _native_navigation(stack, frame, destination):
    # For a new document the submit listener vanishes. Chromium supplies an
    # independent navigation reason and frame id; ordinary links or redirects
    # alone cannot establish a form submission.
    if not destination:
        return None
    session = frame.page.context.new_cdp_session(frame.page)
    stack.callback(session.detach)
    contexts = []
    session.on("Runtime.executionContextCreated", lambda e: contexts.append(e["context"]))
    session.send("Runtime.enable")
    session.send("Page.enable")
    tree = session.send("Page.getFrameTree")["frameTree"]
    def ids(node):
        if node["frame"]["url"] == frame.url:
            yield node["frame"]["id"]
        for child in node.get("childFrames", []):
            yield from ids(child)
    matches = list(ids(tree))
    if len(matches) != 1:
        return None
    contexts = [c for c in contexts if c.get("auxData", {}).get("isDefault")
                and c["auxData"].get("frameId") == matches[0]]
    if len(contexts) != 1:
        return None
    binding = "__form_submit_" + uuid4().hex
    trusted = []
    session.on("Runtime.bindingCalled", lambda e: trusted.append(e["payload"]) if e["name"] == binding else None)
    session.send("Runtime.addBinding", {"name": binding, "executionContextId": contexts[0]["id"]})
    stack.callback(frame.evaluate, "key=>delete globalThis[key]", binding)
    stack.callback(session.send, "Runtime.removeBinding", {"name": binding})
    events = []
    session.on("Page.frameRequestedNavigation", lambda e: events.append(e)
               if e["frameId"] == matches[0] else None)
    origin = frame.evaluate("performance.timeOrigin")
    def confirmed():
        if len(trusted) != 1 or len(events) != 1:
            return None
        target = urlsplit(events[0].get("url", ""))
        expected = urlsplit(destination["action"])
        if (events[0].get("reason") != destination["reason"]
                or (target.scheme, target.netloc, target.path) != (expected.scheme, expected.netloc, expected.path)):
            return None
        return (frame.evaluate(r"""old=>performance.timeOrigin!==old &&
                  [...document.querySelectorAll('h1,h2,[role=heading]')].some(e=>e.getClientRects().length &&
                     getComputedStyle(e).visibility==='visible' && /^(?:(?:검색|조회)\s*결과|search\s+results)(?:\s*\(\d+\))?$/i.test(e.innerText.trim()))""", origin) and trusted[0])
    return binding, confirmed


def before(target, *, key="click", name="", point=None, active=False, search=False):
    state = current.get()
    if not state or not state.text:
        return None
    relevant = bool(state.fields or _effective_axes(state))
    stack = ExitStack()
    try:
        element = _target(stack, target, point, active)
        args = {"key": key, "fields": {k: _field_labels(k) for k in state.fields}}
        snapshot = element.evaluate_handle(_SNAPSHOT, args)
        stack.callback(snapshot.dispose)
        sample = snapshot.evaluate("v=>v?.sample || null")
        if not sample:
            state.attempted |= relevant and bool(search or key == "enter" or _ADVANCE.search(name))
            return None
        facts, status = _assess(state, sample)
        signature = hashlib.sha256(repr((sample["scope"], sorted(tuple(sorted(f.items())) for f in facts))).encode()).hexdigest() if facts else ""
        submission = Submission(facts, bool(facts) and state.told != signature)
        state.told = signature
        if sample["next"] and relevant:
            # Advancing a form cannot certify the selection as a search result.
            state.pending = {"selection_stage": True}
        if not sample["next"]:
            state.attempted |= relevant or bool(facts) or status == "match"
            if not submission.hold and state.attempted:
                binding = navigation = None
                with suppress(Exception):
                    binding, navigation = _native_navigation(stack, element.owner_frame(), sample["destination"]) or (None, None)
                snapshot.evaluate(_ARM, binding)
                stack.callback(snapshot.evaluate, "v=>v.close()")
                state.probe = (submission, status, snapshot, navigation, stack.pop_all())
        return submission
    except Exception:
        state.attempted |= relevant and bool(search or key == "enter" or _ADVANCE.search(name))
        return None
    finally:
        with suppress(Exception):
            stack.close()


def submitted(submission):
    if submission is not None:
        submission.sent = True


def finish(state):
    if state is None or state.probe is None:
        return
    submission, status, snapshot, navigation, stack = state.probe
    state.probe = None
    try:
        if submission.sent:
            outcome = "unresolved"  # The old execution context may have navigated away.
            with suppress(Exception):
                outcome = snapshot.evaluate("v=>v.results()")
            if outcome == "unresolved" and navigation:
                with suppress(Exception):
                    outcome = navigation() or outcome
            if outcome in ("observed", "unknown"):
                observed = outcome == "observed"
                state.pending = {
                    "submitted_conditions": submission.facts if observed else [],
                    "selection_status": status if observed else "unknown",
                    "selection_request": state.request_digest(),
                }
            elif outcome == "unresolved":
                # Preserve the previous receipt, but don't use it to grade a
                # claim that might refer to this newer, unresolved submission.
                state.pending = {"selection_unresolved": True}
    finally:
        with suppress(Exception):
            stack.close()


def record(step):
    state = current.get()
    if state is not None:
        if state.attempted:
            step["selection_attempt"] = True
            state.attempted = False
        if state.pending is not None:
            step.update(state.pending)
            state.pending = None


def can_verify(steps):
    for step in reversed(steps):
        if step.get("selection_attempt"):
            return step.get("selection_status") == "match" and step.get("selection_request") == current.get().request_digest()
    return not any(step.get("selection_stage") for step in steps)


def contradicted(answer, steps):
    receipt = next((s for s in reversed(steps) if "selection_status" in s or s.get("selection_unresolved")), {})
    facts = receipt.get("submitted_conditions", [])
    if not facts:
        return []
    claims = []
    for sentence in re.split(r"(?<=[!?。])|[\n;,]|(?<!\d)\.(?!\d)|(?:했|됐)고\s+", without_excluded_parts(answer)):
        if _UNCERTAIN.search(sentence) or re.search(r"메뉴|위치|버튼|입력칸|설정|탭|\b(?:menu|button|tab|setting)\b", sentence, re.I):
            continue
        if not _POSITIVE.search(sentence) or not _RESULT_CLAIM.search(sentence):
            continue
        stated = _field_requests(sentence)
        for fact in facts:
            key = fact.get("field")
            state = current.get()
            if key and state.fields.get(key) != fact["wanted"]:
                continue
            if not key and not any(_mention(state.text, v) for v in _forms(fact["wanted"])) and fact["wanted"] not in _effective_axes(state).values():
                continue
            if not key:
                if any(_mention(sentence, v) for v in _forms(fact["actual"])):
                    continue  # Reporting the contrary selection is not confirmation of the request.
                aliases = _forms(fact["wanted"])
                implied = _OPTION_FIELDS.get(aliases[0])
                claimed = any(_mention(sentence, v) for v in aliases) or bool(implied and all(k in stated for k in implied))
            else:
                value = stated.get(key)
                if _is_date(key):
                    a, b = _requested_date(value or ""), _requested_date(fact["wanted"])
                    claimed = bool(a and b and _same_date(a, b))
                else:
                    claimed = bool(value) and _norm(value) == _norm(fact["wanted"])
            if claimed and fact not in claims:
                claims.append(fact)
    return claims


# Read only the submitting control's form. No document text, hidden fields,
# credentials or arbitrary text box values are exported.
_SNAPSHOT = r"""function snapshot(node, a) {
  if (!node || !node.closest) return null;
  const el = node.closest('button,input,select,textarea,a,[role=button],[role=link]') || node;
  const root = el.getRootNode();
  const name = e => {
    const ids = (e.getAttribute('aria-labelledby') || '').trim().split(/\s+/);
    const by = ids.map(id => root.getElementById?.(id)?.textContent || '').join(' ').trim();
    const labels = Array.from(e.labels || [], l => l.innerText).join(' ');
    return (by || e.getAttribute('aria-label') || labels.trim() ||
      (e.tagName === 'SELECT' ? '' : e.tagName === 'INPUT' ? (['button','submit'].includes(e.type) ? e.value : e.placeholder) : e.innerText) ||
      e.getAttribute('title') || '').trim().replace(/\s+/g, ' ');
  };
  const visible = e => e.getClientRects().length > 0 && !e.closest('[inert],[hidden],[aria-hidden=true]') &&
    getComputedStyle(e).visibility === 'visible';
  const form = el.form || el.closest('form');
  if (!form || form.tagName !== 'FORM') return null;
  let button = el;
  if (a.key === 'enter' && el.tagName === 'INPUT' && !['submit','image','button'].includes(el.type)) {
    if (!['date','text','search','number'].includes(el.type) || el.readOnly ||
        el.getAttribute('aria-expanded') === 'true' || el.getAttribute('aria-activedescendant')) return null;
    button = Array.from(form.elements).find(e => e.type === 'submit' || e.type === 'image');
  }
  if (!button || button.form !== form || button.matches(':disabled,[aria-disabled=true]')) return null;
  const title = name(button);
  const next = /^(?:다음(?:\s*단계)?|계속|next(?: step)?|continue)$/i.test(title);
  const native = ['submit','image'].includes(button.type);
  const lookup = /(?:검색|조회|찾기)(?:하기)?$|^(?:search|find|look\s?up)(?:\s+.{1,30})?$/i.test(title);
  const view = /(?:^|\s)보기$|^show results$/i.test(title);
  const searchForm = form.getAttribute('role') === 'search' || [...form.elements].some(e=>e.type==='search');
  const isSearch = lookup || (native && view && (searchForm || button.hasAttribute('aria-controls')));
  if (!(next || isSearch) || !(native || next || button.hasAttribute('aria-controls')) ||
      button.matches('[aria-pressed],[aria-selected],[aria-checked]')) return null;
  if (/다음\s*(?:달|날)|prev|month|결제|예약하기|구매|pay|purchase/i.test(title)) return null;
  const region = 'aside,article,section,header,nav,footer,dialog,div[aria-label]:not([role]),div[aria-labelledby]:not([role]),[role=tabpanel],[role=dialog],[role=navigation],[role=complementary],[role=region],[role=search],[role=form]';
  const buttonArea = button.closest(region) || form.closest(region);
  const belongs = e => (e.form ? e.form === form : e.closest('form') === form) &&
      e.closest(region) === buttonArea;
  const area = form;
  const controls = 'input,select,[role=tab],[role=radio],[aria-selected],[aria-pressed],[aria-checked],[role=option],[role=spinbutton]';
  const elements = [...new Set([...area.querySelectorAll(controls), ...Array.from(form?.elements || []).filter(e => e.matches(controls))])];
  if (elements.length > 400) return null;
  const groups = [], fields = [], owners = new Map();
  const aliases = Object.entries(a.fields);
  const normal = s => s.toLowerCase().replace(/\s+/g,'');
  function choice(owner, kind, id, text, on) {
    if (!owner || !text || text.length > 60) return;
    if (!owners.has(owner)) owners.set(owner, new Map());
    const group = owners.get(owner);
    if (!group.has(id)) {
      const fieldset=e => e?.closest('fieldset')?.querySelector(':scope > legend')?.textContent?.trim();
      const label = owner.matches?.('select') ? name(owner) :
        owner.getAttribute?.('aria-label') || (owner.hasAttribute?.('aria-labelledby') ? name(owner) : '') ||
        fieldset(owner) || '';
      group.set(id, {kind,label:owner===form ? '' : label,exclusive:['선택 목록','라디오','탭','선택지'].includes(kind) ||
        (kind==='토글' && owner.matches?.('[role=group]')),options:[]});
      groups.push(group.get(id));
    }
    group.get(id).options.push({name:text,on});
  }
  for (const e of elements) {
    if (!belongs(e) || !(visible(e) || (e.type === 'radio' && [...e.labels || []].some(visible)))) continue;
    const role = e.getAttribute('role') || (e.hasAttribute('aria-selected') &&
      (e.closest('[role=tablist]') ? 'tab' : e.closest('[role=listbox]') ? 'option' : ''));
    const state = attr => e.getAttribute(attr) === 'true' ? true : e.getAttribute(attr) === 'false' ? false : null;
    if (role === 'tab' || role === 'option') {
      const owner = e.closest(role === 'tab' ? '[role=tablist]' : '[role=listbox]');
      if (owner?.getAttribute('aria-multiselectable') !== 'true')
        choice(owner, role === 'tab' ? '탭' : '선택지', role, name(e), state('aria-selected'));
    } else if (e.type === 'radio' && e.name) {
      choice(e.closest('fieldset,[role=radiogroup]') || form, '라디오', 'radio:' + e.name, name(e), e.checked);
    } else if (role === 'checkbox' || e.type === 'checkbox') {
      choice(e, '체크', 'check', name(e), e.type === 'checkbox' ? e.checked : state('aria-checked'));
    } else if (role === 'radio' || e.hasAttribute('aria-pressed') || e.hasAttribute('aria-checked')) {
      const owner = e.closest('[role=radiogroup],[role=group],fieldset,[role=toolbar]') || e.parentElement;
      const attr = e.hasAttribute('aria-checked') ? 'aria-checked' : 'aria-pressed';
      choice(owner, role === 'radio' ? '라디오' : '토글', attr, name(e), state(attr));
    } else if (e.tagName === 'SELECT' && !e.multiple) {
      for (const o of e.options) choice(e, '선택 목록', 'select', o.label.trim(), o.selected);
    }
    if (!aliases.length || !(e.matches('input,select,[role=spinbutton]')) ||
        (e.tagName === 'INPUT' && !['text','search','date','number'].includes(e.type)) ||
        e.multiple || e.autocomplete?.match(/password|cc-|one-time-code/)) continue;
    const byId=(e.getAttribute('aria-labelledby') || '').trim().split(/\s+/)
      .map(id=>root.getElementById?.(id)?.textContent || '').join(' ').trim();
    const label = byId || e.getAttribute('aria-label') ||
      Array.from(e.labels || [], l=>l.innerText).join(' ').trim() || e.name || '';
    let entries = aliases.filter(([,labels]) => labels.some(alias => normal(alias) === normal(label)));
    // "출발" can name either a city box or a date. A typed date distinguishes them.
    if (entries.length > 1 && e.type === 'date') entries = entries.filter(([key]) => key === 'depart' || key === 'return');
    if (entries.length > 1 && e.type === 'text' && !/\d/.test(e.value)) entries = entries.filter(([key]) => key === 'origin' || key === 'destination');
    if (entries.length !== 1) continue;
    const key = entries[0][0];
    if (key.startsWith('date:') && e.type !== 'date') continue;
    if (key.startsWith('number:') && e.type !== 'number' && role !== 'spinbutton') continue;
    const value = (e.selectedOptions?.[0]?.label || e.getAttribute('aria-valuenow') || e.value || '').trim();
    if (value.length > 64) continue;
    fields.push({key,label,value});
  }
  const identity = f => f.id ? 'id:'+f.id : JSON.stringify([f.getAttribute('name'), f.action, f.method,
    [...new Set(Array.from(f.elements,e=>e.name || e.id || e.getAttribute('aria-label') || '').filter(Boolean))].sort()]);
  const scope = identity(form);
  if (Array.from(form.ownerDocument.forms).filter(f=>identity(f)===scope).length!==1) return null;
  const action=button.hasAttribute('formaction') ? button.formAction : form.action;
  const method=button.hasAttribute('formmethod') ? button.formMethod : form.method;
  const reason={get:'formSubmissionGet',post:'formSubmissionPost'}[method];
  const destination = native && reason ? {action,reason} : null;
  return {sample:{scope:location.origin+location.pathname+' '+scope,groups,fields,next,destination},
    form,button,atSubmit:()=>snapshot(button,a)?.sample};
}"""
