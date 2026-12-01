"""같은 카드에서 읽은 가격의 소유자, 기간, 표시 역할을 함께 보존한다."""

from __future__ import annotations

import re
from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit

from .answer_gate import table_cells
from .dates import _parse_date_value

# 카드 경계를 넘어서 옆 가격의 이름·기간을 빌리지 않는다.
PRICE_CARDS = r"""() => {
  const owners = 'article,li,[role=listitem],[itemtype$="/Product"],[itemtype$="/Offer"]';
  const heading = 'h1,h2,h3,h4,h5,h6,[role=heading],[itemprop=name]';
  const money = /(?:[₩$€£]\s*\d[\d,.]*|\d[\d,.]*\s*(?:원|KRW|USD|EUR|GBP)(?![A-Za-z]))/gi;
  const visible = el => !el.closest('[hidden],[aria-hidden=true]') &&
    el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  const empty = {url:location.href, cards:[]};
  if (!document.body || !money.test(document.body.textContent)) return empty;
  money.lastIndex = 0;
  const cards = [];
  let walked = 0, size = 0;
  const candidates = new Set(document.querySelectorAll(owners));
  // 의미 태그가 없는 카드도 같은 부모의 반복 항목 안에서만 경계를 정한다.
  const named = heading + ',a[href][aria-label],a[href][aria-labelledby]';
  const linksOnPage = document.querySelectorAll('a[href]');
  if (linksOnPage.length > 2000 || candidates.size > 2000) return empty;
  for (const link of linksOnPage) {
    if (link.closest(owners)) continue;
    for (let p = link; p && p !== document.body; p = p.parentElement) {
      const neighbor = p.nextElementSibling || p.previousElementSibling;
      if (neighbor?.tagName === p.tagName && neighbor.querySelector('a[href]') &&
          p.querySelector(named) && neighbor.querySelector(named)) {
        candidates.add(p);
        break;
      }
    }
  }
  for (const box of candidates) {
    if (!visible(box) || box.querySelector(owners)) continue;
    const names = [...box.querySelectorAll(heading)].filter(visible);
    const urls = [...new Set([...box.querySelectorAll('a[href]')].filter(visible)
      .map(a => a.href).filter(h => /^https?:\/\//.test(h)))];
    const links = [...box.querySelectorAll('a[href][aria-label],a[href][aria-labelledby]')].filter(visible);
    let name = names.length === 1 ? names[0].innerText.trim() : '';
    if (!names.length && links.length === 1) {
      const a = links[0];
      const labels = (a.getAttribute('aria-labelledby') || '').trim().split(/\s+/)
        .map(id => document.getElementById(id)).filter(e => e && box.contains(e) && visible(e));
      name = (a.getAttribute('aria-label') || labels.map(e => e.innerText).join(' ')).trim();
    }
    if (!name || name.length > 200 || urls.length > 1) continue;
    const quotes = [];
    const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let node; (node = walk.nextNode());) {
      if (++walked > 15000) return empty;
      const el = node.parentElement;
      if (!el || !visible(el) || el.closest('script,style')) continue;
      for (const hit of node.data.matchAll(money)) {
        let label = '', struck = !!el.closest('del,s');
        // 취소선은 자손의 계산 스타일에서 사라져도 조상에서 계속 그려진다.
        for (let p = el; p; p = p.parentElement) {
          const line = p.getAttribute('aria-label') || p.innerText || '';
          if (line.length <= 140 && (line.match(money) || []).length === 1 &&
              line.includes(hit[0]) && !label.includes(line)) label += ' ' + line;
          // 같은 가격 묶음의 취소선과 현재가에 공통으로 붙은 기간·총액 표제만 물려준다.
          const amounts = line.length <= 140 ? line.match(money) : null;
          if (amounts?.length === 2 && p.querySelector('del,s') && p.children.length <= 5) {
            const basis = [...p.children].filter(child => visible(child) && !child.children.length &&
              /^\s*(?:\d+\s*박\s*(?:총액|총\s*요금)|total\s+for\s+\d+\s+nights?)\s*$/i.test(child.innerText));
            if (basis.length === 1 && !/(?:박\s*당|\/\s*night|per\s+night|별도|제외|exclud)/i.test(line))
              label += ' ' + basis[0].innerText;
          }
          if (getComputedStyle(p).textDecorationLine.includes('line-through')) struck = true;
          if (p === box) break;
        }
        quotes.push({amount:hit[0], label:label.trim().slice(0,350), struck});
        if (quotes.length > 32) break;
      }
      if (quotes.length > 32) break;
    }
    size += quotes.reduce((n,q) => n + q.amount.length + q.label.length + 32, 0);
    if (size > 32000) return empty;
    if (quotes.length && quotes.length <= 32) cards.push({name,
      href:urls[0] || '', quotes});
    if (cards.length > 100) return empty;
  }
  return {url:location.href, cards};
}"""

