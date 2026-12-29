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
    seen = set()
    matches = []
    evidence = {}
    for proof in proofs:
        if (type(proof) is not DirectionProof or proof.verified is not True
                or proof.kind != "incoming" or proof.fingerprint in evidence):
            raise ValueError("invalid_direction")
        evidence[proof.fingerprint] = (proof.profile, minute(proof.event_time))
    for r in receipts:
        if (type(r) is not Receipt or r.exact_minute is not True
                or any(type(n) is not int for n in (r.chat, r.topic, r.message, r.item_count))
                or r.chat != chat or topics.get(r.profile) != r.topic or r.message <= 0
                or r.item_count != 1 or r.message in seen
                or r.kind not in ("incoming", "rejection", "invitation")
                or not all(type(s) is str and s.strip() for s in (r.company, r.vacancy))):
            raise ValueError("invalid_receipt")
        seen.add(r.message)
        at = minute(r.event_time)
        rows = db.execute("""SELECT fingerprint, visible_time, kind FROM work_events
            WHERE profile=? AND company=? AND vacancy=?""", (r.profile, r.company, r.vacancy))
        candidates = [(fp, kind) for fp, stamp, kind in rows if minute(stamp) == at]
        if len(candidates) != 1:
            raise ValueError("not_unique")
        fp, kind = candidates[0]
        if fp in matches or not re.fullmatch("[a-f0-9]{64}", fp):
            raise ValueError("invalid_event")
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
