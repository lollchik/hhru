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