_NIGHTS = re.compile(r"(\d+)\s*(?:박|nights?)", re.I)
_TOTAL = re.compile(r"총액|합계|총\s*(?:요금|금액|가격)|\btotal\b|for\s+\d+\s+nights?", re.I)
_ORIGINAL = re.compile(r"할인\s*전|정가|원래\s*(?:요금|가격)|\boriginal\b", re.I)
_UNIT = re.compile(r"박\s*당|1\s*박\s*(?:요금|가격)|per\s+night|/\s*night", re.I)
_CURRENCY = re.compile(r"₩|(?<![가-힣])원(?![가-힣])|KRW|\$|USD|€|EUR|£|GBP", re.I)


def _currency(text):
    match = _CURRENCY.search(text)
    if match:
        return {"₩": "KRW", "원": "KRW", "$": "USD", "€": "EUR", "£": "GBP"}.get(match[0], match[0].upper())
    return ""


def _url_key(value):
    try:
        u = urlsplit(value)
        return (u.scheme.lower(), u.netloc.lower(), u.path.rstrip("/"), u.query)
    except ValueError:
        return None


_STAY = re.compile(
    r"(?:(\d{4})\s*(?:년|[-./])\s*)?(\d{1,2})\s*(?:월|[-./])\s*(\d{1,2})일?"
    r"\s*(?:~|～|–|부터|에서|-)\s*(?:(\d{4})\s*(?:년|[-./])\s*)?"
    r"(?:(\d{1,2})\s*(?:월|[-./])\s*)?(\d{1,2})(?:일|(?!\d))"
)


def _stay_matches(stay, card):
    if not stay:
        return True
    year, month, day, end_year, end_month, end_day = stay.groups()
    expected = [(int(month), int(day)), (int(end_month or month), int(end_day))]
    years = [year, end_year or (year if expected[1] >= expected[0] else "")]
    seen = False
    for address in (card.get("source_url", ""), card.get("href", "")):
        try:
            query = parse_qsl(urlsplit(address).query)
        except ValueError:
            return False
        bounds = {}
        for key, value in query:
            key = re.sub(r"[_-]", "", key.lower())
            if key not in {"checkin", "checkout", "arrival", "departure", "startdate", "enddate"}:
                continue
            date = _parse_date_value(value)
            role = "start" if key in {"checkin", "arrival", "startdate"} else "end"
            if not date or role in bounds:
                return False
            bounds[role] = date[0]
        if bounds:
            if set(bounds) != {"start", "end"}:
                return False
            dates = [bounds["start"], bounds["end"]]
            if [(date.month, date.day) for date in dates] != expected or dates[1] <= dates[0]:
                return False
            if any(wanted and int(wanted) != actual.year for wanted, actual in zip(years, dates)):
                return False
            seen = True
    return seen


