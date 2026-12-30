"""Private event evidence for direct chats, shared by the reader and sender.

No browser, account configuration or outgoing network requests in this module.
A rendered dialogue URL is hashed with its profile before it enters the ledger.
"""
from datetime import datetime, timezone
import hashlib
import json
import re

from .inbox_format import notification

UTC = timezone.utc
DIALOGUE = re.compile(r"https://hh[.]ru/chat/[1-9][0-9]{0,20}/?")
VACANCY = re.compile(r"https://hh[.]ru/vacancy/[1-9][0-9]{0,18}")
CLOCK = re.compile(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]")


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def compact(text):
    return " ".join(text.split())


def moment(clock, now):
    if not CLOCK.fullmatch(clock) or now.utcoffset() != UTC.utcoffset(None):
        return None
    h, m = map(int, clock.split(":"))
    when = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return when if when <= now else None


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS chat_scans(
          profile TEXT PRIMARY KEY, checked TEXT NOT NULL, started TEXT NOT NULL,
          visible INTEGER NOT NULL, badged INTEGER NOT NULL, unread INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS chat_seen(
          profile TEXT, signature TEXT, checked TEXT, unread INTEGER,
          PRIMARY KEY(profile,signature));
        CREATE TABLE IF NOT EXISTS chat_index(
          profile TEXT NOT NULL, position INTEGER NOT NULL, checked TEXT NOT NULL,
          company TEXT NOT NULL, vacancy TEXT NOT NULL, unread INTEGER NOT NULL,
          PRIMARY KEY(profile,position));
        CREATE TABLE IF NOT EXISTS chat_passes(
          profile TEXT NOT NULL, checked TEXT NOT NULL, report TEXT NOT NULL,
          PRIMARY KEY(profile,checked));
        CREATE TABLE IF NOT EXISTS chat_proofs(
          event TEXT PRIMARY KEY, dialogue_hash TEXT NOT NULL, from_utc TEXT NOT NULL,
          role TEXT NOT NULL, vacancy_url TEXT NOT NULL, binding TEXT NOT NULL);
    """)


def signature(row):
    return digest(row["employer"], row["title"], row["clock"], row["preview"])


def changed(db, profile, row, since, now):
    """Only a new, recent row with a visible badge may cause a click."""
    when = moment(row["clock"], now)
    if (not since or not row["badge"] or not row["preview"] or not when
            or when <= since or (now-when).total_seconds() > 900):
        return False
    return not db.execute("SELECT 1 FROM chat_seen WHERE profile=? AND signature=? AND checked>=?",
                          (profile, signature(row), now.date().isoformat())).fetchone()


def checkpoint(db, profile, rows, observed, started, deferred=(), *, report=None):
    """Replace the profile's unread index, never storing previews in it."""
    db.execute("DELETE FROM chat_index WHERE profile=?", (profile,))
    for pos,row in enumerate(rows):
        key = signature(row)
        if (row["badge"] and not row.get("ambiguous") and
                all(0 < len(row[k]) <= 250 and row[k].isprintable()
                    for k in ("employer","title"))):
            db.execute("INSERT INTO chat_index VALUES(?,?,?,?,?,?)",
                       (profile,pos,observed.isoformat(),row["employer"],row["title"],row["badge"]))
        if key not in deferred:
            db.execute("INSERT OR REPLACE INTO chat_seen VALUES(?,?,?,?)",
                       (profile,key,observed.isoformat(),row["badge"]))
    db.execute("INSERT OR REPLACE INTO chat_scans VALUES(?,?,?,?,?,?)",
               (profile,observed.isoformat(),started.isoformat(),len(rows),
                sum(bool(r["badge"]) for r in rows),sum(r["badge"] or 0 for r in rows)))
    db.execute("DELETE FROM chat_seen WHERE profile=? AND julianday(checked) < julianday(?, '-2 day')",
               (profile,observed.isoformat()))
    if report is not None:
        db.execute("INSERT INTO chat_passes VALUES(?,?,?)",
                   (profile,observed.isoformat(),json.dumps(report,sort_keys=True)))
        db.execute("""DELETE FROM chat_passes WHERE profile=? AND checked IN (
            SELECT checked FROM chat_passes WHERE profile=? ORDER BY checked DESC LIMIT -1 OFFSET 48)""",
                   (profile,profile))


def fields(text, link, role):
    values = {"summary": compact(text), "incoming_verified": role=="incoming"}
    if link:
        values.update(vacancy_url=link, vacancy_url_verified=True)
    return values


def proof_hash(row, dialogue, since, role, link):
    return digest(dialogue, since, role, link, *(row[k] for k in (
        "fingerprint","profile","observed_utc","visible_time","company","vacancy","excerpt","kind","source")))


def enqueue(db, profile, row, message, route, link, since, observed):
    """Called under the source lock after exact owner, chat and message checks."""
    when = moment(message["time"] or "", observed)
    role, content = message["role"], message["text"]
    if (not DIALOGUE.fullmatch(route) or (link and not VACANCY.fullmatch(link))
            or not when or not since < when <= observed or (observed-when).total_seconds()>900
            or not content.strip() or not row["employer"] or not row["title"]):
        return "uncertain"
    kind = "message"
    if role=="system":
        kind = {"отказ":"rejection","rejection":"rejection",
                "приглашение":"invitation","invitation":"invitation"}.get(
                    compact(message.get("label","")).casefold())
        if not kind:
            return "uncertain"
    elif role!="incoming":
        return "uncertain"
    dialogue = digest(profile,route.rstrip("/"))
    key = digest(profile,dialogue,when.isoformat(),compact(content))
    event = dict(fingerprint=key,profile=profile,observed_utc=observed.isoformat(),
                 visible_time=when.isoformat(),company=row["employer"],vacancy=row["title"],
                 excerpt=content,kind=kind,state="pending",source="direct_hh")
    try:
        notification([event],"00:00",{key:fields(content,link,role)},zone="UTC")
    except ValueError:
        return "uncertain"
    if not db.execute("""INSERT OR IGNORE INTO work_events
            (fingerprint,profile,observed_utc,visible_time,company,vacancy,excerpt,kind,state,source)
            VALUES(:fingerprint,:profile,:observed_utc,:visible_time,:company,:vacancy,
                   :excerpt,:kind,:state,:source)""",event).rowcount:
        return "duplicate"
    data = (dialogue,since.isoformat(),role,link)
    db.execute("INSERT INTO chat_proofs VALUES(?,?,?,?,?,?)", (key,*data,proof_hash(event,*data)))
    return "pending"


def reviewed(db, row, cutoff, now):
    if (row["source"]!="direct_hh" or row["state"]!="pending"
            or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_proofs'").fetchone()):
        return None
    proof = db.execute("SELECT * FROM chat_proofs WHERE event=?",(row["fingerprint"],)).fetchone()
    if not proof:
        return None
    key, dialogue, since, role, link, binding = proof
    if (binding!=proof_hash(row,dialogue,since,role,link)
            or key!=digest(row["profile"],dialogue,row["visible_time"],compact(row["excerpt"]))
            or (role,row["kind"]) not in {("incoming","message"),("system","invitation"),("system","rejection")}
            or (link and not VACANCY.fullmatch(link))):
        return None
    times = [datetime.fromisoformat(x) for x in (since,row["visible_time"],row["observed_utc"])]
    if not all(t.tzinfo==UTC for t in times):
        return None
    start, event, check = (v.timestamp() for v in times)
    if not max(start,cutoff)<event<=check<=now or now-event>900:
        return None
    return fields(row["excerpt"],link,role)
