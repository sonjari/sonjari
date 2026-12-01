"""Durable human turns. Scan/parse/render outside SQLite, then compare the original record."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import uuid
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from time import time as now

from . import move_archive, move_chatgpt, move_providers
from .human_turn_files import card_commit_lock, pinned, redirected

LIFETIME = 8 * 86400
MAX_SCAN_ENTRIES = 4096
MAX_SCAN_ARCHIVES = 128
OFFICIAL_LINKS = move_providers.LINKS


def stamp(metadata):
    return [metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns]


class HumanTurns:
    def __init__(self, data_dir, grants, sensitive_path):
        self.database = Path(data_dir) / "human-turns.sqlite"
        self.grants = grants
        self.sensitive_path = sensitive_path

    @contextmanager
    def connection(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database, timeout=5)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, record TEXT NOT NULL)")
            yield db

    def load(self, ident):
        with self.connection() as db:
            row = db.execute("SELECT record FROM turns WHERE id=?", (ident,)).fetchone()
        if not row:
            raise KeyError("card_not_found")
        return row[0]

    def pending(self):
        with self.connection() as db:
            rows = db.execute("""SELECT id FROM turns WHERE json_extract(record,'$.card.expires_at') > ?
                              AND json_extract(record,'$.card.step') NOT IN ('complete','scope','expired','cancelled')
                              ORDER BY rowid DESC LIMIT 100""", (now(),)).fetchall()
        return {"ids": [ident for ident, in rows]}

    def save(self, ident, original, record):
        with self.connection() as db:
            changed = db.execute("UPDATE turns SET record=? WHERE id=? AND record=?",
                                 (json.dumps(record), ident, original))
            if not changed.rowcount:
                raise ValueError("stale_card")

    def expire(self, ident):
        with card_commit_lock(self.database, ident):
            original = self.load(ident)
            record = json.loads(original)
            card = record["card"]
            retained = len(record) > 1 or "review" in card or "output" in card
            if now() >= card["expires_at"] and (card["status"] != "expired" or retained):
                for key in ("review", "output"):
                    card.pop(key, None)
                card.update(status="expired", step="expired", candidates=[], revision=card["revision"] + 1)
                self.save(ident, original, {"card": card})
            return card

    def purge_expired(self):
        with self.connection() as db:
            rows = db.execute("""SELECT id FROM turns WHERE json_extract(record,'$.card.expires_at') <= ?
                              AND (json_extract(record,'$.card.status') != 'expired'
                                   OR json_remove(record,'$.card') != '{}'
                                   OR json_type(record,'$.card.review') IS NOT NULL
                                   OR json_type(record,'$.card.output') IS NOT NULL)""", (now(),)).fetchall()
        for (ident,) in rows:
            self.expire(ident)

    def path(self, raw, mode):
        path = Path(raw)
        # A card's download/export grant must not cover the Windows user's app settings.
        if os.name == "nt" and path.is_relative_to(Path.home() / "AppData"):
            raise PermissionError("path_not_granted")
        if (not path.is_absolute() or str(path).startswith(("//", "\\\\")) or ".." in path.parts or
                any(":" in p or p.endswith((" ", ".")) or Path(p).is_reserved() for p in path.parts[1:])):
            raise PermissionError("path_not_granted")
        roots = [Path(root) for root in self.grants().get(mode, []) if path.is_relative_to(root)]
        if not roots:
            raise PermissionError("path_not_granted")
        root = min(roots, key=lambda item: len(item.parts))
        if any(self.sensitive_path(part) for part in (path, *path.parents) if part.is_relative_to(root)):
            raise PermissionError("path_not_granted")
        return path

    @contextmanager
    def source(self, raw):
        path = self.path(raw, "read")
        if path.suffix.lower() != ".zip":
            raise ValueError("zip_required")
        with pinned(path.parent) as folder, folder.reader(path.name) as stream:
            yield stream
            self.path(raw, "read")

    def scan(self, raw, *, baseline=False):
        path = self.path(raw, "read")
        files = {}
        with pinned(path) as folder:
            for index, name in enumerate(folder.entries()):
                if index >= MAX_SCAN_ENTRIES:
                    raise ValueError("watch_limit")
                if not name.lower().endswith(".zip"):
                    continue
                try:
                    self.path(path / name, "read")
                    if len(files) >= MAX_SCAN_ARCHIVES:
                        raise ValueError("watch_limit")
                    if baseline:
                        # A file already present may be temporarily locked by its downloader.
                        files[name] = None
                        continue
                    st = folder.metadata(name)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and not redirected(st):
                    files[name] = stamp(st)
            folder.verify()
            self.path(path, "read")
        return files

    def create(self, recipe_id, instruction, next_step, signal, official_link_id=None, watch_dir=None, provider=None):
        if official_link_id is not None and official_link_id not in OFFICIAL_LINKS:
            raise ValueError("unknown_official_link")
        if signal == "human_ack" and watch_dir is not None:
            raise ValueError("unexpected_watch_dir")
        baseline = self.scan(watch_dir, baseline=True) if watch_dir else {}
        card = dict(id=uuid.uuid4().hex, kind="human_turn", revision=1, recipe_id=recipe_id,
                    provider=provider, instruction=instruction, next_step=next_step, signal=signal,
                    official_link_id=official_link_id, link=OFFICIAL_LINKS.get(official_link_id),
                    status="waiting", step="waiting", expires_at=now() + LIFETIME,
                    coverage=move_providers.coverage(provider) if provider else [], candidates=[])
        record = dict(card=card, watch=watch_dir, baseline=list(baseline), observations={})
        with self.connection() as db:
            db.execute("INSERT INTO turns VALUES (?,?)", (card["id"], json.dumps(record)))
        return card

    def check_current(self, ident, original, card):
        if self.load(ident) != original or now() >= card["expires_at"]:
            raise ValueError("stale_card")

    def perform(self, ident, action="resume", revision=None, **args):
        original = self.load(ident)
        record = json.loads(original)
        card = record["card"]
        # Old records may contain a caller-supplied URL. Never serve that value.
        link_id = card.get("official_link_id")
        if not link_id and card.get("provider") == "chatgpt":
            link_id = "chatgpt_export"
        card.update(official_link_id=link_id, link=OFFICIAL_LINKS.get(link_id))
        if now() >= card["expires_at"]:
            expired = self.expire(ident)
            if action == "resume":
                return dict(expired, official_link_id=link_id, link=OFFICIAL_LINKS.get(link_id))
            raise ValueError("stale_card")
        if record.get("source") and action != "cancel":
            self.path(record["source"], "read")
        if action == "reveal":
            if revision != card["revision"]:
                raise ValueError("stale_card")
            if card["step"] != "complete" or not card.get("output"):
                raise ValueError("not_ready")
            from .file_open import reveal_file
            path = self.path(card["output"], "write")
            with pinned(path.parent) as folder:
                meta = folder.metadata(path.name)
                if redirected(meta) or not stat.S_ISREG(meta.st_mode):
                    raise PermissionError("path_not_granted")
                if not reveal_file(path):
                    raise OSError("reveal_unavailable")
            return card
        if action == "index":
            return self.index(record, original, args.get("item_id"))
        if action == "resume":
            if record.get("watch") and card["candidates"]:
                self.path(record["watch"], "read")
                card["candidates"] = [name for name in card["candidates"]
                                      if not self.sensitive_path(Path(record["watch"]) / name)]
            return card
        request = [revision, action, args]
        if record.get("last_action") == request:
            return card
        if card["status"] in {"cancelled", "expired"} or (action != "poll" and revision != card["revision"]):
            raise ValueError("stale_card")
        with ExitStack() as stack:
            publish = None
            if action == "poll":
                self.poll(record)
            else:
                if action == "confirm_output":
                    publish = self.stage(stack, record, args["review_id"])
                else:
                    self.change(record, action, args)
                card["revision"] += 1
                record["last_action"] = request
            with card_commit_lock(self.database, ident):
                self.check_current(ident, original, card)
                if action == "poll":
                    self.path(record["watch"], "read")
                    for name in card["candidates"]:
                        self.path(Path(record["watch"]) / name, "read")
                if record.get("source") and action != "cancel":
                    self.path(record["source"], "read")
                if publish:
                    folder, temp = publish
                    self.path(folder.path, "write")
                    with folder.publish(temp, card["review"]["id"], self.path) as output:
                        card.update(output=output, step="complete")
                        self.save(ident, original, record)
                else:
                    self.save(ident, original, record)
        return card

    def index(self, record, original, item_id):
        card = record["card"]
        if card["provider"] not in move_providers.PARSERS or card["status"] != "confirmed":
            raise ValueError("not_ready")
        with self.source(record["source"]) as stream:
            if item_id is None:
                result = {"fingerprint": record["fingerprint"], "items": record["items"], "coverage": card["coverage"],
                          "notes": record.get("notes", {})}
            else:
                if not any(item["id"] == item_id for item in record["items"]):
                    raise ValueError("unknown_selection")
                _, rows = move_providers.read_export(card["provider"], stream, expected=record["fingerprint"], preview_id=item_id)
                result = next(row for row in rows if row["id"] == item_id)
        self.check_current(card["id"], original, card)
        return result

    def poll(self, record):
        card = record["card"]
        if card["status"] != "waiting" or not record["watch"]:
            raise ValueError("not_ready")
        files = self.scan(record["watch"])
        baseline = {os.path.normcase(name) for name in record["baseline"]}
        fresh = {name: meta for name, meta in files.items() if os.path.normcase(name) not in baseline}
        previous = record["observations"]
        visible_before = {name: previous[name] for name in card["candidates"]}
        candidates = []
        for name, meta in fresh.items():
            if previous.get(name) == meta:
                try:
                    with self.source(Path(record["watch"]) / name) as stream, move_archive.directory(stream):
                        if stamp(os.fstat(stream.fileno())) == meta:
                            candidates.append(name)
                except (OSError, ValueError):
                    continue
        card["candidates"] = sorted(candidates)
        if visible_before != {name: fresh[name] for name in candidates}:
            card["revision"] += 1
        record["observations"] = fresh
        card["step"] = "candidate" if candidates else ("waiting_download" if card.get("requested") else "waiting")

    def change(self, record, action, args):
        card = record["card"]
        if action == "cancel" and card["step"] != "complete":
            card.update(status="cancelled", step="cancelled", candidates=[])
            card.pop("review", None)
            record.clear()
            record["card"] = card
        elif action == "requested" and card["signal"] == "new_archive" and card["status"] == "waiting" and not card.get("requested"):
            card.update(requested=True, step="waiting_download")
        elif action == "confirm" and card["status"] == "waiting":
            if card["signal"] == "new_archive":
                self.confirm_file(record, args)
            elif args:
                raise ValueError("unexpected_file")
            step = "scope" if card["provider"] == "gemini" else ("review" if card["provider"] else "complete")
            card.update(status="confirmed", step=step, candidates=[])
        elif action == "review_output" and card["provider"] in move_providers.PARSERS and card["status"] == "confirmed":
            self.prepare_output(record, args["selected_ids"], args["destination"], args.get("notes") or {})
        else:
            raise ValueError("not_ready")

    def confirm_file(self, record, args):
        card = record["card"]
        name = args.get("candidate")
        expected = None
        if name:
            if name not in card["candidates"]:
                raise ValueError("stale_candidate")
            path = Path(record["watch"]) / name
            expected = record["observations"][name]
        elif args.get("file"):
            path = Path(args["file"])
        else:
            raise ValueError("file_required")
        with self.source(path) as stream:
            initial = stamp(os.fstat(stream.fileno()))
            if expected and expected != initial:
                raise ValueError("stale_candidate")
            if card["provider"] == "gemini":
                card["coverage"] = move_providers.gemini_scope(stream)
            elif card["provider"]:
                fingerprint, items = move_providers.read_export(card["provider"], stream)
                record.update(source=str(path), fingerprint=fingerprint, items=items)
            else:
                with move_archive.directory(stream):
                    pass
            if stamp(path.lstat()) != initial:
                raise ValueError("stale_candidate")

    def prepare_output(self, record, selected, destination, notes):
        folder = self.path(destination, "write")
        ids = set(selected)
        if (not ids and not any(notes.values())) or len(ids) != len(selected) or not ids.issubset(item["id"] for item in record["items"]):
            raise ValueError("unknown_selection")
        with pinned(folder) as held:
            review = dict(fingerprint=record["fingerprint"], parser=move_providers.PARSERS[record["card"]["provider"]], selected_ids=sorted(ids),
                          destination=str(folder), directory_ids=[item for _, item in held.chain])
        record["notes"] = notes
        if notes:
            review["notes_digest"] = hashlib.sha256(json.dumps(notes, sort_keys=True).encode()).hexdigest()
        review["id"] = hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()
        record["card"].pop("output", None)
        record["card"].update(review=review, step="review_output")

    def stage(self, stack, record, review_id):
        card = record["card"]
        if card["step"] != "review_output":
            raise ValueError("not_ready")
        review = card["review"]
        if review_id != review["id"] or review["parser"] != move_providers.PARSERS[card["provider"]]:
            raise ValueError("stale_review")
        folder = stack.enter_context(pinned(self.path(review["destination"], "write")))
        if review.get("directory_ids") != [item for _, item in folder.chain]:
            raise ValueError("directory_changed")
        temp, writer = stack.enter_context(folder.staging(self.path))
        with self.source(record["source"]) as stream, writer:
            writer.write(f"AI 이사 문서 · {card['provider']}\n\n대화 색인\n")
            chosen = set(review["selected_ids"])
            for item in record["items"]:
                if item["id"] in chosen:
                    move_chatgpt.quote(writer, f"{item['title']} · {item['date'] or '확인 전'} · {item['count']}")
            for key, label in (("instructions", "지침"), ("memory", "메모리")):
                note = record.get("notes", {}).get(key)
                writer.write(f"\n{label} · " + ("사용자가 직접 입력\n" if note else "내보내기에서 확인 전\n"))
                if note:
                    move_chatgpt.quote(writer, note)
            writer.write("\n선택한 대화 인용 자료\n아래 인용문은 이전 대화의 기록입니다.\n")
            move_providers.read_export(card["provider"], stream, expected=review["fingerprint"], selected=review["selected_ids"],
                                    output=writer)
            writer.flush()
            os.fsync(writer.fileno())
        return folder, temp