def price_sources(steps):
    pages = {}
    for step in steps:
        if step.get("ok") and step.get("tool") in {"browser_read", "browser_extract"}:
            evidence = step.get("evidence") or {}
            snapshot = evidence.get("price_snapshot")
            if isinstance(snapshot, dict) and snapshot.get("url") == evidence.get("url"):
                # 같은 목록을 다시 읽으면 사라진 가격과 기간도 함께 만료시킨다.
                pages[snapshot["url"]] = [
                    {**card, "source_url": snapshot["url"],
                     "evidence_id": (step.get("evidence_record") or {}).get("evidence_id")}
                    for card in snapshot.get("cards", [])]
            elif evidence.get("action") in {"extracted", "read"}:
                pages.pop(evidence.get("url"), None)
    return [card for cards in pages.values() for card in cards]


_CURRENT = re.compile(r"판매가|현재가|할인가|할인된\s*가격|sale price|current price", re.I)


def _role_matches(quote, *, original, total, unit, current, nights, currency):
    label = quote["label"]
    if original != bool(quote["struck"] or _ORIGINAL.search(label)):
        return False
    if total and (not _TOTAL.search(label) or _UNIT.search(label) or
                  re.search(r"별도|제외|before (?:tax|fees)|exclud", label, re.I)):
        return False
    if unit and not _UNIT.search(label):
        return False
    if current and not unit and _UNIT.search(label):
        return False
    if current and not total and not _CURRENT.search(label):
        return False
    return (not nights or set(_NIGHTS.findall(label)) == nights) and (
        not currency or _currency(quote["amount"]) == currency)


def _money_key(value, unit=""):
    # 본문에 우연히 같은 숫자가 든 경우나 다른 통화는 반증이 아니다.
    text = str(value).strip()
    match = re.fullmatch(r"([₩$€£]|KRW|USD|EUR|GBP)?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(원|KRW|USD|EUR|GBP)?", text, re.I)
    if not match or (match[1] and match[3]):
        return None
    currency = _currency(match[1] or match[3] or "") or unit
    if not currency:
        return None
    return currency, Decimal(match[2].replace(",", ""))


def _contradiction(quote, *, original, total, unit, current, nights, has_original):
    label = quote["label"]
    old = quote["struck"] or _ORIGINAL.search(label)
    if old and not original:
        return "할인 전 가격"
    if not unit and (total or current) and _UNIT.search(label):
        return "박당 가격"
    period = set(_NIGHTS.findall(label))
    if total and period and nights and period.isdisjoint(nights):
        return "다른 숙박 기간"
    if original and not old and has_original and (_CURRENT.search(label) or _TOTAL.search(label)):
        return "현재 가격"
    return ""


def has_quantity_column(headers):
    return any(re.search(r"수량|개수|갯수|\b(?:qty|quantity|quantities)\b", str(h), re.I) for h in headers)


def aggregate_price(header):
    label = str(header)
    if re.search(r"합계|소계|예산|subtotal|grand\s+total", label, re.I):
        return True
    if not _TOTAL.search(label):
        return False
    # 기간은 요청 전체가 아닌 이 열의 단위여야 한다. 다른 비용도 합산한 열은 제외한다.
    basis = re.sub(r"할인\s*전|할인\s*후|현재|정상|원래|정가|숙박|객실|세금\s*포함|\((?:원|KRW|USD|₩)\)", "", label, flags=re.I)
    return not re.fullmatch(r"\s*(?:\d+\s*박\s*총\s*(?:액|요금|금액|가격)|total\s+for\s+\d+\s+nights?)\s*", basis, re.I)


_PRICE = re.compile(r"(?:[₩$€£]|KRW|USD|EUR|GBP)\s*\d[\d,]*(?:\.\d+)?|"
                    r"\d[\d,]*(?:\.\d+)?\s*(?:원|KRW|USD|EUR|GBP)", re.I)


def _price_label(value):
    value = re.sub(r"(최저가|금액|가격)(?:은|는|이|가)\s*$", r"\1", value)
    value = re.sub(r"\bmember(?:ship)?\b", "회원", value.casefold())
    return re.sub(r"\bprice\b|가격|금액|[\W_]", "", value)


