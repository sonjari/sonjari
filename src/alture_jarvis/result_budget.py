"""모델에는 예산만큼 주고, 같은 판의 재독과 근거 대조에는 원문을 준다."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from .evidence import complete_number_span, numbers_claimed_in, numeric_join, unsupported_numbers
from .known_secrets import KnownSecrets, MASK_FAILED
from .transcript import CHARS_PER_TOKEN
from .transcript_policy import chat_transcript_budget
from .unicode_text import scalar_text

PREVIEW = "[원문 일부."
UNAVAILABLE = "[원문 보관 실패."
SLOW_PAGE_DELIVERY_CHARS = 5_000
PAGE_TEXT_TOOLS = frozenset({"browser_open", "browser_open_result", "browser_read", "browser_extract"})


def _rank_text_blocks(blocks: list[str], query: str) -> list[int]:
    query_terms = {
        token.lower()
        for token in re.findall(r"[0-9A-Za-z가-힣]{2,}", query)
        if token not in {"파일", "문서", "첨부", "정리", "분석", "요약", "해줘"}
    }
    lowered = [block.lower() for block in blocks]
    return sorted(range(len(blocks)), key=lambda i: (
        -sum(lowered[i].count(term) for term in query_terms), i,
    ))


#: 느린 엔진에서 한 페이지에 쓰는 읽기 시간(초). 잰 읽기 속도 × 이 시간만큼 싣는다(아래 `slow_page_chars`).
SLOW_PAGE_SECONDS = 30
#: 잰 값이 아직 없는 맥 첫 판의 읽기 속도 — 12-08 맥 9B(`sonjari-text-qwen3.5-9b-q3`) 처음 보는 글 4번: 146~186 tok/s.
MAC_SMALL_PREFILL_TOK_S = 150
#: 구간 목차의 한 구간 크기(글자). 맞는 구간만 골라 읽게 할 만큼 잘고, 목차가 본문 자리를 먹지 않을 만큼 크다.
SECTION_CHARS = 2_500
#: 잘라도 앞에 남기는 칸 — 「아직 남았다 · 이렇게 더 읽어라」가 본문 뒤에 있어 본문과 같이 잘려 나갔다(12-08 PC 1xqjenw).
_NAV_KEYS = ("action", "url", "title", "published", "char_count", "truncated", "truncated_note",
             "read_so_far", "remaining", "instruction")
#: 본문을 실은 뒤 모델 사본에 남길 덧칸의 크기 상한. 큰 덧칸(댓글 요약 8~14K — 본문과 중복)은 원문 파일에만 둔다.
_SIDE_FIELD_MAX = 600


def slow_page_chars(rate: float | None) -> int:
    """느린 엔진에서 한 페이지에 싣는 글자 수 — 잰 읽기 속도로 `SLOW_PAGE_SECONDS` 초 안에 읽는 양. 모르면 옛 5,000자."""
    if not rate or rate <= 0:
        return SLOW_PAGE_DELIVERY_CHARS
    return max(SLOW_PAGE_DELIVERY_CHARS, int(rate * SLOW_PAGE_SECONDS * CHARS_PER_TOKEN))


#: 요청어로 골라 실을 때의 단위(옛 `excerpt_page` 와 같은 700자 묶음).
_UNIT_CHARS = 700


def _sections(text: str, size_limit: int = SECTION_CHARS) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines(keepends=True):
        if size and size + len(line) > size_limit:
            blocks.append("".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line)
    if current:
        blocks.append("".join(current))
    return blocks


def page_map(raw: str, step: int, cap: int, query: str = "", pick=None) -> str:
    """긴 페이지의 모델 사본 — 앞 안내 칸 + 한도만큼의 구간 본문 + 나머지 구간 목차 (2026-12-08 대표 「구간을 나누고 선택지를 주자」).

    맥 12-07 판 셋: 5,000자 발췌 뒤 보관된 나머지를 다시 읽은 적 0번 · 같은 페이지를 다시 열어 같은 앞부분만 받음.
    PC: 3만 칸을 넘는 글은 앞에서 잘리고, 이어 읽기 안내 칸까지 같이 잘렸다. 목차의 `read` 는 보관 원문 파일의 바이트 자리라
    `local_read_text_file(path=read, max_chars=max_chars)` 한 번이 그 구간 하나다. 못 만들면 "" (부르는 쪽이 옛 길로).
    """
    try:
        parsed = json.loads(raw)
        result = parsed["result"]
        text = result["text"]
    except (ValueError, KeyError, TypeError):
        return ""
    if not isinstance(text, str) or not text:
        return ""
    def enc(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)[1:-1]

    def spans(blocks: list[str]) -> list[tuple[int, int]]:
        out, at = [], 0
        for block in blocks:
            out.append((at, at + len(block)))
            at += len(block)
        return out

    # 목차는 2,500자 구간 · 싣는 단위는 요청어로 고를 땐 700자 묶음(작은 한도에 엉뚱한 큰 구간 하나만 실리던 것 — 맥 부산 시험).
    # 목차 한 줄은 약 200자 — 목차가 한도의 절반을 넘으면 구간을 두 배씩 굵게 한다(긴 페이지 · 작은 한도에서 목차만으로 넘치던 것).
    section_size = SECTION_CHARS
    while len(text) / section_size * 200 > cap / 2 and section_size < len(text):
        section_size *= 2
    sections = _sections(text, section_size)
    # 하이브리드(12-08 · 기본 꺼짐): 무료 모델이 목차에서 필요한 구간 번호만 고른다(`byok.pick_sections`). 읽기 · 숫자는 이 PC 가 원문으로.
    chosen: list[int] = []
    if pick is not None and len(sections) >= 2:
        try:
            previews = [(i + 1, next((line.strip() for line in block.splitlines() if line.strip()), "")[:80],
                         " ".join(block.split())[:200]) for i, block in enumerate(sections)]
            chosen = [n - 1 for n in (pick(previews) or []) if 1 <= n <= len(sections)]
        except Exception:  # noqa: BLE001 — 고르기는 덤이다
            chosen = []
    if chosen:
        query = ""
    # 고르거나(요청어 · 골라 준 번호) 구간이 한도에 비해 크면 700자 묶음으로 싣는다 — 굵은 구간 하나가 한도를 넘어 아무것도 못 싣던 것.
    fine = bool(query) or bool(chosen) or section_size > cap // 3
    units = _sections(text, _UNIT_CHARS) if fine else sections
    start = raw.find(enc(text[:400]))
    if start < 0 or len(sections) < 2:
        return ""
    section_spans, unit_spans = spans(sections), spans(units)
    offsets = [len(raw[:start + len(enc(text[:a]))].encode("utf-8")) for a, _b in section_spans]
    head = {key: result[key] for key in _NAV_KEYS if key in result}
    side = {key: value for key, value in result.items()
            if key not in head and key != "text" and len(json.dumps(value, ensure_ascii=False)) <= _SIDE_FIELD_MAX}
    dropped = [key for key in result if key not in head and key not in side and key != "text"]
    outer = {key: value for key, value in parsed.items() if key != "result"}
    order = _rank_text_blocks(units, query) if query else list(range(len(units)))
    if chosen:
        # 골라 준 구간 안의 묶음부터(고른 순서대로 · 구간 안은 글 순서), 그다음 나머지를 글 순서로.
        first = [u for c in chosen for u in range(len(units))
                 if section_spans[c][0] <= unit_spans[u][0] < section_spans[c][1]]
        order = list(dict.fromkeys(first + order))
    chosen_units = set(first) if chosen else set()

    def covered(index: int, inline: set[int]) -> bool:
        a, b = section_spans[index]
        at = a
        for unit in sorted(inline):
            ua, ub = unit_spans[unit]
            if ua <= at < ub:
                at = ub
            if at >= b:
                return True
        return at >= b

    def render(inline: set[int]) -> str:
        shown = sorted(inline)
        pieces: list[str] = []
        for position, index in enumerate(shown):
            if position and shown[position - 1] != index - 1:
                pieces.append("\n…\n")
            pieces.append(units[index])
        rest = [i for i in range(len(sections)) if not covered(i, inline)]
        if rest:
            note = (("본문이 길어 요청에 맞는 줄 묶음만 실었다(목차 구간에는 실은 줄도 들어 있다). " if query else
                     f"본문이 길어 {len(sections)}구간 가운데 요청에 필요해 보이는 구간을 먼저 실었다"
                     f"(구간 번호 {', '.join(str(i + 1) for i in chosen)}). " if chosen else
                     f"본문이 길어 {len(sections)}구간 가운데 앞 {len(sections) - len(rest)}구간만 실었다. ") +
                    "나머지는 sections 에서 이 일에 필요한 구간만 골라 local_read_text_file(path=read, max_chars=max_chars) 로 읽어라. "
                    "같은 주소를 다시 열면 같은 앞부분만 다시 온다.")
        else:
            note = "본문은 전부 실었다."
        if dropped:
            note += f" 본문과 겹치거나 큰 칸은 원문 파일에만 두었다: {', '.join(dropped)}."
        listed = [{"n": i + 1, "chars": len(sections[i]),
                   "first": next((line.strip() for line in sections[i].splitlines() if line.strip()), "")[:80],
                   "read": f"result://{step}/{offsets[i]}", "max_chars": len(enc(sections[i]))} for i in rest]
        model = {**outer, "result": {**head, "sections_note": note, "text": "".join(pieces), **side,
                                     "sections": listed}}
        return scalar_text(json.dumps(model, ensure_ascii=False))

    inline: set[int] = set()
    best = render(inline)
    if len(best) > cap:
        return ""
    if query and len(units) > 1 and len(enc(units[0])) <= (cap - len(best)) // 2:
        # 상세 페이지 첫머리의 정보 상자는 본문에 더 많이 반복되는 낱말에 밀릴 수 있다(옛 `excerpt_page` 와 같은 자리 주기).
        inline.add(0)
        best = render(inline)
    for index in order:
        if index in inline:
            continue
        trial = render(inline | {index})
        if len(trial) <= cap:
            inline.add(index)
            best = trial
        elif not query and index not in chosen_units:
            # 순서대로 실을 땐 중간을 비우지 않는다 — 「1~11 실음 · 12~ 목차」가 읽기 쉽다. 골라 준 구간 안의 묶음은 건너뛰며 채운다.
            break
    return best if inline else ""


def select_attachment_text(text: str, query: str, budget: int) -> tuple[str, bool]:
    if len(text) <= budget:
        return text, False
    chunk_size = 3_800
    chunks = [text[index : index + chunk_size] for index in range(0, len(text), chunk_size)]
    selected = {0, len(chunks) - 1}
    for index in _rank_text_blocks(chunks, query):
        selected.add(index)
        if len(selected) >= max(2, budget // chunk_size):
            break
    parts: list[str] = []
    used = 0
    for index in sorted(selected):
        header = f"\n[문서 구간 {index + 1}/{len(chunks)}]\n"
        available = budget - used - len(header)
        if available <= 0:
            break
        part = chunks[index][:available]
        parts.append(header + part)
        used += len(header) + len(part)
    return "".join(parts).strip(), True


def excerpt_page(observation: dict, query: str, limit: int, *, json_chars: bool = False) -> dict:
    """모델용 사본에서만 페이지의 관련 줄을 고른다. 숫자와 표 행의 중간을 자르지 않는다."""
    result = observation.get("result")
    if not isinstance(result, dict):
        return observation
    body = result.get("text")
    if not isinstance(body, str):
        return observation
    def size_in_result(text: str) -> int:
        return len(json.dumps(text, ensure_ascii=False)) - 2 if json_chars else len(text)

    if size_in_result(body) <= limit:
        return observation
    # 요청과 맞는 줄 옆의 표 제목도 남게, 줄을 원래 순서대로 짧게 묶는다.
    blocks: list[str] = []
    initial: list[str] = []
    size = 0
    for line in body.splitlines():
        if size and size + len(line) > 700:
            blocks.append("\n".join(initial))
            initial, size = [], 0
        initial.append(line)
        size += len(line) + 1
    if initial:
        blocks.append("\n".join(initial))
    # 쿼리와 맞는 묶음이 앞·뒤 고정 구간에 밀리지 않게 먼저 자리를 준다.
    selected: dict[int, str] = {}
    remaining = limit
    ranked = _rank_text_blocks(blocks, query)
    if not ranked or size_in_result(blocks[ranked[0]]) + 5 > remaining:
        return observation
    if json_chars and len(blocks) > 1:
        # 상세 페이지 첫머리의 정보 상자는 본문에 더 많이 반복되는 낱말에 밀릴 수 있다.
        first_cost = size_in_result(blocks[0]) + 5
        if first_cost <= remaining // 2:
            selected[0] = blocks[0]
            remaining -= first_cost
    for index in ranked:
        if index in selected:
            continue
        block = blocks[index]
        cost = size_in_result(block) + 5  # 두 구간 사이의 줄바꿈과 말줄임표
        if block and cost <= remaining:
            selected[index] = block
            remaining -= cost
    if not selected or len(selected) == len(blocks):
        return observation
    sections: list[str] = []
    previous = -1
    for index in sorted(selected):
        if index > previous + 1:
            sections.append("…")
        sections.append(selected[index])
        previous = index
    if previous < len(blocks) - 1:
        sections.append("…")
    text = "\n".join(sections)
    return {**observation, "result": {**result, "text": text}}


def preview_evidence(content):
    return complete_number_span(content.partition("\n")[2], end=True)


def page_evidence(page):
    edges = page.get("partial_number_edges")
    if edges is None:
        # 예전 재독 응답에는 양옆 글자가 없다. 경계의 수치만 보류한다.
        return complete_number_span(str(page.get("text") or ""), start=not page["path"].endswith("/0"),
                                    end=bool(page.get("truncated")))
    return complete_number_span(str(page.get("text") or ""), start="start" in edges, end="end" in edges)


def unread_claims(answer, request, steps, messages, prior=()):
    """접힌 자료에 기대는 숫자를 쓰면 먼저 모델에게 실제로 전한 읽기와 맞춘다."""
    sources = {"browser_read", "browser_extract", "local_read_text_file", "local_read_document"}
    sources.update(step["tool"] for step in steps
                   if step.get("page_excerpt")
                   or (step.get("evidence_record") or {}).get("effect") in {"read_local", "read_web"})
    clipped = [s for s in steps if s.get("ok") and s.get("tool") in sources
               and (s.get("result_file") or s.get("result_unavailable"))]
    if not clipped:
        return [], []
    refs = [s["result_file"] for s in clipped if s.get("result_file")]
    claimed = numbers_claimed_in(answer)
    if not claimed:
        return [], []
    seen = numbers_claimed_in(request) | set(prior)
    steps_by_number = {s["step"]: s for s in steps if "step" in s and s.get("ok")}
    for message in messages:
        if message.get("role") != "tool":
            continue
        content = message.get("content") or ""
        name = message.get("tool_name")
        step = steps_by_number.get(message.get("_source_step"), {})
        if name == "code_pack_tools":
            # 옛 체크포인트의 접힌 응답에는 걸음 번호 대신 보관 주소만 있다.
            if not step and content.startswith(PREVIEW):
                ref = re.search(r'path="(result://\d+/\d+)"', content.partition("\n")[0])
                if ref:
                    step = next((s for s in clipped if s.get("result_file") == ref[1]), {})
            name = step.get("tool")
        try:
            observation = json.loads(content)
        except ValueError:
            # 머리말의 걸음 번호와 재독 주소는 원문 수치가 아니다.
            if content.startswith((PREVIEW, UNAVAILABLE)) and name in sources and not step.get("result_reread"):
                # 옛 판도 포함해 절단면에서 끝난 숫자·소수점·천 단위 쉼표는 값을 확정하지 않는다.
                seen.update(numbers_claimed_in(preview_evidence(content)))
            continue
        if not isinstance(observation, dict) or not observation.get("ok"):
            continue
        if not name and message.get("tool_name") == "code_pack_tools":
            name = observation.get("tool")  # 접히지 않은 옛 응답은 바깥 ToolResult에 실제 이름이 있다.
        result = observation.get("result")
        if not isinstance(result, dict):
            continue
        if name in sources or name in {"sandbox_run", "local_run_project_command"}:
            fields = {k: v for k, v in result.items() if k not in {"path", "next", "url", "action", "partial_number_edges"}}
            if str(result.get("path") or "").startswith("result://"):
                fields = {"text": page_evidence(result)}
            seen.update(numbers_claimed_in(json.dumps(fields, ensure_ascii=False)))
    return sorted(unsupported_numbers(claimed, seen)), refs


def allowance(window: int, messages: list[dict], model: str = "") -> int:
    # 앞서 돌려준 결과도 같은 모델 응답에서 나온 호출이면 한 차례로 센다.
    used = count = 0
    pending = 1
    for message in reversed(messages):
        if message.get("role") == "assistant":
            pending = max(1, len(message.get("tool_calls") or ()) - count)
            break
        if message.get("role") == "tool":
            count += 1
            used += len(message.get("content") or "")
        elif message.get("role") == "user" and str(message.get("content") or "").startswith("[시스템]"):
            used += len(message["content"])
    _, wire_cap = chat_transcript_budget(window, model)
    single = int(window * CHARS_PER_TOKEN * .15)
    remaining = max(0, int(window * CHARS_PER_TOKEN * .30) - used)
    return min(wire_cap, single, remaining // pending)


#: 보관한 도구 결과(`result://걸음/자리`)를 한 번에 꺼내 주는 글자 상한.
PAGE_MAX_CHARS = 16_000


class ResultFiles:
    def __init__(self, data_dir: Path, *, ttl_sec: int = 21600, retained_jobs=None, known_secrets=None):
        self.root = Path(data_dir) / "tool_results"
        self.ttl_sec = ttl_sec
        self._last_prune = 0.0
        self.retained_jobs = retained_jobs
        self.known_secrets = KnownSecrets() if known_secrets is None else known_secrets

    def _remove_files(self, directory: Path) -> None:
        if directory.resolve() != self.root.resolve() / directory.name:
            return
        for path in directory.glob("*.json"):
            if path.stem.isdecimal():
                path.unlink(missing_ok=True)
        for path in directory.glob(".pending-*.tmp"):
            path.unlink(missing_ok=True)
        if directory.is_dir():
            directory.rmdir()

    def forget(self, job: str) -> None:
        self._remove_files(self._file(job, 1).parent)

    def prune(self) -> None:
        now = time.time()
        if now - self._last_prune < 300 or not self.root.is_dir():
            return
        self._last_prune = now
        try:
            retained = {hashlib.sha256(job.encode()).hexdigest() for job in self.retained_jobs()} if self.retained_jobs else set()
        except Exception:
            return  # 장부를 못 읽은 동안은 지울 판을 확정할 수 없다.
        for directory in self.root.iterdir():
            try:
                if (directory.name not in retained and re.fullmatch("[0-9a-f]{64}", directory.name)
                        and now - directory.stat().st_mtime > self.ttl_sec):
                    self._remove_files(directory)
            except OSError:
                continue

    def _file(self, job: str, step: int) -> Path:
        if not job or step < 1:
            raise ValueError("result_reference_invalid")
        owner = hashlib.sha256(job.encode("utf-8")).hexdigest()
        path = self.root.resolve() / owner / f"{step}.json"
        if path.resolve() != path:
            raise ValueError("result_reference_invalid")
        return path

    def write(self, job: str, step: int, text: str) -> None:
        text = scalar_text(text)
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            text = self.known_secrets.for_storage(text)
        else:
            masked = self.known_secrets.for_storage(parsed)
            if masked != parsed:
                text = json.dumps(masked, ensure_ascii=False)
        self._write_prepared(job, step, scalar_text(text))

    def _write_prepared(self, job: str, step: int, text: str) -> None:
        path = self._file(job, step)
        self.prune()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = NamedTemporaryFile(dir=path.parent, prefix=".pending-", suffix=".tmp", delete=False)
        try:
            with tmp:
                tmp.write(text.encode("utf-8"))
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def read(self, job: str, step: int) -> str:
        return self._file(job, step).read_text(encoding="utf-8")

    def page(self, job: str, ref: str, size: int) -> dict:
        match = re.fullmatch(r"result://([1-9][0-9]{0,8})/([0-9]{1,12})", ref)
        if not match:
            raise ValueError("result_reference_invalid")
        step, offset = map(int, match.groups())
        # 12-08: 4,096자 상한이었을 땐 접힌 6만 자 본문을 되읽으려면 15번 불러야 해, 모델이 브라우저로 글을 다시 열었다(0e65ca43).
        size = max(1, min(size, PAGE_MAX_CHARS))
        try:
            with self._file(job, step).open("rb") as stream:
                length = os.fstat(stream.fileno()).st_size
                before = max(0, offset - 4)
                stream.seek(before)
                previous_bytes = stream.read(offset - before)
                data = stream.read(4 * size + 4)
        except FileNotFoundError as exc:
            raise ValueError("result_reference_missing") from exc
        # 사람이 바이트 위치를 짚어도 다음 글자 경계부터 돌려준다.
        skip = 0
        while skip < len(data) and 0x80 <= data[skip] < 0xC0:
            skip += 1
        if skip == len(data):
            raise ValueError("result_offset_out_of_range")
        decoded = data[skip:].decode("utf-8", errors="ignore")
        text = decoded[:size]
        end = offset + skip + len(text.encode("utf-8"))
        edges = []
        previous = (previous_bytes + data[:skip]).decode("utf-8", errors="ignore")[-1:]
        if numeric_join(previous, text[:1]):
            edges.append("start")
        if numeric_join(text[-1:], decoded[size:size + 1]):
            edges.append("end")
        return {"action": "local_read_text_file", "path": ref,
                "partial_number_edges": edges,
                "next": f"result://{step}/{end}" if end < length else "", "truncated": end < length, "text": text}

    def for_model(self, job: str, step: int, observation: dict, original: dict, limit: int,
                  *, reader_enabled: bool = True, excerpt_limit: int = 0, excerpt_query: str = "",
                  retain: bool = False, pick=None) -> tuple[str, str]:
        result = original.get("result")
        if (result == MASK_FAILED or original.get("error") == MASK_FAILED
                or isinstance(result, dict) and result.get("redaction_failed") is True):
            return (UNAVAILABLE + " 가리지 못했습니다.]")[:limit], ""
        def serialize(value):
            value = self.known_secrets.for_storage(value)
            return scalar_text(json.dumps(value, ensure_ascii=False))

        excerpt_wire = ""
        excerpt_ref = f"result://{step}/0"
        mapped = ""
        try:
            wire = serialize(observation)
            raw = wire if observation is original else serialize(original)
            page_tool = str(observation.get("tool") or "") in PAGE_TEXT_TOOLS
            cap = min(excerpt_limit, limit) if excerpt_limit else limit
            if page_tool and reader_enabled and len(wire) > cap:
                # 긴 페이지는 구간 목차로 — 모델이 필요한 구간을 골라 읽는다(`page_map`). 못 만들면 아래 옛 길.
                mapped = page_map(raw, step, cap, excerpt_query if excerpt_limit else "", pick=pick)
            if excerpt_limit and len(wire) > excerpt_limit and not mapped:
                note = (
                    f'페이지 발췌. 더 필요하면 local_read_text_file(path="{excerpt_ref}")로 원문을 읽는다.'
                    if reader_enabled else "페이지 발췌. 더 필요하면 이 페이지를 다시 읽는다."
                )
                result = observation["result"]
                draft = {**observation, "result_note": note}
                cap = min(excerpt_limit, limit)
                envelope = {**draft, "result": {**result, "text": ""}}
                room = cap - len(serialize(envelope))
                if room < 1000:
                    # 부가 자료가 본문 자리를 다 쓰면 주소·제목·본문을 남긴다. 원문 파일은 그대로 보관한다.
                    result = {key: result[key] for key in ("action", "url", "title", "published", "truncated", "text")
                              if key in result}
                    draft = {**draft, "result": result}
                    room = cap - len(serialize({**draft, "result": {**result, "text": ""}}))
                candidate = excerpt_page(draft, excerpt_query, room, json_chars=True)
                compacted = serialize(candidate)
                if len(compacted) <= cap:
                    excerpt_wire = compacted
        except Exception:
            # 실패한 원문은 미리보기나 임시 파일에도 한 글자도 내보내지 않는다.
            return (UNAVAILABLE + " 가리거나 직렬화하지 못했습니다.]")[:limit], ""
        fits = not excerpt_wire and not mapped and max(len(wire), len(raw)) <= limit
        if fits and not retain:
            return wire, ""
        try:
            self._write_prepared(job, step, raw)
        except (OSError, ValueError):
            mapped = ""  # 목차의 주소가 가리킬 원문 파일이 없다
            if fits:
                return wire, ""  # 나중에 접기 위한 사본은 못 써도 지금 전달할 원문은 있다.
            if excerpt_wire:
                if len(raw) <= limit:
                    return raw, ""
                wire = raw
            return (UNAVAILABLE + " 빠진 값은 다시 조회해야 한다.]\n" + wire)[:limit], ""
        if fits:
            return wire, excerpt_ref
        if mapped:
            return mapped, excerpt_ref
        if excerpt_wire:
            return excerpt_wire, excerpt_ref
        # 압축된 보기는 원문과 글자 위치가 달라 처음부터 읽는다.
        prefix = wire[:max(0, limit - 150)] if wire == raw else ""
        ref = f"result://{step}/{len(prefix.encode('utf-8'))}"
        if reader_enabled:
            hint = f'{PREVIEW} 다음은 local_read_text_file(path="{ref}"). 전체 {len(raw.encode("utf-8"))}바이트, 처음은 /0, 이후는 next.]\n'
        else:
            hint = f"{PREVIEW} 파일 읽기가 꺼져 있다. 원래 출처에서 필요한 범위를 좁혀 다시 조회해라.]\n"
        return (hint + wire)[:limit], ref
