"""One visible work inbox window. No navigation, delivery or internal identifiers."""
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

WINDOW = r"""() => {
 const visible = e => e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})
     && e.getClientRects().length && e.getBoundingClientRect().height>0;
 const all = (root,q) => [...root.querySelectorAll(q)].filter(visible);
 const text = (e,q) => {
    const nodes=all(e,'[data-qa="'+q+'"]');
    return nodes.length===1 ? nodes[0].innerText.trim().replace(/\s+/g,' ') : '';
 };
 const widgets=all(document,'[data-qa="chatik-widget-content"]');
 if(widgets.length!==1) return null;
 const cards=all(document,'[data-qa="negotiations-item"]').slice(0,20).map(c=>{
    const ids=new Set();
    for(const a of all(c,'a[href]')){
        const m=a.pathname.match(/^\/vacancy\/(\d{1,20})\/?$/);
        if(m && a.protocol==='https:' && !a.port &&
           (a.hostname==='hh.ru'||a.hostname.endsWith('.hh.ru')))ids.add(m[1]);
    }
    const tags=all(c,'[data-qa~="negotiations-tag"]');
    const discard=tags.length===1 && tags[0].getAttribute('data-qa').split(/\s+/)
        .includes('negotiations-item-discard');
    return {company:text(c,'negotiations-item-company'), job:text(c,'negotiations-item-vacancy'),
        vacancy:ids.size===1?[...ids][0]:null, discard};
 });
 const cells=all(widgets[0],'[data-qa^="chatik-open-chat-"]').slice(0,20);
 const rows=[];
 for(const cell of cells){
    const company=text(cell,'chat-cell-subtitle'),job=text(cell,'chat-cell-title');
    if(!company||!job)continue;
    const matches=cards.filter(c=>c.company.toLowerCase()===company.toLowerCase()
        &&c.job.toLowerCase()===job.toLowerCase());
    if(matches.length!==1||!matches[0].vacancy)continue;
    const c=matches[0];
    if(cards.filter(x=>x.vacancy===c.vacancy).length!==1)continue;
    // Only the destination of a rendered link, never a DOM identifier.
    const links=all(cell,'a[href]');
    if(cell.matches('a[href]'))links.push(cell);
    const chats=links.filter(a=>a.origin==='https://chatik.hh.ru' && !a.search && !a.hash
        && !a.username && !a.password && /^\/chat\/[a-zA-Z0-9_-]{1,128}\/?$/.test(a.pathname));
    const proof=chats.length===1 ? {dialogue:chats[0].href} : {};
    rows.push({...c,...proof, label:text(cell,'chat-cell-creation-time'),
        preview:text(cell,'chat-cell-last-message').slice(0,200)});
 }
 return {visible:cells.length, cards:cards.length, rows};
}"""


def digest(*values):
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def classify(row):
    text = row["preview"].strip().casefold()
    if re.match(r"^(вы|you):", text):
        return "outgoing"
    if row["discard"] and re.match(r"^(отказ|rejection)(?:$|:| )", text):
        return "rejection"
    if re.match(r"^(приглашение|invitation)(?:$|:| )", text):
        return "invitation"
    return "unknown"