def _claims(answer):
    headers = []
    for line in answer.splitlines():
        if "|" in line:
            cells = [cell.strip().strip("*") for cell in table_cells(line)]
            if not _PRICE.search(line):
                if any(re.search(r"\w", cell) for cell in cells):
                    headers = cells
                continue
        else:
            headers = []
            cells = [line]
        for index, cell in enumerate(cells):
            for match in _PRICE.finditer(cell):
                prefix = re.split(r"[.!?;。|]", cell[:match.start()])[-1].strip(" *:：")
                label = prefix or (cells[index-1] if index else "")
                if not prefix and index < len(headers) and _price_label(headers[index]):
                    label = (label + " " + headers[index]).strip()
                # A qualifier may follow the amount in prose ("…원 (쿠폰 적용 시)").
                suffix = re.sub(r"^(?:입니다|이에요|예요)(?=$|\W)", "", cell[match.end():].strip())
                qualifiers = [other for i, other in enumerate(cells) if i != index and other != label]
                yield line, label, match[0], [*qualifiers, suffix]


def _scope_tokens(value):
    # Any unrecognised modifier makes the comparison inconclusive. This includes
    # dates, colours, room types and selected options that are absent from the card.
    value = re.sub(r"알아봐\s*줘|알려\s*줘|찾아\s*줘|금액|가격|최저가", " ", value)
    return re.findall(r"\d+(?:[./-]\d+)+|\w+", value.casefold())


def retry_price_claims(answer, request, steps):
    """Missing evidence is informational. Only a scoped, incompatible quote is a conflict."""
    cards = price_sources(steps)
    unknown, conflicts = [], []
    for line, label, amount, qualifiers in _claims(answer):
        claim = (label + " " + amount).strip()
        money = _money_key(amount)
        # Prefer the owner named in this row. A quote from another product on the
        # same page cannot corroborate this row, even if its label and amount match.
        def owners(text):
            return [c for c in cards if c.get("name") and re.search(
                r"(?<!\w)" + re.escape(c["name"]) + r"(?=$|[\W]|의|은|는)", text, re.I)]
        candidates = owners(line) or owners(request)
        seen = set()
        if len(candidates) == 1:
            card = candidates[0]
            role = _price_label(label.replace(card["name"], ""))
            context = request.replace(card["name"], "")
            for quote in card.get("quotes") or ():
                raw = quote.get("label") or ""
                amounts = list(_PRICE.finditer(raw))
                if len(amounts) != 1 or quote.get("struck"):
                    continue
                quote_money = _money_key(quote.get("amount"))
                if not quote_money or not money or quote_money[0] != money[0] or _money_key(amounts[0][0]) != quote_money:
                    continue
                actual = _price_label(raw[:amounts[0].start()] + raw[amounts[0].end():])
                if not role or actual != role:
                    continue
                scope = (card["name"] + " " + raw).casefold()
                if any(token not in scope for token in _scope_tokens(" ".join([context.strip(" 의"), *qualifiers]))):
                    continue
                # Explicit date/option fields in a separate table cell also bind the quote.
                if any(token not in scope for token in re.findall(r"\d+[./-]\d+(?:[./-]\d+)?", line)):
                    continue
                seen.add(quote_money)
        if money not in seen:
            bucket = conflicts if len(seen) == 1 else unknown
            if claim not in bucket:
                bucket.append(claim)
    return unknown, conflicts


def price_roles(header, request):
    header = str(header)
    if aggregate_price(header):
        return None
    original, total, unit = bool(_ORIGINAL.search(header)), bool(_TOTAL.search(header)), bool(_UNIT.search(header))
    current = bool(_CURRENT.search(header)) and not original
    return (original, total, unit, current) if original or total or unit or current else None


