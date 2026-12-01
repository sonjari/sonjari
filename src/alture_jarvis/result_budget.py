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
                   if (step.get("evidence_record") or {}).get("effect") in {"read_local", "read_web"})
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
        size = max(1, min(size, 4096))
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
                  *, reader_enabled: bool = True) -> tuple[str, str]:
        result = original.get("result")
        if (result == MASK_FAILED or original.get("error") == MASK_FAILED
                or isinstance(result, dict) and result.get("redaction_failed") is True):
            return (UNAVAILABLE + " 가리지 못했습니다.]")[:limit], ""
        def serialize(value):
            value = self.known_secrets.for_storage(value)
            return scalar_text(json.dumps(value, ensure_ascii=False))

        try:
            wire = serialize(observation)
            raw = wire if observation is original else serialize(original)
        except Exception:
            # 실패한 원문은 미리보기나 임시 파일에도 한 글자도 내보내지 않는다.
            return (UNAVAILABLE + " 가리거나 직렬화하지 못했습니다.]")[:limit], ""
        if max(len(wire), len(raw)) <= limit:
            return wire, ""
        try:
            self._write_prepared(job, step, raw)
        except (OSError, ValueError):
            return (UNAVAILABLE + " 빠진 값은 다시 조회해야 한다.]\n" + wire)[:limit], ""
        # 압축된 보기는 원문과 글자 위치가 달라 처음부터 읽는다.
        prefix = wire[:max(0, limit - 150)] if wire == raw else ""
        ref = f"result://{step}/{len(prefix.encode('utf-8'))}"
        if reader_enabled:
            hint = f'{PREVIEW} 다음은 local_read_text_file(path="{ref}"). 전체 {len(raw.encode("utf-8"))}바이트, 처음은 /0, 이후는 next.]\n'
        else:
            hint = f"{PREVIEW} 파일 읽기가 꺼져 있다. 원래 출처에서 필요한 범위를 좁혀 다시 조회해라.]\n"
        return (hint + wire)[:limit], ref
