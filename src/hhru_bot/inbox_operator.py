"""One reviewed rejection. No CLI, scheduler, embedded credentials or automatic retry."""
from contextlib import ExitStack, closing
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time

from .inbox_format import render_event


@dataclass(frozen=True)
class Decision:
    profile: str
    fingerprint: str
    kind: str
    visible_time: str
    company: str
    vacancy: str
    excerpt: str
    chat: int
    topic: int
    html: str
    reference: str
    expires: int


def binding(decision):
    """Digest for a separately authenticated source review and owner decision."""
    return hashlib.sha256(json.dumps(vars(decision), sort_keys=True,
                                      ensure_ascii=False).encode()).hexdigest()


def _packet(db, event, policy):
    key = event.fingerprint
    if (type(event) is not Decision or not re.fullmatch("[a-f0-9]{64}", key)
            or event.kind != "rejection" or not event.reference.strip()
            or not event.excerpt.strip() or type(event.expires) is not int
            or event.expires <= time.time() or not event.profile
            or type(event.chat) is not int or event.chat >= 0 or event.chat != policy["chat"]
            or type(event.topic) is not int or event.topic <= 0
            or type(policy["chat"]) is not int
            or any(type(t) is not int or t <= 0 for t in policy["topics"].values())
            or policy["topics"].get(event.profile) != event.topic
            or len(set(policy["topics"].values())) != len(policy["topics"])
            or set(policy["approved_fields"]) != {key}):
        raise ValueError("invalid_decision")
    rows = db.execute("SELECT * FROM work_events WHERE fingerprint=?", (key,)).fetchall()
    if len(rows) != 1:
        raise ValueError("missing_event")
    row = dict(rows[0])
    if (row["state"] != "uncertain" or row["source"] != "visible_chat_list"
            or any(row[k] != getattr(event, k) for k in
                   ("profile", "kind", "visible_time", "company", "vacancy", "excerpt"))):
        raise ValueError("event_mismatch")
    for table in ("work_receipts", "operator_claims"):
        if (db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone()
                and db.execute(f"SELECT 1 FROM {table} WHERE event=?", (key,)).fetchone()):
            raise ValueError("previous_claim")
    fields = policy["reviewed"][key]
    if set(fields) != {"summary", "reason", "action"} or not all(fields.values()):
        raise ValueError("incomplete_review")
    html = render_event(dict(row, state="pending"), fields, zone=policy["zone"])
    if html.encode() != event.html.encode():
        raise ValueError("draft_mismatch")
    return dict(chat_id=event.chat, message_thread_id=event.topic, text=html,
                parse_mode="HTML", link_preview_options={"is_disabled":True})


def _guard(folder, shared):
    for path in (folder / "discovery.stop", shared / "halt", shared / "market-halt"):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise ValueError("stopped")


def review_once(folder, shared, event, *, policy, verify_owner, verify_source,
                client=None, commit=False):
    """Trusted local adapter supplies both independently verified attestations."""
    if (type(event) is not Decision or type(commit) is not bool
            or not re.fullmatch("[a-zA-Z0-9_-]+", event.profile)
            or not folder.is_absolute() or not shared.is_absolute()):
        raise ValueError("invalid_request")
    _guard(folder, shared)
    key = event.fingerprint
    seal = binding(event)
    with ExitStack() as stack:
        for name in ("discovery", "global", event.profile):
            fd = os.open(shared / (name+".lock"), os.O_RDONLY | os.O_NOFOLLOW)
            lock = stack.enter_context(os.fdopen(fd, "rb"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _guard(folder, shared)
        path = folder / "discovery.sqlite3"
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid_queue")
        mode = "rw" if commit else "ro"
        db = stack.enter_context(closing(sqlite3.connect(path.as_uri()+"?mode="+mode,
                                                         uri=True, timeout=0)))
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        body = _packet(db, event, policy)
        if (not callable(verify_owner) or not callable(verify_source)
                or verify_owner is verify_source or verify_owner(seal) is not True
                or verify_source(seal) is not True):
            raise ValueError("missing_proof")
        _guard(folder, shared)
        if not commit:
            return "dry_run"
        _guard(folder, shared)
        if client is None or client.verify(event.chat, event.topic) is not True:
            raise ValueError("destination_unverified")
        db.execute("PRAGMA synchronous=FULL")
        with db:
            db.execute("BEGIN IMMEDIATE")
            _guard(folder, shared)
            if (_packet(db, event, policy) != body or binding(event) != seal
                    or verify_owner(seal) is not True or verify_source(seal) is not True):
                raise ValueError("changed")
            db.execute("""CREATE TABLE IF NOT EXISTS work_receipts(
                event TEXT PRIMARY KEY, destination INTEGER, topic INTEGER, attempts INTEGER,
                retry_at INTEGER, message_id INTEGER)""")
            db.execute("""CREATE TABLE IF NOT EXISTS operator_claims(
                event TEXT PRIMARY KEY, reference_hash TEXT UNIQUE, decision_hash TEXT,
                draft_hash TEXT, approved_at INTEGER, transition TEXT)""")
            now = int(time.time())
            if db.execute("SELECT 1 FROM work_receipts WHERE retry_at>?", (now,)).fetchone():
                raise ValueError("backoff")
            changed = db.execute("UPDATE work_events SET state='pending' WHERE fingerprint=? "
                                 "AND state='uncertain'", (key,))
            if changed.rowcount != 1:
                raise ValueError("claim_conflict")
            db.execute("INSERT INTO operator_claims VALUES(?,?,?,?,?,?)",
                       (key, hashlib.sha256(event.reference.encode()).hexdigest(), seal,
                        hashlib.sha256(body["text"].encode()).hexdigest(), now, "uncertain>pending"))
            db.execute("INSERT INTO work_receipts VALUES(?,?,?,1,?,NULL)",
                       (key, event.chat, event.topic, now+4))
            reserved = db.execute("UPDATE work_events SET state='ambiguous' WHERE fingerprint=? "
                                  "AND state='pending'", (key,))
            if reserved.rowcount != 1:
                raise ValueError("reservation_conflict")
            _guard(folder, shared)
        try:
            _guard(folder, shared)
            if event.expires <= time.time():
                return "ambiguous"
            status, reply = client.post(body)
            result = reply["result"]
            number = result["message_id"]
            if (status != 200 or reply["ok"] is not True or type(number) is not int or number <= 0
                    or type(result["message_thread_id"]) is not int
                    or result["message_thread_id"] != event.topic
                    or type(result["chat"]["id"]) is not int or result["chat"]["id"] != event.chat):
                return "ambiguous"
            with db:
                db.execute("BEGIN IMMEDIATE")
                receipt = db.execute("UPDATE work_receipts SET message_id=? WHERE event=? "
                                     "AND message_id IS NULL AND destination=? AND topic=? AND attempts=1",
                                     (number, key, event.chat, event.topic))
                state = db.execute("UPDATE work_events SET state='confirmed' WHERE fingerprint=? "
                                   "AND state='ambiguous'", (key,))
                if receipt.rowcount != 1 or state.rowcount != 1:
                    raise ValueError("receipt_conflict")
        except Exception:
            return "ambiguous"
        return dict(state="confirmed", chat=event.chat, topic=event.topic, message_id=number)