def correct_prices(grid, cards, *, web_read, request="", bindings=None, changes=None):
    if not grid or not web_read or has_quantity_column(grid[0]):
        return
    stay = _STAY.search(request)
    name_columns = [i for i, h in enumerate(grid[0]) if re.search(
        r"이름|제목|상품명|제품명|객실명|숙소명|도서명|품명|^(항목|숙소|객실|상품|제품|name|title)$", str(h), re.I)]
    for col, header in enumerate(grid[0]):
        roles = price_roles(header, request)
        if roles is None:
            continue
        original, total, unit, current = roles
        nights = set(_NIGHTS.findall(header)) | set(_NIGHTS.findall(request))
        for number, row in enumerate(grid[1:], 2):
            if col >= len(row) or not str(row[col]).strip():
                continue
            cells = {str(v).strip() for i, v in enumerate(row) if i != col}
            urls = {s for s in cells if s.startswith(("http://", "https://"))}
            names = {str(row[i]).strip() for i in name_columns if i < len(row)}
            matched = ([c for c in cards if c.get("name") in names] if names else
                       [c for c in cards if c.get("href") in urls])
            # 이름과 주소가 서로 다른 카드를 가리키면 한쪽만 믿지 않는다.
            if len(matched) != 1 or len(nights) > 1:
                continue
            card = matched[0]
            if urls and not all(_url_key(u) == _url_key(card.get("href") or "") for u in urls):
                continue
            if not _stay_matches(stay, card):
                continue
            have = _money_key(row[col], _currency(header))
            if have is None:
                continue
            quotes = card["quotes"]
            same = [q for q in quotes if _money_key(q["amount"]) == have]
            if not same:
                continue
            eligible = [q for q in quotes if _role_matches(
                q, original=original, total=total, unit=unit, current=current, nights=nights, currency=have[0])]
            # 명시한 현재가가 없더라도 같은 카드에서 원가와 금액 하나만 짝을 이룰 때.
            if current and not total and not unit and not nights and len(quotes) == 2 and any(q["struck"] for q in quotes):
                eligible.extend(q for q in quotes if not q["struck"] and _money_key(q["label"]) == _money_key(q["amount"])
                                and _currency(q["amount"]) == have[0])
            supported = next((q for q in eligible if _money_key(q["amount"]) == have), None)
            if bindings is not None and supported and card.get("evidence_id"):
                bindings.append({
                    "column": col, "price_role": "original" if original else "current",
                    "price_basis": "total" if total else "unit" if unit else "price",
                    "nights": sorted(nights), "quote": supported["label"], "amount": supported["amount"],
                    "struck": supported["struck"], "card_title": matched[0]["name"], "href": matched[0]["href"],
                    "evidence_id": matched[0]["evidence_id"], "column_headers": [header],
                })
            if supported:
                continue
            has_original = any(q["struck"] or _ORIGINAL.search(q["label"]) for q in quotes)
            reasons = [_contradiction(q, original=original, total=total, unit=unit, current=current,
                                      nights=nights, has_original=has_original) for q in same]
            if not all(reasons):
                continue
            replacements = {_money_key(q["amount"]): q["amount"] for q in eligible}
            replacement = next(iter(replacements.values())) if len(replacements) == 1 else ""
            if changes is not None:
                changes.append({"row": number, "column": col + 1, "header": header,
                                "before": row[col], "after": replacement, "reason": reasons[0],
                                "quote": same[0]["label"], "card_title": card["name"],
                                "source_url": card.get("source_url"), "evidence_id": card.get("evidence_id")})
            row[col] = replacement


def price_change_note(changes):
    from openpyxl.utils import get_column_letter

    items = []
    for change in changes[:4]:
        cell = f"{get_column_letter(change['column'])}{change['row']}"
        items.append(f"{change['sheet']} {cell} {change['before']} → {change['after'] or '빈칸'} ({change['reason']})")
    extra = f", 외 {len(changes) - 4}건" if len(changes) > 4 else ""
    return f"원문과 대조해 저장 중 가격을 {len(changes)}번 수정했습니다. " + ", ".join(items) + extra
