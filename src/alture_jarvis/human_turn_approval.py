"""Capabilities issued in-process by the trusted native UI. No HTTP/tool minting route."""
import hashlib
import json
import secrets
import re
from time import time
import threading
from time import monotonic


def binding(card_id, command):
    return hashlib.sha256(json.dumps([card_id, command], sort_keys=True).encode()).digest()


def consume_native_click(directory, ticket, card_id, command):
    """The native workspace writes only the command digest. Claim before executing."""
    if not re.fullmatch(r"[A-Za-z0-9]{32}", ticket):
        raise PermissionError("human_approval_required")
    marker = directory / (".mover-click-" + ticket)
    try:
        age = time() - marker.stat().st_mtime
        with marker.open("rb") as file:
            digest = file.read(33)
        marker.unlink()
    except OSError:
        raise PermissionError("human_approval_required") from None
    payload = json.dumps([card_id, command], sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    # FAT family volumes round a freshly closed file up to the next two-second tick.
    if not -2 <= age <= 60 or not secrets.compare_digest(digest, hashlib.sha256(payload).digest()):
        raise PermissionError("human_approval_required")


class HumanTurnApprovals:
    """The native host opens/closes its window session and issues only *after* a real click."""
    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}

    def open_session(self):
        session = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[session] = {}
        return session

    def close_session(self, session):
        with self._lock:
            self._sessions.pop(session, None)

    def require_session(self, session):
        with self._lock:
            if session not in self._sessions:
                raise PermissionError("human_ui_required")

    def approve(self, session, card_id, command):
        with self._lock:
            if session not in self._sessions:
                raise PermissionError("human_ui_required")
            live = {k: v for k, v in self._sessions[session].items() if v[0] > monotonic()}
            ticket = secrets.token_urlsafe(32)
            live[ticket] = (monotonic() + 60, binding(card_id, command))
            self._sessions[session] = live
            return ticket

    def consume(self, session, ticket, card_id, command):
        with self._lock:
            grants = self._sessions.get(session, {})
            proof = grants.get(ticket)
            if proof is None or proof[0] <= monotonic() or proof[1] != binding(card_id, command):
                raise PermissionError("human_approval_required")
            del grants[ticket]
