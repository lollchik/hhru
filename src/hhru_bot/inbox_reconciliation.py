"""Explicit offline comparison only. No queue updates, receipt storage or dispatch."""
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class Receipt:
    profile: str
    chat: int
    topic: int
    message: int
    item_count: int
    company: str
    vacancy: str
    event_time: str
    kind: str
    exact_minute: bool


@dataclass(frozen=True)
class Position:
    number: int
    fingerprint: str
    profile: str
    kind: str
    direction: str
    company: str
    vacancy: str
    event_time: str
    exact_minute: bool
    text: str


@dataclass(frozen=True)
class GroupReceipt:
    profile: str
    chat: int
    topic: int
    message: int
    item_count: int
    kind: str
    confirmed: bool
    positions: tuple[Position, ...]


@dataclass(frozen=True)
class DirectionProof:
    """Independent reviewed evidence, never inferred from the receipt."""
    profile: str
    fingerprint: str
    event_time: str
    kind: str
    verified: bool


def minute(value):
    if type(value) is not str or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::00)?(?:Z|[+-](?:0\d|1[0-4]):[0-5]\d)", value):
        raise ValueError("invalid_minute")
    if value.endswith("-00:00"):
        raise ValueError("unspecified_offset")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _compare(db, receipts, chat, topics, proofs):
    if (type(chat) is not int or chat >= 0 or not receipts or not topics
            or any(type(p) is not str or not p.strip() or type(t) is not int or t <= 0
                   for p, t in topics.items())
            or len(set(topics.values())) != len(topics)):
        raise ValueError("invalid_policy")
    seen = {}
    matches = []
    evidence = {}
    for proof in proofs:
        if (type(proof) is not DirectionProof or proof.verified is not True
                or proof.kind != "incoming" or proof.fingerprint in evidence):
            raise ValueError("invalid_direction")
        evidence[proof.fingerprint] = (proof.profile, minute(proof.event_time))
    for r in receipts:
        grouped = type(r) is GroupReceipt
        if ((not grouped and type(r) is not Receipt)
                or any(type(n) is not int for n in (r.chat, r.topic, r.message, r.item_count))
                or r.chat != chat or topics.get(r.profile) != r.topic or r.message <= 0
                or r.kind not in ("incoming", "rejection", "invitation")):
            raise ValueError("invalid_receipt")
        if grouped:
            if (r.confirmed is not True or type(r.positions) is not tuple
                    or not 2 <= r.item_count <= 30 or len(r.positions) != r.item_count):
                raise ValueError("invalid_group")
            for number, item in enumerate(r.positions, 1):
                if (type(item) is not Position or type(item.number) is not int
                        or item.number != number or item.exact_minute is not True
                        or item.profile != r.profile
                        or item.kind != r.kind or item.direction != "incoming"
                        or type(item.text) is not str or not item.text.strip()
                        or len(item.text) >= 200):
                    raise ValueError("invalid_position")
        elif r.item_count != 1:
            raise ValueError("invalid_count")
        if r.message in seen:
            if grouped and seen[r.message] == r:
                continue
            raise ValueError("receipt_conflict")
        seen[r.message] = r
        for item in (r.positions if grouped else (r,)):
            if (item.exact_minute is not True or not all(type(s) is str and s.strip()
                    for s in (item.company, item.vacancy))):
                raise ValueError("invalid_identity")
            at = minute(item.event_time)
            rows = db.execute("""SELECT fingerprint, visible_time, kind FROM work_events
                WHERE profile=? AND company=? AND vacancy=?""",
                (r.profile, item.company, item.vacancy))
            candidates = [(fp, kind) for fp, stamp, kind in rows if minute(stamp) == at]
            if len(candidates) != 1:
                raise ValueError("not_unique")
            fp, kind = candidates[0]
            if fp in matches or not re.fullmatch("[a-f0-9]{64}", fp):
                raise ValueError("invalid_event")
            if grouped:
                if item.fingerprint != fp or db.execute(
                        "SELECT excerpt FROM work_events WHERE fingerprint=?", (fp,)
                ).fetchall() != [(item.text,)]:
                    raise ValueError("position_mismatch")
            if kind == "unknown" and r.kind == "incoming":
                if evidence.pop(fp, None) != (r.profile, at):
                    raise ValueError("direction_missing")
            elif kind != r.kind:
                raise ValueError("category_mismatch")
            matches.append(fp)
    if evidence:
        raise ValueError("unused_direction")
    return tuple(matches)


def preview(path, receipts, *, chat, topics, proofs=()):
    """All or nothing. Return candidate fingerprints in input order for local review."""
    try:
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise ValueError("invalid_source")
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=0)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            return _compare(db, tuple(receipts), chat, topics, proofs)
    except (sqlite3.Error, TypeError, AttributeError, OSError, OverflowError):
        raise ValueError("preview_unavailable") from None


@dataclass(frozen=True)
class ReceiptEvidence:
    fingerprint: str
    chat: int
    topic: int
    message: int
    verified: bool


def review_ambiguous(db, fingerprint, *, chat, topic, direct, fallback, fallback_checked, verify_receipt):
    """Read-only operator advice, never changes a state or requests another send.

    Trusted external review must bind each receipt to the exact event and
    original Telegram destination, including the message number.
    """
    if (not re.fullmatch("[a-f0-9]{64}", fingerprint) or type(chat) is not int or chat >= 0
            or type(topic) is not int or topic <= 0 or fallback_checked is not True):
        raise ValueError("unverified_review")
    claims = db.execute("""SELECT e.state, r.destination, r.topic, r.message_id
        FROM work_events e JOIN work_receipts r ON r.event=e.fingerprint
        WHERE e.fingerprint=?""", (fingerprint,)).fetchall()
    if len(claims) != 1 or tuple(claims[0][:3]) != ("ambiguous", chat, topic):
        raise ValueError("not_an_ambiguous_claim")
    for channel, item in (("direct", direct), ("fallback", fallback)):
        if item is not None and (type(item) is not ReceiptEvidence or item.verified is not True
                or item.fingerprint != fingerprint or type(item.chat) is not int or item.chat != chat
                or type(item.topic) is not int or item.topic != topic
                or type(item.message) is not int or item.message <= 0
                or not callable(verify_receipt) or verify_receipt(channel, item) is not True):
            raise ValueError("receipt_mismatch")
    recorded = claims[0][3]
    if recorded is not None and (direct is None or direct.message != recorded):
        raise ValueError("conflicting_number")
    if direct is not None and db.execute(
            "SELECT 1 FROM work_receipts WHERE destination=? AND message_id=? AND event<>?",
            (chat, direct.message, fingerprint)).fetchone():
        raise ValueError("receipt_reused")
    if fallback is not None:
        return "duplicate_review" if direct is not None else "fallback_seen"
    return "direct_seen" if direct is not None else "unresolved"
