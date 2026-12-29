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
    rows.push({...c, label:text(cell,'chat-cell-creation-time'),
        preview:text(cell,'chat-cell-last-message').slice(0,200)});
 }
 return {visible:cells.length, cards:cards.length, rows};
}"""


def digest(*values):
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def classify(row):
    text = row["preview"].casefold()
    if re.match(r"^(вы|you):", text):
        return "outgoing"
    if row["discard"] and re.match(r"^(отказ|rejection)(?:$|:| )", text):
        return "rejection"
    if re.match(r"^(приглашение|invitation)(?:$|:| )", text):
        return "invitation"
    return "unknown"


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS windows(
          profile TEXT PRIMARY KEY, checked TEXT, visible INTEGER, matched INTEGER,
          skipped INTEGER, cards INTEGER);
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
        matched = 0
        result = Counter()
        for row in window["rows"]:
            if (counts[row["vacancy"]]!=1 or not row["preview"] or
                    not row["company"] or not row["job"]):
                continue
            matched += 1
            scope = digest(profile, row["vacancy"])
            body = digest(row["preview"])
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
            newer = when and datetime.fromisoformat(old[0]) < when <= now
            state = "pending" if newer and kind in ("rejection","invitation") else "uncertain"
            result[state] += 1
            db.execute("INSERT INTO work_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (digest(*key),profile,now.isoformat(),when.isoformat() if when else day,
                        row["company"][:120],row["job"][:160],row["preview"][:200],
                        kind,state,"visible_chat_list"))
        checked = now.isoformat() if matched else (old[0] if old else None)
        skipped = window["visible"]-matched
        db.execute("INSERT OR REPLACE INTO windows VALUES(?,?,?,?,?,?)",
                   (profile,checked,window["visible"],matched,skipped,window["cards"]))
        return dict(visible=window["visible"],matched=matched,skipped=skipped,
                    coverage="partial",**result)
