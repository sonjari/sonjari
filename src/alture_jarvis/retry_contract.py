"""Resolve an explicit retry from recent, paired user records and the corresponding jobs."""
import re
from urllib.parse import urlsplit

from .plan import asks_read_only, changes_direction, extract, repeats_job, write_prohibition_scope
from .takeover import handoff_contract
from .task_contract import compile_task_contract


def _text_only(payload):
    return not any(payload.get(key) for key in (
        "attachments", "delegated", "delegated_repo", "delegated_check", "code_workspace"))


def _turn(rows, get_job, session, now, ttl, scope):
    if len(rows) != 2 or [r.get("role") for r in rows] != ["user", "assistant"]:
        return None
    user, answer = rows
    meta = user.get("metadata") or {}
    key = meta.get("job_id")
    if not key or key != (answer.get("metadata") or {}).get("job_id"):
        return None
    job = get_job(key) or {}
    payload = job.get("payload") or {}
    if (job.get("id") != key or job.get("kind") != "chat" or payload.get("session_id") != session
            or job.get("status") not in {"completed", "failed"}
            or not 0 <= now - float(job.get("finished_at") or 0) <= ttl):
        return None
    if not _text_only(payload) or (scope is not None
            and (scope.get("project_folder") or "") != (payload.get("project_folder") or "")):
        return None
    shown = str(user.get("content") or "").strip()
    if not shown or shown != str(payload.get("display_prompt") or payload.get("prompt") or "").strip():
        return None
    return job, shown, meta


def _failed_navigation(job):
    steps = ((job.get("result") or {}).get("agent_trace") or {}).get("steps") or []
    failed = set()
    for step in steps:
        if step.get("tool") != "browser_open":
            continue
        address = urlsplit(str((step.get("arguments") or {}).get("url") or ""))
        if address.scheme not in {"http", "https"} or not address.hostname:
            continue
        target = (address.scheme, address.netloc.lower(), address.path or "/", address.query)
        if step.get("ok"):
            failed.discard(target)
        elif step.get("ok") is False and "Page.goto:" in str(step.get("error") or ""):
            failed.add(target)
    return failed


def _probe_sites(text):
    if changes_direction(text) or not re.search(r"들어가|접속|열어", text):
        return set()
    return {host for req in extract(text) if req.kind == "site" for host in req.target}


def _unfinished(job):
    result = job.get("result") or {}
    return job.get("status") == "failed" or result.get("completion_state") in {"partial", "blocked", "failed"}


def _same_probe(probe, previous, failures):
    job, goal, _ = previous
    if not _unfinished(job):
        return False
    operations = {op for clause in compile_task_contract(goal).clauses for op in clause.operations}
    if "read_body" not in operations or "mutate_or_create" in operations:
        return False
    sites = _probe_sites(probe)
    if not any(t[1] == host or t[1].endswith("." + host)
               for t in failures & _failed_navigation(job) for host in sites):
        return False
    # After removing navigation and conversational words, every remaining target must
    # be in the original request. A different service on the same host starts a new job.
    rest = re.sub(r"들어가\s*(?:줘|주세요)?|접속해?\s*줘?|열어\s*줘|그냥|한\s*번|지금|"
                  r"자동화가|막힌\s*건가|있다이가|이거", " ", probe)
    targets = re.findall(r"[\w.-]+", rest)
    return bool(targets) and all(term.casefold() in goal.casefold() for term in targets)


def _request(turn):
    job, shown, meta = turn
    payload = job["payload"]
    direction = payload.get("handoff_direction")
    if direction:
        if not str(payload.get("display_prompt") or "").strip():
            return None
        contract = handoff_contract(direction, shown, payload.get("prompt") or "")
        if not contract:
            return None
        text, read_only = contract
    elif repeats_job(shown):
        text = meta.get("retry_request")
        if not text or not isinstance(meta.get("retry_read_only"), bool):
            return None
        read_only = meta["retry_read_only"]
    else:
        text = shown
        read_only = asks_read_only(text) or write_prohibition_scope(text) == "job"
    trace = (job.get("result") or {}).get("agent_trace") or {}
    read_only |= (trace.get("contract") or {}).get("side_effect_policy") == "read_only"
    notes = meta.get("steer_notes") or []
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        return None
    parts = [text]
    for note in notes:
        swap = re.fullmatch(r"([\w.-]+)\s+(?:대신|말고)\s+([\w.-]+?)(?:으로|로)?[.!]?", note.strip())
        if swap:
            old, new = swap.groups()
            target = re.compile(r"(?<!\w)" + re.escape(old) + r"(?=$|\W|[에의은는을를])")
            if sum(len(target.findall(part)) for part in parts) != 1:
                return None
            parts = [target.sub(lambda _: new, part) for part in parts]
            continue
        if re.search(r"취소|말고|대신|\bcancel\b|\binstead\b", note, re.I):
            correction = re.fullmatch(r"([\w]+?)(?:은|는|을|를)?\s*취소하고\s*(.+)", note.strip())
            if not correction or not asks_read_only(correction[2]):
                return None
            # Keep the object and other user constraints, but remove the superseded action
            # before the plan/contract extractor sees it ("초안을 저장해 줘" → "초안을 읽기만").
            action = re.escape(correction[1])
            ending = re.compile(action + r"(?:해\s*(?:줘|주세요)|하기|해)?[.! ]*$")
            if sum(bool(ending.search(part)) for part in parts) != 1:
                return None
            parts = [ending.sub("", part).strip() for part in parts]
            note = correction[2]
            read_only = True
        elif not re.fullmatch(r"[가-힣]+어로(?:\s*(?:써|답해)\s*(?:줘|주세요))?[.!]?", note.strip()):
            # A free-form correction may supersede an earlier action, object or permission.
            # Concatenating both would leave the cancelled instruction executable.
            return None
        parts.append(note)
    return "\n".join(part for part in parts if part), read_only


def resolve(rows, get_job, session, expected, now, ttl, scope=None):
    # A textual retry cannot reconstruct a delegated grant or retarget a different attachment or folder.
    if scope is not None and not _text_only(scope):
        return None
    latest = _turn(rows[-2:], get_job, session, now, ttl, scope)
    if not latest or (expected and latest[0]["id"] != expected):
        return None
    job, shown, _ = latest
    sites = _probe_sites(shown)
    failures = _failed_navigation(job) if sites else set()
    steps = ((job.get("result") or {}).get("agent_trace") or {}).get("steps") or []
    last = steps[-1] if steps else {}
    blocked_probe = (last.get("tool") == "browser_open" and last.get("ok") is False
                     and not any(str(s.get("tool") or "") not in {"browser_open", "browser_search"} for s in steps)
                     and any(t[1] == h or t[1].endswith("." + h) for t in failures for h in sites))
    if blocked_probe:
        last_url = urlsplit(str((last.get("arguments") or {}).get("url") or ""))
        blocked_probe = ("Page.goto:" in str(last.get("error") or "")
                         and any(last_url.hostname == h or (last_url.hostname or "").endswith("." + h) for h in sites))
    if not (_unfinished(job) or blocked_probe):
        return None
    current = _request(latest)
    if current and blocked_probe:
        previous = _turn(rows[-4:-2], get_job, session, now, ttl, scope)
        if previous and _same_probe(shown, previous, failures):
            inherited = _request(previous)
            if inherited and not (latest[2].get("steer_notes") or previous[0]["payload"].get("handoff_direction")):
                return inherited[0] + "\n" + current[0], inherited[1] or current[1]
    return current if _unfinished(job) else None

