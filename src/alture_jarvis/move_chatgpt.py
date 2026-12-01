"""Local conversation index and plain-text quotations for an explicitly selected export."""
from __future__ import annotations

import hashlib
from contextlib import nullcontext
import tempfile
from datetime import datetime, timezone

from . import move_archive as limits

PARSER = "chatgpt/conversations-v1"
MAX_ITEMS = 20000
COVERAGE = [
    {"field": field, "status": "unverified", "reason": "공식 내보내기에서 포함 여부 미확인"}
    for field in ("projects", "project_originals", "project_instructions", "memory", "custom_gpts")
] + [{"field": "attachments", "status": "omitted", "reason": "이번 이사 문서에는 대화 텍스트만 포함"}]


def text_value(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("unsupported_format")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("unsupported_format") from exc
    return value


def index_item(row, chosen, output, preview_id):
    if not isinstance(row, dict) or not isinstance(row.get("mapping"), dict):
        raise ValueError("unsupported_format")
    ident = text_value(row.get("id") or row.get("conversation_id"), 256)
    if not ident:
        raise ValueError("unsupported_format")
    title = text_value(row.get("title") or "", 2048)
    stamp = row.get("create_time")
    try:
        date = datetime.fromtimestamp(stamp, timezone.utc).date().isoformat() if stamp is not None else None
    except (TypeError, ValueError, OSError, OverflowError) as exc:
        raise ValueError("unsupported_format") from exc
    write = output is not None and ident in chosen
    if write:
        output.write("\n")
        quote(output, title)
    excerpt = None
    count = 0
    for node in row["mapping"].values():
        if not isinstance(node, dict) or "message" not in node:
            raise ValueError("unsupported_format")
        msg = node["message"]
        if msg is None:
            continue
        if not isinstance(msg, dict) or not isinstance(msg.get("content"), dict):
            raise ValueError("unsupported_format")
        count += 1
        if isinstance(msg.get("author"), dict):
            role = text_value(msg["author"].get("role", ""), 256)
            if write:
                quote(output, role)
        content = msg["content"]
        kind = content.get("content_type")
        if not isinstance(kind, str) or kind not in {"text", "multimodal_text"}:
            raise ValueError("unsupported_format")
        parts = content.get("parts")
        if not isinstance(parts, list):
            raise ValueError("unsupported_format")
        for part in parts:
            if isinstance(part, dict) and kind == "multimodal_text":
                continue  # Attachments are explicitly listed as omitted in coverage.
            text = text_value(part, limits.MAX_RECORD)
            if ident == preview_id and excerpt is None and text:
                excerpt = text[:160]
            if write:
                quote(output, text)
    item = {"id": ident, "title": title, "date": date, "count": count}
    if ident == preview_id:
        item["preview"] = excerpt or ""
    return item


def quote(output, text):
    for line in text.splitlines() or [""]:
        output.write("> " + line + "\n")


def read_export(path, *, expected=None, selected=(), output=None, preview_id=None, row_reader=index_item):
    """Hash and parse the same private snapshot. No member or conversation body is retained."""
    items, ids = [], set()
    opened = nullcontext(path) if hasattr(path, "read") else open(path, "rb")
    with opened as source, tempfile.TemporaryFile() as snapshot:
        digest = hashlib.sha256()
        size = 0
        while data := source.read(limits.BLOCK):
            size += len(data)
            if size > limits.MAX_ARCHIVE:
                raise limits.unsafe()
            digest.update(data)
            snapshot.write(data)
        fingerprint = digest.hexdigest()
        if expected is not None and expected != fingerprint:
            raise ValueError("archive_changed")
        chosen = set(selected)
        with limits.directory(snapshot) as archive:
            members = limits.validated_members(archive)
            if "conversations.json" not in archive.namelist():
                raise ValueError("unsupported_format")
            for info in members:
                with archive.open(info) as member:
                    blocks = limits.chunks(member)
                    if info.filename != "conversations.json":
                        if info.filename.startswith("conversations") and info.filename.endswith(".json"):
                            raise ValueError("unsupported_format")
                        for _ in blocks:
                            pass  # CRC and nested signatures are checked even for omitted HTML/assets.
                        continue
                    for row in limits.objects(blocks):
                        if len(items) >= MAX_ITEMS:
                            raise limits.unsafe()
                        item = row_reader(row, chosen, output, preview_id)
                        if item["id"] in ids:
                            raise ValueError("unsupported_format")
                        ids.add(item["id"])
                        items.append(item)
    if not chosen <= ids:
        raise ValueError("unknown_selection")
    return fingerprint, items