def classify_visible(row, page, terms):
    """Optional independent corroboration in an already open work conversation.

    The caller must verify the account, day and independent clock/terms.
    Never navigate or promote an existing event. List collection has no bubble.
    """
    from .visible_inbox import candidate, visible_messages
    kind = classify(row)
    if kind != "unknown":
        return kind
    preview = " ".join(row["preview"].casefold().split())
    if (not preview or len(row["preview"]) >= 200
            or re.search(r"(?:^|\s)(?:вы|you)\s*:", preview)
            or len({t.strip().casefold() for t in terms if t.strip()}) < 2):
        return "unknown"
    try:
        rows = visible_messages(page, row["vacancy"])
        same = [r for r in rows if r["clock"] == row["label"]]
        if len(same) != 1 or candidate(same, row["label"], terms) != preview:
            return "unknown"
    except ValueError:
        return "unknown"
    return "incoming"


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS discovery_reasons(
          fingerprint TEXT, reason_code TEXT, previous_checked TEXT,
          PRIMARY KEY(fingerprint,reason_code));
        CREATE TABLE IF NOT EXISTS discovery_windows(
          profile TEXT, scanned TEXT, previous_checked TEXT, visible INTEGER,
          matched INTEGER, unique_links INTEGER, PRIMARY KEY(profile,scanned));
        CREATE TABLE IF NOT EXISTS windows(
          profile TEXT PRIMARY KEY, checked TEXT, visible INTEGER, matched INTEGER,
          skipped INTEGER, cards INTEGER);
        CREATE TABLE IF NOT EXISTS previous_visible(
          profile TEXT, scope TEXT, dialogue TEXT, body TEXT, checked TEXT,
          PRIMARY KEY(profile,scope));
        CREATE TABLE IF NOT EXISTS fingerprints(
          profile TEXT, scope TEXT, day TEXT, clock TEXT, body TEXT,
          PRIMARY KEY(profile,scope,day,clock,body));
        CREATE TABLE IF NOT EXISTS work_events(
          fingerprint TEXT PRIMARY KEY, profile TEXT, observed_utc TEXT,
          visible_time TEXT, company TEXT, vacancy TEXT, excerpt TEXT,
          kind TEXT, state TEXT, source TEXT);
    """)


def ingest(db, profile, window, now):
    if (now.utcoffset()!=timedelta(0) or not window or
            not 1<=window["cards"]<=20 or not 1<=window["visible"]<=20 or
            len(window["rows"])>window["visible"]):
        raise ValueError("unconfirmed_window")
    schema(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT checked FROM windows WHERE profile=?", (profile,)).fetchone()
        if old and old[0] and now<=datetime.fromisoformat(old[0]):
            raise ValueError("non_increasing_clock")
        counts = Counter(r["vacancy"] for r in window["rows"])
        previous = {scope:(dialogue,body,checked) for scope,dialogue,body,checked in
                    db.execute("SELECT scope,dialogue,body,checked FROM previous_visible WHERE profile=?",
                               (profile,))}
        db.execute("DELETE FROM previous_visible WHERE profile=?",(profile,))
        links = Counter(r.get("dialogue") for r in window["rows"])
        matched = unique_links = 0
        result = Counter()
        for row in window["rows"]:
            if (counts[row["vacancy"]]!=1 or not row["preview"] or
                    not row["company"] or not row["job"]):
                continue
            matched += 1
            scope = digest(profile, row["vacancy"])
            body = digest(row["preview"])
            href = row.get("dialogue")
            proof = None
            if (href and links[href]==1 and re.fullmatch(
                    r"https://chatik\.hh\.ru/chat/[a-zA-Z0-9_-]{1,128}/?",href)):
                proof = digest(profile,href)
                unique_links += 1
            db.execute("INSERT INTO previous_visible VALUES(?,?,?,?,?)",
                       (profile,scope,proof,body,now.isoformat()))
            label = row["label"].casefold()
            minute = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", label)
            when = now.replace(hour=int(minute[1]),minute=int(minute[2]),
                               second=0,microsecond=0) if minute else None
            if label in ("вчера","yesterday"):
                day = (now.date()-timedelta(days=1)).isoformat()
            else:
                day = now.date().isoformat() if when else "unknown"
            clock = when.strftime("%H:%M") if when else ""
            if not clock and db.execute(
                    "SELECT 1 FROM fingerprints WHERE profile=? AND scope=? AND body=? "
                    "AND (day=? OR ?='unknown')",(profile,scope,body,day,day)).fetchone():
                result["duplicate"] += 1
                continue
            key = (profile,scope,day,clock,body)
            if not db.execute("INSERT OR IGNORE INTO fingerprints VALUES(?,?,?,?,?)",key).rowcount:
                result["duplicate"] += 1
                continue
            kind = classify(row)
            if not old or not old[0]:
                result["baseline"] += 1
                continue
            if kind=="outgoing":
                result["outgoing"] += 1
                continue
            prior = previous.get(scope)
            boundary = datetime.fromisoformat(old[0])
            changed = (prior and prior[2]==old[0] and prior[1]!=body
                       and prior[0]==proof and (not href or proof is not None))
            newer = when and boundary < when <= now
            overlap = (when and proof is not None and when.date()==boundary.date()
                       and when <= boundary < when+timedelta(minutes=1)
                       and now-boundary <= timedelta(minutes=10))
            confirmed = changed and (newer or overlap) and kind in ("rejection","invitation")
            state = "pending" if confirmed else "uncertain"
            result[state] += 1
            db.execute("INSERT INTO work_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (digest(*key),profile,now.isoformat(),when.isoformat() if when else day,
                        row["company"][:120],row["job"][:160],row["preview"][:200],
                        kind,state,"visible_chat_list"))
            if state == "uncertain":
                reasons = []
                if kind == "unknown":
                    reasons.append("direction_unverified")
                if proof is None:
                    reasons.append("no_unique_link")
                if not prior:
                    reasons.append("absent_previous_window")
                elif prior[2] != old[0] or prior[0] != proof:
                    reasons.append("dialogue_mismatch")
                elif prior[1] == body:
                    reasons.append("unchanged_preview")
                if not when:
                    reasons.append("time_unknown")
                elif when > now:
                    reasons.append("future_clock")
                elif not newer and not overlap:
                    reasons.append("minute_overlap" if boundary < when+timedelta(minutes=1)
                                   else "older_than_boundary")
                db.executemany("INSERT INTO discovery_reasons VALUES(?,?,?)",
                               [(digest(*key), reason, old[0]) for reason in reasons])
        db.execute("INSERT INTO discovery_windows VALUES(?,?,?,?,?,?)",
                   (profile, now.isoformat(), old[0] if old else None,
                    window["visible"], matched, unique_links))
        db.execute("""DELETE FROM discovery_windows WHERE profile=? AND scanned IN
                     (SELECT scanned FROM discovery_windows WHERE profile=?
                      ORDER BY scanned DESC LIMIT -1 OFFSET 48)""", (profile,profile))
        checked = now.isoformat() if matched else (old[0] if old else None)
        skipped = window["visible"]-matched
        db.execute("INSERT OR REPLACE INTO windows VALUES(?,?,?,?,?,?)",
                   (profile,checked,window["visible"],matched,skipped,window["cards"]))
        return dict(visible=window["visible"],matched=matched,skipped=skipped,
                    coverage="partial",**result)
